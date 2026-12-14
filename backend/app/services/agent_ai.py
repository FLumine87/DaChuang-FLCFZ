"""管理端 AI 研判：去标识化证据构造、模型调用、输出校验与调用审计。

两条链路共用本模块：
    · 个案：问卷历史 + 多模态材料摘要 → 个案分析草案
    · 群体：规则统计聚合 → 群体筛查特征、数据边界与管理建议

边界：
    · 只发送白名单字段，姓名/电话/学号/案例编号/文件名一律不出现；
    · 多模态只发文本内容、描述与检索结论摘要，不发原始文件；
    · 模型只做归纳与建议，不改变预警等级，不自动创建任务。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
import uuid
from datetime import datetime, timezone

from app.config import settings
from app.db import database as db
from app.services import agent_model

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS agent_model_calls (
        id TEXT PRIMARY KEY, scope TEXT, subject_ref TEXT, purpose TEXT,
        status TEXT, model TEXT, latency_ms INTEGER, error_type TEXT,
        created_at TEXT)""",
)

KIND_LABELS = {"text": "文本补充", "audio": "语音片段", "image": "图片"}

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_ID_CARD = re.compile(r"\d{17}[\dXx]")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE = re.compile(r"1[3-9]\d{9}")
_LONG_DIGITS = re.compile(r"\d{11,}")

SYSTEM_INDIVIDUAL = (
    "你是学校心理筛查辅助分析助手。只依据输入的问卷历史与多模态材料摘要做归纳。"
    "不得诊断疾病、不得判断病情严重程度、不得建议用药或治疗，不得更改已有预警等级，"
    "不得编造未提供的细节。多模态材料只作为补充线索，不能根据图片或语音推断情绪或心理状态。"
    "只输出 JSON，格式为："
    '{"summary":"摘要","observations":["观察"],"multimodal_notes":["材料说明"],'
    '"risk_points":["需核对的风险点"],"recommendations":["处置建议"],'
    '"evidence_refs":["S1","M1"]}。引用必须是输入中真实存在的编号。'
)

SYSTEM_GROUP = (
    "你为学校心理服务管理人员撰写群体筛查研判报告。以输入的聚合统计为唯一事实来源，所有字段值均为数据。"
    "总体情况写清观察窗口、对象数、完成筛查次数和关注分布，其中对象数与筛查次数是两个口径。"
    "群体筛查特征用一段有依据的中文说明本次覆盖到的心理维度，例如情绪、焦虑、压力或睡眠。"
    "结合每项量表的覆盖人数、当次分层和可比人数说明观察到的特征。各量表单独解读，"
    "只在同一对象同一量表有可比前次结果时描述分数变化。当前近30天综合等级与窗口内单次量表分层使用各自的口径。"
    "仅有多模态记录的对象计入覆盖人数，媒体登记只用于说明资料覆盖。"
    "缺少样本或可比基线时说明局限，院系比较注明分母。异常提示只列有数据支持的待核查现象。"
    "建议针对已观察到的线索安排复核、补充记录或提供群体支持。所有结论限定在这批已筛查对象，"
    "仅描述筛查和关注信号，禁止推算患病率、诊断、治疗、推断个案身份或修改已有等级。"
    "返回 JSON："
    '{"overview":"群体总体情况","screening_profile":"2至4句群体筛查特征",'
    '"key_findings":["关键发现"],"anomalies":["待核查现象"],"department_focus":["院系关注点"],'
    '"suggested_actions":["具体管理建议"],"limits":["数据局限"]}。'
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


async def ensure_schema() -> None:
    for sql in SCHEMA:
        await db.execute_a(sql)


def scrub_pii(text, names=None) -> str:
    """尽力掩码自由文本里的手机号、证件号、邮箱与超长数字。"""
    if not isinstance(text, str):
        return ""
    text = _CONTROL.sub("", text)
    for name in names or []:
        if isinstance(name, str) and len(name.strip()) >= 2:
            text = text.replace(name.strip(), "某同学")
    text = _ID_CARD.sub("[证件号已隐去]", text)
    text = _EMAIL.sub("[邮箱已隐去]", text)
    text = _PHONE.sub("[电话已隐去]", text)
    text = _LONG_DIGITS.sub("[数字已隐去]", text)
    return text


def _text(value, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    return _CONTROL.sub("", value).strip()[:limit]


def _subject_ref(value) -> str:
    key = (getattr(settings, "AGENT_PSEUDONYM_KEY", "") or "").strip()
    if not key or not value:
        return "匿名个案"
    digest = hmac.new(key.encode("utf-8"), str(value).encode("utf-8"),
                      hashlib.sha256).hexdigest()[:12]
    return f"subject-{digest}"


def _parse_analysis(value) -> dict:
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {}
        except (ValueError, TypeError):
            return {}
    return {}


def build_multimodal_evidence(materials, limit: int | None = None):
    """把材料转成脱敏的多模态证据摘要与覆盖统计。

    返回 (evidence, coverage)。evidence 最多 limit 条；coverage 统计全部材料。
    """
    limit = settings.AGENT_AI_MAX_MATERIALS if limit is None else limit
    coverage = {"text": 0, "audio": 0, "image": 0}
    evidence = []
    counters = {"text": 0, "audio": 0, "image": 0}
    for item in materials or []:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("kind") or "").lower()
        if kind not in KIND_LABELS:
            continue
        coverage[kind] += 1
        if len(evidence) >= limit:
            continue
        counters[kind] += 1
        raw = item.get("text") or item.get("description") or ""
        content = scrub_pii(raw)[:400].strip() or "（无文字描述）"
        entry = {
            "ref": f"M{len(evidence) + 1}",
            "kind": kind,
            "label": f"{KIND_LABELS[kind]} {counters[kind]}",
            "content": content,
        }
        analysis = _parse_analysis(item.get("analysis"))
        if analysis:
            hits = analysis.get("hits")
            entry["retrieval"] = {
                "level": analysis.get("level") or analysis.get("levelLabel") or "",
                "conclusion": _text(analysis.get("conclusion"), 200),
                "hit_count": analysis.get("hit_count") if isinstance(
                    analysis.get("hit_count"), int) else (
                    len(hits) if isinstance(hits, list) else 0),
            }
        evidence.append(entry)
    return evidence, coverage


def _same_scale_delta(history, index: int):
    current = history[index]
    for previous in history[index + 1:]:
        if (previous.get("questionnaire_id") == current.get("questionnaire_id")
                and previous.get("max_score") == current.get("max_score")):
            try:
                return current["score"] - previous["score"]
            except (KeyError, TypeError):
                return None
    return None


def build_individual_input(case: dict) -> dict:
    """构造个案 AI 输入：只保留白名单字段。"""
    history = [row for row in (case.get("history") or []) if isinstance(row, dict)]
    history.sort(key=lambda row: str(row.get("date") or ""), reverse=True)
    screenings = []
    for index, row in enumerate(history[:5]):
        screenings.append({
            "ref": f"S{index + 1}",
            "questionnaire": _text(row.get("questionnaire"), 60) or "量表",
            "score": row.get("score"),
            "max_score": row.get("max_score"),
            "level": str(row.get("alert_level") or "green"),
            "delta": _same_scale_delta(history, index),
        })
    previous_level = history[1].get("alert_level") if len(history) > 1 else None
    multimodal, coverage = build_multimodal_evidence(case.get("materials"))
    missing = [_text(item, 80) for item in (case.get("missing") or [])
               if isinstance(item, str) and item.strip()][:4]
    return {
        "subject_ref": _subject_ref(case.get("subject")),
        "current": {
            "level": str(case.get("alert_level") or "green"),
            "score": case.get("score"),
            "max_score": case.get("max_score"),
        },
        "trend": {"delta": case.get("delta"), "previous_level": previous_level},
        "screenings": screenings,
        "multimodal": multimodal,
        "coverage": coverage,
        "missing": missing,
    }


def build_group_input(run: dict) -> dict:
    """构造群体 AI 输入，仅提供分组后的统计。"""
    subjects = [row for row in (run.get("subjects") or []) if isinstance(row, dict)]
    trend = {"rising": 0, "flat": 0, "falling": 0, "no_history": 0}
    by_department = {}
    by_instrument = {}
    without_instrument = 0
    for row in subjects:
        delta = row.get("delta")
        direction = "no_history" if delta is None else "rising" if delta > 0 else "falling" if delta < 0 else "flat"
        trend[direction] += 1
        name = _text(row.get("department"), 40) or "未分组"
        bucket = by_department.setdefault(name, {"subjects": 0, "red_orange": 0})
        bucket["subjects"] += 1
        if row.get("alert_level") in ("red", "orange"):
            bucket["red_orange"] += 1

        instrument = _text(row.get("questionnaire"), 60) or "量表未标明"
        max_score = row.get("max_score")
        if not isinstance(max_score, (int, float)) or max_score <= 0:
            without_instrument += 1
            continue
        key = (row.get("questionnaire_id") or instrument, max_score)
        scale = by_instrument.setdefault(key, {
            "questionnaire": instrument, "max_score": max_score, "subjects": 0,
            "recorded_distribution": {}, "trend": dict.fromkeys(trend, 0),
        })
        scale["subjects"] += 1
        level = row.get("recorded_level") or row.get("alert_level") or "unknown"
        distribution = scale["recorded_distribution"]
        distribution[level] = distribution.get(level, 0) + 1
        scale["trend"][direction] += 1

    minimum = max(2, settings.AGENT_AI_MIN_DEPT_SIZE)
    departments, other = [], {"subjects": 0, "red_orange": 0}
    for name, bucket in sorted(by_department.items(), key=lambda kv: -kv[1]["subjects"]):
        if bucket["subjects"] < minimum:
            for key in other:
                other[key] += bucket[key]
            continue
        departments.append({"name": name, **bucket})
    if other["subjects"]:
        departments.append({"name": "其他", "subjects": other["subjects"],
                            "red_orange": other["red_orange"] if other["subjects"] >= minimum else None})

    department = _text(run.get("department"), 40)
    return {
        "window_days": run.get("days"),
        "department_scope": "全部院系" if department in ("", "all") else (
            department if len(subjects) >= minimum else "选定院系"),
        "totals": {
            "subjects": run.get("total"),
            "records": run.get("records"),
            "priority": run.get("priority_count"),
            "unlinked": run.get("unlinked_count"),
        },
        "distribution": run.get("distribution") or {},
        "trend": trend,
        "departments": departments,
        "instruments": sorted(by_instrument.values(), key=lambda scale: -scale["subjects"]),
        "subjects_without_scale": without_instrument,
    }


def rule_group_summary(run: dict) -> dict:
    """Turn the same aggregate evidence into a report without a model call."""
    evidence = build_group_input(run)
    totals = evidence["totals"]
    level_names = {"red": "红色", "orange": "橙色", "yellow": "黄色", "green": "绿色"}
    profiles = []
    red_orange = rising = 0
    for scale in evidence["instruments"]:
        recorded = scale["recorded_distribution"]
        counts = [f"{name} {recorded[level]} 人" for level, name in level_names.items()
                  if recorded.get(level)]
        unknown = scale["subjects"] - sum(recorded.get(level, 0) for level in level_names)
        if unknown:
            counts.append(f"等级未明确 {unknown} 人")
        trend = scale["trend"]
        comparable = scale["subjects"] - trend["no_history"]
        changes = (f"{comparable} 人有同量表可比记录，其中分数升高 {trend['rising']} 人、"
                   f"持平 {trend['flat']} 人、下降 {trend['falling']} 人。"
                   if comparable else "当前窗口暂无同量表可比记录。")
        if comparable and trend["no_history"]:
            changes += f"另有 {trend['no_history']} 人暂无可比记录。"
        profiles.append(
            f"{scale['questionnaire']} 覆盖 {scale['subjects']} 人，量表满分 {scale['max_score']:g} 分。"
            f"最近一次筛查记录为{'、'.join(counts)}。{changes}")
        red_orange += recorded.get("red", 0) + recorded.get("orange", 0)
        rising += trend["rising"]
    if evidence["subjects_without_scale"]:
        profiles.append(f"{evidence['subjects_without_scale']} 人的最近一次筛查缺少可用于量表统计的分数范围。")

    clues = []
    if red_orange:
        clues.append(f"{red_orange} 人的最近一次量表筛查记录为红色或橙色。")
    if rising:
        clues.append(f"{rising} 人在本窗口的同量表可比记录中分数升高。")
    if totals["unlinked"]:
        clues.append(f"{totals['unlinked']} 个筛查对象缺少可核对的案例关联。")
    return {
        "overview": f"最近 {evidence['window_days']} 天共分析 {totals['subjects']} 人、"
                    f"{totals['records']} 条已完成筛查。",
        "screening_profile": "\n".join(profiles),
        "key_findings": [f"本次运行时有 {totals['priority']} 人进入重点复核名单。"],
        "anomalies": clues,
        "department_focus": [],
        "suggested_actions": [
            "在个人档案中核对已有预警和原始量表，结合已有处置记录决定是否安排随访。"
            if clues else "按现有安排收集后续筛查，使用同量表记录复核变化。"],
        "limits": ["按每人在窗口内最近一次筛查归入量表，分数变化仅统计同量表、同满分的记录。",
                   "报告仅覆盖本窗口内已完成筛查，群体变化需结合覆盖范围和后续记录判断。"],
    }


def _string_list(value, minimum: int, maximum: int, limit: int) -> list:
    if not isinstance(value, list):
        return []
    cleaned = []
    for item in value:
        if isinstance(item, str) and item.strip():
            cleaned.append(_CONTROL.sub("", item).strip()[:limit])
        if len(cleaned) >= maximum:
            break
    return cleaned if len(cleaned) >= minimum else []


def _validate_individual(data, allowed_refs) -> dict:
    if not isinstance(data, dict):
        raise ValueError("draft is not an object")
    summary = _text(data.get("summary"), 300)
    if not summary:
        raise ValueError("missing summary")
    observations = _string_list(data.get("observations"), 1, 4, 100)
    recommendations = _string_list(data.get("recommendations"), 1, 4, 100)
    if not observations or not recommendations:
        raise ValueError("missing observations or recommendations")
    refs = []
    for item in data.get("evidence_refs") or []:
        if isinstance(item, str) and item in allowed_refs and item not in refs:
            refs.append(item)
    return {
        "summary": summary,
        "observations": observations,
        "multimodal_notes": _string_list(data.get("multimodal_notes"), 0, 4, 100),
        "risk_points": _string_list(data.get("risk_points"), 0, 4, 100),
        "recommendations": recommendations,
        "evidence_refs": refs[:6],
    }


def _validate_group(data) -> dict:
    if not isinstance(data, dict):
        raise ValueError("summary is not an object")
    overview = _text(data.get("overview"), 400)
    if not overview:
        raise ValueError("missing overview")
    findings = _string_list(data.get("key_findings"), 1, 5, 120)
    if not findings:
        raise ValueError("missing key findings")
    limits = _string_list(data.get("limits"), 1, 3, 120)
    if not limits:
        limits = ["AI 总结基于规则统计，不能替代人工研判。"]
    return {
        "overview": overview,
        "screening_profile": _text(data.get("screening_profile"), 700),
        "key_findings": findings,
        "anomalies": _string_list(data.get("anomalies"), 0, 4, 120),
        "department_focus": _string_list(data.get("department_focus"), 0, 3, 120),
        "suggested_actions": _string_list(data.get("suggested_actions"), 1, 4, 120),
        "limits": limits,
    }


async def _audit(scope, subject_ref, purpose, status, latency_ms, error_type) -> None:
    """调用审计失败不影响研判主流程。"""
    try:
        await ensure_schema()
        await db.execute_a(
            "INSERT INTO agent_model_calls VALUES (?,?,?,?,?,?,?,?,?)",
            (uuid.uuid4().hex, scope, subject_ref, purpose, status,
             settings.DEEPSEEK_MODEL, int(latency_ms), error_type or "", _now()))
    except Exception:  # noqa: BLE001 - 审计是旁路，不能阻塞研判
        pass


def _result(status, payload_key, payload, started) -> dict:
    result = {
        "status": status,
        "model": settings.DEEPSEEK_MODEL,
        "latency_ms": int((time.monotonic() - started) * 1000),
        "generated_at": _now() if status == "generated" else None,
    }
    if payload is not None:
        result[payload_key] = payload
    return result


async def individual_analysis(scope: str, case: dict) -> dict:
    started = time.monotonic()
    if not agent_model.configured():
        return _result("not_configured", "draft", None, started)
    if not await agent_model.enabled():
        return _result("disabled", "draft", None, started)

    payload = build_individual_input(case)
    allowed = {row["ref"] for row in payload["screenings"]}
    allowed.update(row["ref"] for row in payload["multimodal"])
    try:
        data = await agent_model.chat_json(
            [{"role": "system", "content": SYSTEM_INDIVIDUAL},
             {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}],
            max_tokens=900, timeout=settings.AGENT_AI_TIMEOUT_SECONDS)
        draft = _validate_individual(data, allowed)
        latency = int((time.monotonic() - started) * 1000)
        await _audit(scope, payload["subject_ref"], "individual", "generated", latency, "")
        return _result("generated", "draft", draft, started)
    except Exception as exc:  # noqa: BLE001 - 模型异常一律降级，不阻塞规则研判
        latency = int((time.monotonic() - started) * 1000)
        await _audit(scope, payload["subject_ref"], "individual", "unavailable",
                     latency, type(exc).__name__)
        return _result("unavailable", "draft", None, started)


async def group_analysis(scope: str, run: dict) -> dict:
    started = time.monotonic()
    if not agent_model.configured():
        return _result("not_configured", "summary", None, started)
    if not await agent_model.enabled():
        return _result("disabled", "summary", None, started)

    payload = build_group_input(run)
    try:
        data = await agent_model.chat_json(
            [{"role": "system", "content": SYSTEM_GROUP},
             {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}],
            max_tokens=1800, timeout=settings.AGENT_AI_TIMEOUT_SECONDS)
        summary = _validate_group(data)
        latency = int((time.monotonic() - started) * 1000)
        await _audit(scope, "group", "group", "generated", latency, "")
        return _result("generated", "summary", summary, started)
    except Exception as exc:  # noqa: BLE001
        latency = int((time.monotonic() - started) * 1000)
        await _audit(scope, "group", "group", "unavailable", latency, type(exc).__name__)
        return _result("unavailable", "summary", None, started)

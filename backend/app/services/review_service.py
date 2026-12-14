"""数据审核服务：新数据入池的闸门。

设计要点
--------
写入即可检索，审核通过才进训练池。两者分开：

1. 新数据落索引时 scope = reviewing，本人可检索。本人同意用于训练后才进入审核列表。
2. 管理员审核通过 → scope = public，进入公共池，同时写入训练队列。
3. 审核拒绝 → scope = rejected，保留记录供审计，检索与训练都排除。

审核记录写入业务表（screenings / screening_supplements）的 review_* 字段，
索引侧只维护 scope，两边通过 record_id 关联。
"""
from typing import Dict, List, Optional

from app.config import settings
from app.db import database as db
from app.engines import get_hashing_engine
from app.services import label_service

VALID_SCOPES = ("reviewing", "public", "private", "rejected")


def _supports_review(engine) -> bool:
    """Mock 引擎（Worker 降级）没有索引存储，审核接口需明确拒绝而不是 500。"""
    return all(hasattr(engine, attr) for attr in ("_store", "units", "records"))


async def _consented_user_ids(user_ids) -> set:
    """返回其中**明确同意**用于训练的用户 id 集合（training_consent = 1）。

    未同意或未设置的用户不在集合里 —— 审核通过时会被拦下，不写进公共池。
    """
    ids = sorted({int(u) for u in user_ids if u is not None})
    if not ids:
        return set()
    rows = await db.query_a(
        "SELECT id FROM users WHERE training_consent = 1")
    return {int(r["id"]) for r in rows}.intersection(ids)


def _review_allowed(record, consented_users) -> bool:
    user_id = record.get("user_id")
    return user_id is None or int(user_id) in consented_users


async def _pending_records(engine):
    records = [(rid, record) for rid, record in engine.records.items() if record.get("scope") == "reviewing"]
    consented_users = await _consented_user_ids(record.get("user_id") for _, record in records)
    return [(rid, record) for rid, record in records
            if record.get("scope") == "reviewing" and _review_allowed(record, consented_users)]


def _units_by_record(engine) -> Dict[str, List[Dict]]:
    """一次遍历把单元按 record_id 分组，避免逐条扫描全库。"""
    by_rec: Dict[str, List[Dict]] = {}
    for _uid, meta in engine.units.items():
        by_rec.setdefault(meta.get("record_id") or "", []).append(meta)
    return by_rec


async def pending_list(limit: int = 50, offset: int = 0,
                       keyword: str = "") -> Dict:
    """待审列表按账号当前的训练授权过滤，再计算总数和分页。"""
    engine = get_hashing_engine()
    await engine._ensure_initialized()
    if not _supports_review(engine):
        return {"total": 0, "items": [], "limit": limit, "offset": offset,
                "supported": False, "reason": "当前运行环境不支持数据审核（检索引擎为降级实现）"}
    pending = await _pending_records(engine)
    by_rec = _units_by_record(engine)

    rows = []
    for rid, rec in pending:
        units = by_rec.get(rid) or []
        if not units:
            continue
        text = (units[0].get("content") or "")[:120]
        if keyword and keyword not in text and keyword not in rid:
            continue
        rows.append({
            "record_id": rid,
            "user_id": rec.get("user_id"),
            "date": rec.get("date") or "",
            "window": rec.get("window"),
            "alert_level": rec.get("alert_level") or "green",
            "tags": rec.get("tags") or [],
            "summary": text,
            "modalities": sorted({u.get("modality") or "text" for u in units}),
            "review_status": "pending",
        })
    rows.sort(key=lambda r: (r.get("date") or "", r.get("record_id") or ""), reverse=True)
    total = len(rows)
    page = rows[offset: offset + max(1, limit)]
    return {"total": total, "items": page, "limit": limit, "offset": offset}


async def _sync_business_table(record_id: str, status: str,
                               reviewer_id: Optional[int], note: str) -> None:
    """把审核结果写回业务表（索引 record_id 与业务主键的对应在此集中处理）。"""
    table, sep, raw_id = record_id.partition("-")
    if not sep or not raw_id.isdigit():
        return
    target = {"scr": "screenings", "sup": "screening_supplements"}.get(table)
    if not target:
        return
    try:
        await db.execute_a(
            f"UPDATE {target} SET review_status = ?, reviewed_by = ?, "
            f"reviewed_at = CURRENT_TIMESTAMP, review_note = ? WHERE id = ?",
            (status, reviewer_id, note or "", int(raw_id)),
        )
    except Exception:
        pass


def _units_of(engine, record_id: str) -> List[Dict]:
    return [meta for meta in engine.units.values()
            if (meta.get("record_id") or "") == record_id]


async def set_tags(record_id: str, labels: List[str],
                   reviewer_id: Optional[int] = None) -> Dict:
    """给一条记录设置主题标签。空列表表示保持无标签。

    标签只能取标准主题类别：监督矩阵按标签集合算 Jaccard，
    自定义标签在语料里不存在，与任何样本相似度都是 0，加进去等于噪声。
    """
    engine = get_hashing_engine()
    await engine._ensure_initialized()
    if not _supports_review(engine):
        return {"ok": False, "reason": "当前运行环境不支持该操作"}
    record = engine.records.get(record_id, {})
    if not _review_allowed(record, await _consented_user_ids([record.get("user_id")])):
        return {"ok": False, "reason": "本人未同意将数据用于训练"}
    if not _units_of(engine, record_id):
        return {"ok": False, "reason": "记录不存在"}

    clean = label_service.normalize(labels)
    changed: Dict[str, Dict] = {}
    for uid, meta in engine.units.items():
        if (meta.get("record_id") or "") != record_id:
            continue
        meta["tags"] = clean
        changed[uid] = meta
    rec = engine.records.get(record_id)
    if rec is not None:
        rec["tags"] = clean
    try:
        if changed:
            engine._store.upsert_units(changed)
        if rec is not None:
            engine._store.upsert_record(record_id, rec)
    except Exception as exc:
        return {"ok": False, "reason": f"持久化失败：{exc}"}

    # 标签变化会影响窗口覆盖率与错误样本判定，清缓存
    engine._scope_epoch += 1
    engine._weight_cache = (0.0, {})
    return {"ok": True, "record_id": record_id, "tags": clean,
            "units": len(changed), "reviewer": reviewer_id}


async def suggest_tags(record_id: str) -> Dict:
    """为一条记录生成标签建议，不写库。"""
    engine = get_hashing_engine()
    await engine._ensure_initialized()
    if not _supports_review(engine):
        return {"ok": False, "reason": "当前运行环境不支持该操作"}
    record = engine.records.get(record_id, {})
    if not _review_allowed(record, await _consented_user_ids([record.get("user_id")])):
        return {"ok": False, "reason": "本人未同意将数据用于训练"}
    units = _units_of(engine, record_id)
    if not units:
        return {"ok": False, "reason": "记录不存在"}
    text = ""
    modality = "text"
    for meta in units:
        if meta.get("content"):
            text = meta.get("content")
            modality = meta.get("modality") or "text"
            break
    result = await label_service.suggest_labels(text, modality)
    return {"ok": True, "record_id": record_id,
            "current": units[0].get("tags") or [], **result}


async def review(record_ids: List[str], action: str, reviewer_id: Optional[int] = None,
                 note: str = "") -> Dict:
    """批量审核。action 取 approve / reject。

    通过：改 scope 为 public，写训练队列，等待下一次重训消费。
    拒绝：改 scope 为 rejected，不入队，保留记录供审计。
    """
    if action not in ("approve", "reject"):
        raise ValueError("action 必须是 approve 或 reject")
    engine = get_hashing_engine()
    await engine._ensure_initialized()
    if not _supports_review(engine):
        raise ValueError("当前运行环境不支持数据审核（检索引擎为降级实现）")
    scope = "public" if action == "approve" else "rejected"
    status = "approved" if action == "approve" else "rejected"
    done, skipped = [], []

    # 训练同意闸门：本人没同意「把筛查数据用于训练」时，即使管理员点通过，
    # 也不能把这条记录放进公共池（= 可被训练）。拒绝操作不受影响。
    if action == "approve":
        owners = {rid: engine.records.get(rid, {}).get("user_id")
                  for rid in dict.fromkeys(record_ids)}
        consented = await _consented_user_ids(set(owners.values()))
        allowed: List[str] = []
        for rid, uid in owners.items():
            if rid not in engine.records:
                skipped.append({"record_id": rid, "reason": "记录不在索引中"})
                continue
            if uid is None or int(uid) in consented:
                allowed.append(rid)
            else:
                skipped.append({"record_id": rid,
                                "reason": "本人未同意将数据用于训练，不能加入公共池"})
        record_ids = allowed

    for rid in dict.fromkeys(record_ids):
        try:
            engine.set_review_scope(rid, scope)
        except ValueError as exc:
            skipped.append({"record_id": rid, "reason": str(exc)})
            continue
        except Exception as exc:
            skipped.append({"record_id": rid, "reason": f"持久化失败：{exc}"})
            continue
        await _sync_business_table(rid, status, reviewer_id, note)
        done.append(rid)

    pending = engine._store.pending_count()
    scheduled = False
    threshold = int(getattr(settings, "HASHING_AUTO_RETRAIN_MIN", 10) or 0)
    if action == "approve" and threshold > 0 and pending >= threshold:
        # 攒够一批就在后台重训，不阻塞审核请求
        scheduled = engine.schedule_retrain()
    return {
        "action": action, "updated": len(done), "records": done,
        "skipped": skipped, "pending": pending,
        "retrain_scheduled": scheduled,
    }


async def set_scope(record_id: str, scope: str, user_id: Optional[int] = None) -> Dict:
    """用户侧可见性设置：private（只做个人比对）/ public（申请公开）。

    申请公开只是把 scope 置回 reviewing，仍需管理员审核才进公共池。
    """
    if scope not in VALID_SCOPES:
        raise ValueError("非法 scope")
    engine = get_hashing_engine()
    await engine._ensure_initialized()
    if not _supports_review(engine):
        return {"ok": False, "reason": "当前运行环境不支持该操作"}
    target = "reviewing" if scope == "public" else scope
    try:
        target = engine.set_review_scope(record_id, target, requesting_user=user_id)
    except ValueError as exc:
        return {"ok": False, "reason": str(exc)}
    return {"ok": True, "record_id": record_id, "scope": target}


async def review_stats() -> Dict:
    engine = get_hashing_engine()
    await engine._ensure_initialized()
    if not _supports_review(engine):
        return {"scope": {}, "pending": 0, "public": 0, "private": 0,
                "rejected": 0, "queue": 0, "train_version": "", "supported": False}
    dist = engine.scope_distribution()
    by_rec = _units_by_record(engine)
    dist["reviewing"] = sum(bool(by_rec.get(rid)) for rid, _ in await _pending_records(engine))
    return {
        "scope": dist,
        "pending": dist.get("reviewing", 0),
        "public": dist.get("public", 0),
        "private": dist.get("private", 0),
        "rejected": dist.get("rejected", 0),
        "queue": engine._store.pending_count(),
        "train_version": engine._store.last_train_version(),
    }

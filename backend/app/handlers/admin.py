"""管理端接口 handler（保留前端响应字段结构，async）。"""
import base64
import json
import mimetypes
from datetime import datetime, timedelta, timezone

from app.core.dates import format_dt
from app.core.responses import success_response
from app.core.exceptions import HttpError
from app.core.auth import RequestContext
from app.db import database as db
from app.services import alert_service, screening_service
from app.services.risk_queue import CURRENT_EVIDENCE, CURRENT_LEVEL, OPEN_TASK, STALE_EVIDENCE
from app.engines import get_rag_engine
from app.handlers.retrieval import perform_search, to_frontend_hit, viewer_of
from app.handlers.upload import resolve_index_media


async def _counselor_name(counselor_id):
    if not counselor_id:
        return None
    row = await db.query_one_a("SELECT name FROM users WHERE id = ?", (counselor_id,))
    return row["name"] if row else None


async def test_admin(ctx: RequestContext):
    return success_response(data={"message": "Hello, admin!"})


async def get_admin_dashboard(ctx: RequestContext):
    # 优化：合并统计查询，减少 D1 调用次数（免费计划 CPU 10ms 限制）

    month_start = datetime.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    counts = await db.query_one_a(
        "SELECT COUNT(*) AS total, "
        "SUM(CASE WHEN created_at >= ? THEN 1 ELSE 0 END) AS monthly, "
        "SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END) AS completed, "
        "SUM(CASE WHEN screening_id LIKE 'SEED-%' THEN 1 ELSE 0 END) AS seeded "
        "FROM screenings", (month_start,)) or {}
    pending = await db.query_one_a(
        "SELECT COUNT(*) AS c FROM alerts a LEFT JOIN risk_review_tasks t ON t.alert_id=a.alert_id "
        f"WHERE {OPEN_TASK} AND {CURRENT_EVIDENCE}")
    total = counts.get("total") or 0
    stats = {
        "totalScreenings": total,
        "monthlyScreenings": counts.get("monthly") or 0,
        "openAlerts": pending["c"] if pending else 0,
        "completionRate": round((counts.get("completed") or 0) / total * 100, 1) if total else 0,
        "seedRecords": counts.get("seeded") or 0,
    }

    # 12 天筛查/预警趋势：按天 GROUP BY 一次查出
    start = datetime.now() - timedelta(days=11)
    start_day = start.replace(hour=0, minute=0, second=0, microsecond=0)
    trend_map = {}
    for row in await db.query_a(
        "SELECT date(created_at) AS d, COUNT(*) AS c FROM screenings "
        "WHERE created_at >= ? GROUP BY d", (start_day,)):
        trend_map[row["d"]] = (row["c"], 0)
    for row in await db.query_a(
        "SELECT date(created_at) AS d, COUNT(*) AS c FROM alerts "
        "WHERE created_at >= ? GROUP BY d", (start_day,)):
        d, c = trend_map.get(row["d"], (0, 0))
        trend_map[row["d"]] = (d, row["c"])
    trend_data = []
    for i in range(11, -1, -1):
        date = (datetime.now() - timedelta(days=i))
        key = date.strftime("%Y-%m-%d")
        count, alerts = trend_map.get(key, (0, 0))
        trend_data.append({"date": date.strftime("%m-%d"), "count": count, "alerts": alerts})

    # 预警等级分布及本月黄/红预警：GROUP BY 一次查出
    month_start = datetime.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    next_month_start = (month_start + timedelta(days=32)).replace(day=1)
    dist = {level: 0 for level in ("green", "yellow", "orange", "red")}
    monthly_alert_counts = {"yellow": 0, "red": 0}
    for row in await db.query_a(
        "SELECT level, COUNT(*) AS c, "
        "SUM(CASE WHEN created_at >= ? AND created_at < ? THEN 1 ELSE 0 END) AS month_c "
        "FROM alerts GROUP BY level",
        (month_start.strftime("%Y-%m-%d"), next_month_start.strftime("%Y-%m-%d")),
    ):
        if row["level"] in dist:
            dist[row["level"]] = row["c"]
        if row["level"] in monthly_alert_counts:
            monthly_alert_counts[row["level"]] = row["month_c"] or 0
    alert_distribution = [
        {"name": "正常", "value": dist.get("green", 0), "color": "#22c55e"},
        {"name": "关注(黄)", "value": dist.get("yellow", 0), "color": "#f59e0b"},
        {"name": "警告(橙)", "value": dist.get("orange", 0), "color": "#f97316"},
        {"name": "危险(红)", "value": dist.get("red", 0), "color": "#ef4444"},
    ]

    # 预警列表：一次 JOIN 查询（避免 N+1）
    alerts = await db.query_a(
        "SELECT a.*, s.screening_id AS scr_id, u.name AS assignee_name "
        "FROM alerts a "
        "LEFT JOIN screenings s ON a.screening_id = s.id "
        "LEFT JOIN users u ON a.assignee_id = u.id "
        "ORDER BY a.created_at DESC, a.id DESC LIMIT 10")
    alert_records = [{
        "id": a.get("alert_id"),
        "screeningId": a.get("scr_id") or "",
        "name": a.get("name"),
        "level": a.get("level"),
        "trigger": a.get("trigger") or "",
        "description": a.get("description") or "",
        "status": a.get("status"),
        "assignee": a.get("assignee_name") or "未分配",
        "createdAt": format_dt(a.get("created_at"), "%Y-%m-%d %H:%M"),
        "updatedAt": format_dt(a.get("updated_at"), "%Y-%m-%d %H:%M"),
    } for a in alerts]

    # 筛查列表：一次 JOIN 查询
    screenings = await db.query_a(
        "SELECT s.*, q.name AS qname, u.name AS counselor_name "
        "FROM screenings s "
        "LEFT JOIN questionnaires q ON s.questionnaire_id = q.id "
        "LEFT JOIN users u ON s.counselor_id = u.id "
        "ORDER BY s.screening_date DESC, s.id DESC LIMIT 20")
    screening_records = [{
        "id": s.get("screening_id"),
        "name": s.get("name"),
        "age": s.get("age") or 0,
        "gender": s.get("gender") or "",
        "questionnaire": s.get("qname") or "未知",
        "score": s.get("score"),
        "maxScore": s.get("max_score"),
        "status": s.get("status"),
        "alertLevel": s.get("alert_level"),
        "date": format_dt(s.get("screening_date") or s.get("created_at")),
        "counselor": s.get("counselor_name") or "未分配",
    } for s in screenings]

    cases = await db.query_a("SELECT * FROM cases ORDER BY created_at DESC, id DESC LIMIT 20")
    case_records = [{
        "id": c.get("case_id"),
        "name": c.get("name"),
        "age": c.get("age") or 0,
        "gender": c.get("gender") or "",
        "department": c.get("department") or "",
        "tags": [],
        "screeningCount": c.get("screening_count") or 0,
        "lastScreening": format_dt(c.get("last_screening_date")),
        "alertLevel": c.get("alert_level"),
        "status": c.get("status"),
    } for c in cases]

    return success_response(data={
        "stats": stats,
        "trendData": trend_data,
        "alertDistribution": alert_distribution,
        "monthlyAlertCounts": monthly_alert_counts,
        "alertRecords": alert_records,
        "screeningRecords": screening_records,
        "caseRecords": case_records,
    })


async def get_admin_screenings(ctx: RequestContext):
    from app.services.screening_assessment import build_symptom_query
    rows = await db.query_a("SELECT * FROM screenings ORDER BY screening_date DESC, id DESC LIMIT 100")
    # 检索与分析页的「筛查记录」列表要用真实记录作为检索样例：
    # 一次取回这批筛查的文本采集，再按 build_symptom_query 的同一口径
    # 生成自述 + 量表作答的检索式（不含姓名、分数与预警等级）。
    supplements: dict[str, list] = {}
    codes = [s.get("screening_id") for s in rows if s.get("screening_id")]
    if codes:
        placeholders = ",".join("?" for _ in codes)
        for sup in await db.query_a(
            f"SELECT screening_id, kind, text FROM screening_supplements "
            f"WHERE screening_id IN ({placeholders}) ORDER BY id DESC", codes):
            supplements.setdefault(sup["screening_id"], []).append(sup)
    items = []
    # build_symptom_query 在没有可用症状信息时返回这句固定占位话；
    # 管理端样例列表里把它置空，避免管理员拿一句占位话当检索式。
    no_text = "心理近况相关参考（本人症状信息尚未提供）"
    for s in rows:
        qn = await db.query_one_a("SELECT name FROM questionnaires WHERE id = ?", (s.get("questionnaire_id"),))
        counselor = await _counselor_name(s.get("counselor_id"))
        screening = dict(s)
        screening["questionnaire_name"] = qn["name"] if qn else ""
        symptom_query = build_symptom_query(screening, supplements.get(s.get("screening_id"), []))
        items.append({
            "id": s.get("screening_id"),
            "name": s.get("name"),
            "age": s.get("age") or 0,
            "gender": s.get("gender") or "",
            "questionnaire": qn["name"] if qn else "未知",
            "score": s.get("score"),
            "maxScore": s.get("max_score"),
            "status": s.get("status"),
            "alertLevel": s.get("alert_level"),
            "date": format_dt(s.get("screening_date") or s.get("created_at")),
            "counselor": counselor or "未分配",
            "symptomQuery": "" if symptom_query == no_text else symptom_query,
        })
    return success_response(data=items)


async def get_admin_supplements(ctx: RequestContext):
    """管理端查看个人端实际保存的多模态采集，含未关联问卷的独立采集。"""
    from app.handlers.personal import _supplement_dict
    query = ctx.query_params
    try:
        page = max(1, int(query.get("page", 1)))
    except (ValueError, TypeError):
        raise HttpError(400, "页码无效")
    where, params = [], []
    kind = query.get("kind")
    if kind:
        if kind not in ("text", "audio", "image"):
            raise HttpError(400, "采集类型无效")
        where.append("sp.kind = ?")
        params.append(kind)
    if query.get("keyword"):
        where.append("(u.name LIKE ? OR sp.screening_id LIKE ? OR sp.filename LIKE ?)")
        params.extend([f"%{str(query['keyword']).strip()}%"] * 3)
    clause = " WHERE " + " AND ".join(where) if where else ""
    source = " FROM screening_supplements sp LEFT JOIN users u ON sp.user_id = u.id"
    count = await db.query_one_a("SELECT COUNT(*) AS c" + source + clause, params)
    rows = await db.query_a(
        "SELECT sp.*, u.name AS owner_name" + source + clause +
        " ORDER BY sp.created_at DESC, sp.id DESC LIMIT 50 OFFSET ?", params + [(page - 1) * 50])
    items = []
    for row in rows:
        item = _supplement_dict(row)
        url = item.pop("url", None) or ""
        item["hasMedia"] = item["kind"] in ("audio", "image") and url.startswith("/uploads/")
        item["name"] = row.get("owner_name") or "未关联账号"
        items.append(item)
    return success_response(data={"items": items, "total": count["c"] if count else 0,
                                  "page": page, "pageSize": 50})


async def get_admin_supplement_media(ctx: RequestContext, supplement_id: int):
    row = await db.query_one_a(
        "SELECT user_id, kind, url FROM screening_supplements WHERE id = ?", (supplement_id,)
    )
    path = resolve_index_media(row["url"] or "", row["user_id"], row["kind"]) if row else None
    if not path:
        raise HttpError(404, "采集原文件不可用")
    limit = 8 * 1024 * 1024
    try:
        with open(path, "rb") as handle:
            data = handle.read(limit + 1)
    except OSError as exc:
        raise HttpError(404, "采集原文件不可用") from exc
    if not data or len(data) > limit:
        raise HttpError(400, "请选择大小在 0～8MB 之间的文件")
    return success_response(data={
        "content": base64.b64encode(data).decode("ascii"),
        "mimeType": mimetypes.guess_type(path)[0] or "application/octet-stream",
    })


async def delete_admin_screening(ctx: RequestContext, screening_id: str):
    """删除筛查管理里的一条筛查记录（按公开 screening_id 编码寻址）。

    只删这条筛查本身：由它派生出的预警属于独立的临床留痕，予以保留；
    挂在它名下的多模态采集是独立条目，可在多模态列表中单独删除。
    """
    code = str(screening_id).strip()
    if not code:
        raise HttpError(400, "筛查编号不能为空")
    row = await db.query_one_a("SELECT id FROM screenings WHERE screening_id = ?", (code,))
    if not row or not await screening_service.delete_screening(row["id"]):
        raise HttpError(404, "筛查记录不存在")
    return success_response(message="删除成功")


async def delete_admin_supplement(ctx: RequestContext, supplement_id: str):
    """删除筛查管理里的一条多模态采集记录（连带便签与上传的媒体文件）。"""
    try:
        sid = int(supplement_id)
    except (TypeError, ValueError):
        raise HttpError(400, "记录 ID 不正确")

    if not await screening_service.delete_supplement(sid):
        raise HttpError(404, "记录不存在")
    return success_response(data={"deleted": sid})


async def get_admin_alerts(ctx: RequestContext):
    q = ctx.query_params
    where, params = [], []
    if q.get('track') in ('safety', 'routine'):
        where.append('t.track = ?')
        params.append(q['track'])
    if q.get('status') in ('pending', 'processing'):
        where.append(CURRENT_EVIDENCE)
    if q.get("level") in ("green", "yellow", "orange", "red"):
        where.append(f"({CURRENT_LEVEL}) = ?")
        params.append(q["level"])
    if q.get("status") in ("pending", "processing", "resolved", "closed"):
        where.append("a.status = ?")
        params.append(q["status"])
    if q.get("keyword"):
        where.append("(a.name LIKE ? OR a.alert_id LIKE ?)")
        term = f"%{str(q['keyword']).strip()}%"
        params.extend((term, term))
    clause = " WHERE " + " AND ".join(where) if where else ""
    try:
        page = max(1, int(q.get("page", 1)))
    except (ValueError, TypeError):
        page = 1
    # 每页条数可由前端指定（1–100），默认 50；管理端预警列表改成 4 条/页时用它。
    try:
        page_size = int(q.get("page_size", 50))
    except (ValueError, TypeError):
        page_size = 50
    page_size = max(1, min(100, page_size))
    total_row = await db.query_one_a("SELECT COUNT(*) AS c FROM alerts a LEFT JOIN risk_review_tasks t ON t.alert_id=a.alert_id" + clause, params)
    rows = await db.query_a(
        "SELECT a.*, s.screening_id AS public_screening_id, u.name AS assignee_name, t.track, "
        f"{STALE_EVIDENCE} AS stale_evidence, {CURRENT_LEVEL} AS current_level "
        "FROM alerts a LEFT JOIN screenings s ON a.screening_id = s.id "
        "LEFT JOIN users u ON a.assignee_id = u.id LEFT JOIN risk_review_tasks t ON t.alert_id=a.alert_id" + clause +
        " ORDER BY (COALESCE(t.track,'')='safety' AND a.status IN ('pending','processing')) DESC, "
        "(COALESCE(t.track,'')='safety' AND a.level='red') DESC, "
        f"({OPEN_TASK} AND {CURRENT_EVIDENCE} AND ({CURRENT_LEVEL})='red') DESC, "
        "a.created_at DESC, a.id DESC LIMIT ? OFFSET ?",
        params + [page_size, (page - 1) * page_size])
    return success_response(data={
        "items": [_admin_alert_dict(a) for a in rows],
        "total": total_row["c"] if total_row else 0,
        "page": page,
        "pageSize": page_size,
    })


def _admin_alert_dict(a: dict) -> dict:
    return {
        "id": a.get("alert_id"),
        "screeningId": a.get("public_screening_id") or "",
        "name": a.get("name") or "",
        "level": a.get('current_level') or a.get("level") or "green",
        "trigger": a.get("trigger") or "",
        "description": a.get("description") or "",
        "status": a.get("status") or "pending",
        "assignee": a.get("assignee_name") or "未分配",
        "assigneeId": a.get("assignee_id"),
        "followUpNotes": a.get("follow_up_notes") or "",
        "reviewTrack": a.get("track"), "staleEvidence": bool(a.get("stale_evidence")),
        "createdAt": format_dt(a.get("created_at"), "%Y-%m-%d %H:%M"),
        "updatedAt": format_dt(a.get("updated_at"), "%Y-%m-%d %H:%M"),
    }


async def get_admin_alert_detail(ctx: RequestContext, alert_id: str):
    row = await db.query_one_a(
        "SELECT a.*, s.screening_id AS public_screening_id, s.score, s.max_score, "
        "q.name AS questionnaire_name, u.name AS assignee_name, t.track,t.evidence, "
        f"{STALE_EVIDENCE} AS stale_evidence, {CURRENT_LEVEL} AS current_level "
        "FROM alerts a LEFT JOIN screenings s ON a.screening_id = s.id "
        "LEFT JOIN questionnaires q ON s.questionnaire_id = q.id "
        "LEFT JOIN users u ON a.assignee_id = u.id LEFT JOIN risk_review_tasks t ON t.alert_id=a.alert_id "
        "WHERE a.alert_id = ?", (alert_id,))
    if not row:
        raise HttpError(404, "预警不存在")
    history = await db.query_a(
        "SELECT e.id, e.from_status, e.to_status, e.note, e.created_at, "
        "u.name AS actor_name FROM alert_events e "
        "LEFT JOIN users u ON e.actor_id = u.id WHERE e.alert_id = ? "
        "ORDER BY e.created_at DESC, e.id DESC", (row["id"],))
    return success_response(data={
        **_admin_alert_dict(row),
        "score": row.get("score"), "maxScore": row.get("max_score"),
        "questionnaire": row.get("questionnaire_name") or "",
        "reviewEvidence": json.loads(row['evidence']) if row.get('track') == 'routine' else None,
        "history": [{
            "id": event["id"], "fromStatus": event.get("from_status"),
            "toStatus": event["to_status"], "note": event.get("note") or "",
            "actor": event.get("actor_name") or "未知账号",
            "createdAt": format_dt(event.get("created_at"), "%Y-%m-%d %H:%M"),
        } for event in history],
    })


async def update_admin_alert(ctx: RequestContext, alert_id: str):
    row = await db.query_one_a("SELECT id FROM alerts WHERE alert_id = ?", (alert_id,))
    if not row:
        raise HttpError(404, "预警不存在")
    await alert_service.update_alert(row["id"], ctx.body, int(ctx.user["sub"]))
    return await get_admin_alert_detail(ctx, alert_id)


async def get_admin_assignees(ctx: RequestContext):
    rows = await db.query_a(
        "SELECT id, name, role FROM users WHERE is_active = 1 "
        "AND role IN ('admin', 'counselor') ORDER BY name, id")
    return success_response(data=rows)


async def get_admin_cases(ctx: RequestContext):
    q = ctx.query_params
    where, params = [], []
    if q.get("status") in ("active", "monitoring", "closed"):
        where.append("c.status = ?")
        params.append(q["status"])
    if q.get("keyword"):
        where.append("(c.name LIKE ? OR c.case_id LIKE ?)")
        term = f"%{str(q['keyword']).strip()}%"
        params.extend((term, term))
    clause = " WHERE " + " AND ".join(where) if where else ""
    try:
        page = max(1, int(q.get("page", 1)))
    except (ValueError, TypeError):
        page = 1
    total_row = await db.query_one_a("SELECT COUNT(*) AS c FROM cases c" + clause, params)
    owned = ("FROM screenings s WHERE (s.case_id=c.id AND (s.user_id IS NULL OR c.user_id IS NULL OR s.user_id=c.user_id)) "
             "OR (s.case_id IS NULL AND s.user_id=c.user_id AND (SELECT COUNT(*) FROM cases x WHERE x.user_id=c.user_id)=1)")
    rows = await db.query_a(
        f"SELECT c.*, (SELECT COUNT(*) {owned}) AS actual_count, "
        f"(SELECT COALESCE(s.screening_date,s.created_at) {owned} ORDER BY s.created_at DESC,s.id DESC LIMIT 1) AS actual_latest, "
        f"(SELECT s.alert_level {owned} ORDER BY s.created_at DESC,s.id DESC LIMIT 1) AS actual_level FROM cases c" + clause +
        " ORDER BY c.updated_at DESC, c.id DESC LIMIT 50 OFFSET ?", params + [(page - 1) * 50])
    tags_by_case = {case["id"]: [] for case in rows}
    if rows:
        placeholders = ",".join("?" for _ in rows)
        tags = await db.query_a(
            "SELECT a.case_id, t.name FROM case_tags_association a "
            "JOIN case_tag_master t ON a.tag_id = t.id "
            f"WHERE a.case_id IN ({placeholders}) ORDER BY t.name",
            [case["id"] for case in rows])
        for tag in tags:
            tags_by_case[tag["case_id"]].append(tag["name"])
    return success_response(data={
        "items": [await _admin_case_dict(c, tags_by_case[c["id"]]) for c in rows],
        "total": total_row["c"] if total_row else 0, "page": page, "pageSize": 50,
    })


async def _admin_case_dict(c: dict, tags: list = None) -> dict:
    if tags is None:
        tag_rows = await db.query_a(
            "SELECT t.name FROM case_tags_association a "
            "JOIN case_tag_master t ON a.tag_id = t.id WHERE a.case_id = ? ORDER BY t.name",
            (c["id"],))
        tags = [tag["name"] for tag in tag_rows]
    from app.services import risk_summary
    current_risk=None
    if c.get('user_id') is not None:
        count=await db.query_one_a('SELECT COUNT(*) AS n FROM cases WHERE user_id=?',(c['user_id'],))
        if count['n']==1:current_risk=await risk_summary.summary(c['user_id'])
    return {
        "id": c["case_id"], "userId": c.get("user_id"),
        "name": c.get("name") or "", "age": c.get("age"),
        "gender": c.get("gender") or "", "department": c.get("department") or "",
        "tags": tags,
        "screeningCount": c.get("actual_count", c.get("screening_count")) or 0,
        "lastScreening": format_dt(c.get("actual_latest", c.get("last_screening_date"))),
        "alertLevel": current_risk['level'] if current_risk else 'unknown',
        "riskSummary": current_risk,
        "status": c.get("status") or "active",
        "notes": c.get("notes") or "",
    }


async def get_admin_case_detail(ctx: RequestContext, case_id: str):
    case = await db.query_one_a("SELECT * FROM cases WHERE case_id = ?", (case_id,))
    if not case:
        raise HttpError(404, "案例不存在")
    from app.services import case_context, agent_workspace
    from app.handlers.personal import _supplement_dict
    context = await case_context.load(case)
    case["actual_count"] = len(context["screenings"])
    case["actual_latest"] = (context["screenings"][0].get("screening_date") or context["screenings"][0].get("created_at")) if context["screenings"] else None
    case["actual_level"] = context["screenings"][0].get("alert_level") if context["screenings"] else None
    screenings = [{"id": s["screening_id"], "score": s["score"], "maxScore": s["max_score"],
                   "alertLevel": s["alert_level"], "date": s["screening_date"] or s["created_at"],
                   "questionnaire": s["questionnaire"]} for s in context["screenings"]]
    alerts = [{"id": a["alert_id"], "level": a["level"], "status": a["status"],
               "createdAt": a["created_at"]} for a in context["alerts"]]
    supplements = []
    for row in context["supplements"]:
        item = _supplement_dict(row)
        item.pop("url", None)
        supplements.append(item)
    subject = f"case:{case['id']}"
    state = await case_context.assessment_state(subject)
    tasks = [task for task in await agent_workspace.tasks_for("live")
             if task["subject"] == subject] if await db.query_one_a(
                 "SELECT name FROM sqlite_master WHERE type='table' AND name='agent_workspace_tasks'") else []
    follow_ups = await db.query_a(
        "SELECT id, event_type AS type, title, description, event_date AS date "
        "FROM case_timeline WHERE case_id = ? ORDER BY event_date DESC, id DESC", (case["id"],))
    level_labels = {"green": "绿色", "yellow": "黄色", "orange": "橙色", "red": "红色"}
    timeline = [{**event, "date": format_dt(event.get("date"), "%Y-%m-%d %H:%M")}
                for event in follow_ups]
    timeline.extend({
        "id": f"screening:{item['id']}", "type": "screening",
        "title": f"完成{item.get('questionnaire') or '量表'}筛查",
        "description": f"得分 {item.get('score')} / {item.get('maxScore')}",
        "date": format_dt(item.get("date"), "%Y-%m-%d %H:%M"),
    } for item in screenings)
    timeline.extend({
        "id": f"alert:{item['id']}", "type": "alert",
        "title": f"产生{level_labels.get(item.get('level'), '未知等级')}预警",
        "description": f"预警编号 {item['id']}",
        "date": format_dt(item.get("createdAt"), "%Y-%m-%d %H:%M"),
    } for item in alerts)
    timeline.extend({"id": f"supplement:{item['id']}", "type": "supplement",
                     "title": {"text": "新增文本采集", "audio": "新增语音采集", "image": "新增图像采集"}.get(item["kind"], "新增采集"),
                     "description": item.get("filename") or item.get("description") or "",
                     "date": item["createdAt"]} for item in supplements)
    task_actions = {"proposed": "生成任务草案", "confirm": "确认分配", "modify": "调整任务",
                    "reject": "拒绝草案", "complete": "完成任务", "followup": "记录随访"}
    timeline.extend({"id": f"task:{task['id']}:{index}", "type": "task",
                     "title": task_actions.get(event.get("action"), "任务更新"),
                     "description": task["title"] + (" · " + event["note"] if event.get("note") else ""),
                     "date": format_dt(str(event.get("at") or "").replace("T", " "), "%Y-%m-%d %H:%M")}
                    for task in tasks for index, event in enumerate(task["events"]))
    timeline.sort(key=lambda event: event.get("date") or "", reverse=True)
    # screenings / alerts 这里原来直接把**原始行**返回，而它们的 date/createdAt
    # 是 sqlite 里的裸字符串（2026-10-14 13:53:29.910839），于是微秒会显示到
    # 案例详情的"筛查记录/预警历史"里。timeline 那份虽然格式化过，但页面读的是
    # screenings[].date，所以这里也必须格式化一遍。
    return success_response(data={
        **(await _admin_case_dict(case)),
        "screenings": [{**item, "date": format_dt(item.get("date"), "%Y-%m-%d %H:%M")}
                       for item in screenings],
        "alerts": [{**item, "createdAt": format_dt(item.get("createdAt"), "%Y-%m-%d %H:%M")}
                   for item in alerts],
        "timeline": timeline,
        "supplements": supplements, "tasks": tasks, "agentSubject": subject,
        "assessmentState": state, "ownershipAmbiguous": context["ambiguous"],
    })


async def get_admin_work_queue(ctx: RequestContext):
    from app.services import agent_workspace
    await agent_workspace.ensure_schema()
    today = datetime.now(timezone(timedelta(hours=8))).date().isoformat()
    counts = await db.query_one_a(
        "SELECT COUNT(*) AS open, SUM(CASE WHEN a.assignee_id IS NULL THEN 1 ELSE 0 END) AS unassigned "
        "FROM alerts a LEFT JOIN risk_review_tasks t ON t.alert_id=a.alert_id "
        f"WHERE {OPEN_TASK} AND {CURRENT_EVIDENCE}")
    today_counts = await db.query_one_a(
        "SELECT COUNT(*) AS n FROM alerts a LEFT JOIN risk_review_tasks t ON t.alert_id=a.alert_id "
        f"WHERE {OPEN_TASK} AND {CURRENT_EVIDENCE} AND a.assignee_id IS NULL AND date(a.created_at,'+8 hours')=?", (today,))
    tasks = await agent_workspace.tasks_for("live")
    active = [t for t in tasks if t["state"] not in ("completed", "rejected")]
    overdue = [t for t in active if t["due_at"] < today]
    due = [t for t in active if t["due_at"] == today]
    case_codes = {f"case:{c['id']}": c["case_id"] for c in await db.query_a("SELECT id,case_id FROM cases")}
    return success_response(data={
        "date": today, "timezone": "Asia/Shanghai",
        "openAlerts": counts["open"] or 0, "unassignedAlerts": counts["unassigned"] or 0,
        "todayUnassignedAlerts": today_counts["n"] or 0,
        "dueToday": len(due), "overdue": len(overdue),
        "pendingReview": sum(t["state"] == "proposed" for t in active),
        "tasks": [{**t, "caseId": case_codes.get(t["subject"])} for t in
                  sorted(active, key=lambda t: (t["due_at"], t["id"]))],
    })


async def update_admin_case(ctx: RequestContext, case_id: str):
    case = await db.query_one_a("SELECT id FROM cases WHERE case_id = ?", (case_id,))
    if not case:
        raise HttpError(404, "案例不存在")
    data = ctx.body
    if set(data) - {"status", "notes"}:
        raise HttpError(400, "只允许更新案例状态和备注")
    status = data.get("status")
    if status is not None and status not in ("active", "monitoring", "closed"):
        raise HttpError(400, "无效的案例状态")
    if status is not None:
        previous = await db.query_one_a("SELECT status FROM cases WHERE id = ?", (case["id"],))
        await db.execute_a(
            "UPDATE cases SET status = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (status, case["id"]))
        if previous and previous["status"] != status:
            labels = {"active": "进行中", "monitoring": "持续观察", "closed": "已结案"}
            await db.execute_a(
                "INSERT INTO case_timeline (case_id, event_type, title, description, event_date) "
                "VALUES (?, 'status', ?, ?, CURRENT_TIMESTAMP)",
                (case["id"], "案例状态更新", f"{labels.get(previous['status'], previous['status'])} → {labels[status]}"))
    if "notes" in data:
        await db.execute_a(
            "UPDATE cases SET notes = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (str(data["notes"]).strip(), case["id"]))
    return await get_admin_case_detail(ctx, case_id)


async def add_admin_case_event(ctx: RequestContext, case_id: str):
    case = await db.query_one_a("SELECT id FROM cases WHERE case_id = ?", (case_id,))
    if not case:
        raise HttpError(404, "案例不存在")
    title = str(ctx.body.get("title") or "").strip()
    description = str(ctx.body.get("description") or "").strip()
    if not title or not description:
        raise HttpError(400, "跟进标题和内容不能为空")
    await db.execute_a(
        "INSERT INTO case_timeline (case_id, event_type, title, description, event_date) "
        "VALUES (?, 'follow_up', ?, ?, CURRENT_TIMESTAMP)",
        (case["id"], title, description))
    return await get_admin_case_detail(ctx, case_id)


async def admin_search(ctx: RequestContext):
    """管理端检索：与个人端共用跨模态检索链路（文本 / 图像 / 语音查询）。"""
    data = ctx.body or {}
    query = data.get("query", "")
    raw_results, info, modality, mf = await perform_search(
        data, default_top_k=10, viewer=viewer_of(ctx))
    results = [to_frontend_hit(r) for r in raw_results]

    rag_engine = get_rag_engine()
    report = await rag_engine.generate_report({
        "id": 0, "name": "综合检索报告", "questionnaire": "综合评估",
        "score": 0, "max_score": 100, "alert_level": "green",
    })
    if isinstance(report, dict) and "risk_level" in report:
        report["riskLevel"] = report.pop("risk_level")

    return success_response(data={
        "results": results, "report": report, "query": query,
        "modality": modality, "modality_filter": mf, "index": info,
    })


def _collection_json(value):
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {}
        except (ValueError, TypeError):
            return {}
    return {}


def _collection_level(analysis):
    level = str(analysis.get("level") or "").lower()
    return level if level in ("green", "yellow", "orange", "red") else "green"


def _collection_status(analysis):
    if not analysis:
        return "pending"
    return "flagged" if _collection_level(analysis) in ("orange", "red") else "done"


def _collection_emotion(analysis):
    if not analysis:
        return "待分析"
    return {"red": "高风险", "orange": "需关注",
            "yellow": "轻度关注", "green": "正常"}[_collection_level(analysis)]


def _collection_time(value):
    return str(value or "")[:16]


_COLLECTION_KEYWORDS = ("压力", "睡眠", "焦虑", "抑郁", "难过", "孤独",
                        "疲惫", "人际", "学习", "家庭")


async def get_admin_data_collection(ctx: RequestContext):
    """管理端多模态采集列表：合并个人端补充材料与上传文件，按时间倒序。"""
    text_rows, audio_rows, image_rows = [], [], []

    supplements = await db.query_a(
        "SELECT sp.id, sp.kind, sp.text, sp.filename, sp.url, sp.description, "
        "sp.analysis, sp.created_at, COALESCE(u.name, u.username, '未知用户') AS username "
        "FROM screening_supplements sp "
        "LEFT JOIN screenings s ON s.screening_id = sp.screening_id "
        "LEFT JOIN users u ON u.id = COALESCE(sp.user_id, s.user_id) "
        "ORDER BY sp.created_at DESC, sp.id DESC LIMIT 500")
    for row in supplements:
        kind = str(row["kind"] or "").lower()
        analysis = _collection_json(row["analysis"])
        level = _collection_level(analysis)
        status = _collection_status(analysis)
        submit_at = _collection_time(row["created_at"])
        username = row["username"]
        filename = row["filename"] or ""
        content = str(row["text"] or row["description"] or "")
        if kind == "text":
            text_rows.append({
                "id": f"SUP-{row['id']}",
                "username": username,
                "submitAt": submit_at,
                "wordCount": len(content),
                "preview": content[:80] or "（空文本）",
                "sentiment": _collection_emotion(analysis),
                "keywords": [word for word in _COLLECTION_KEYWORDS if word in content][:5],
                "analysisStatus": status,
                "riskLevel": level,
            })
        elif kind == "audio":
            audio_rows.append({
                "id": f"SUP-{row['id']}",
                "username": username,
                "submitAt": submit_at,
                "duration": "-",
                "source": "录制" if "record" in filename.lower() or "录音" in filename else "上传",
                "filename": filename or "未命名语音",
                "emotion": _collection_emotion(analysis),
                "speechRate": "-",
                "analysisStatus": status,
                "riskLevel": level,
            })
        elif kind == "image":
            image_rows.append({
                "id": f"SUP-{row['id']}",
                "username": username,
                "submitAt": submit_at,
                "filename": filename or "未命名图片",
                "type": "其他",
                "analysisStatus": status,
                "annotation": str(row["description"] or analysis.get("conclusion") or "未标注")[:120],
                "riskLevel": level,
            })

    media = await db.query_a(
        "SELECT mf.id, mf.file_type, mf.file_name, mf.description, mf.analysis_result, "
        "mf.created_at, COALESCE(u.name, u.username, '未知用户') AS username "
        "FROM media_files mf LEFT JOIN users u ON u.id = mf.uploaded_by "
        "ORDER BY mf.created_at DESC, mf.id DESC LIMIT 500")
    for row in media:
        kind = str(row["file_type"] or "").lower()
        analysis = _collection_json(row["analysis_result"])
        level = _collection_level(analysis)
        status = _collection_status(analysis)
        submit_at = _collection_time(row["created_at"])
        username = row["username"]
        filename = row["file_name"] or ""
        content = str(row["description"] or "")
        if kind == "text":
            text_rows.append({
                "id": f"MED-{row['id']}",
                "username": username,
                "submitAt": submit_at,
                "wordCount": len(content),
                "preview": content[:80] or "（空文本）",
                "sentiment": _collection_emotion(analysis),
                "keywords": [word for word in _COLLECTION_KEYWORDS if word in content][:5],
                "analysisStatus": status,
                "riskLevel": level,
            })
        elif kind == "audio":
            audio_rows.append({
                "id": f"MED-{row['id']}",
                "username": username,
                "submitAt": submit_at,
                "duration": "-",
                "source": "录制" if "record" in filename.lower() or "录音" in filename else "上传",
                "filename": filename or "未命名语音",
                "emotion": _collection_emotion(analysis),
                "speechRate": "-",
                "analysisStatus": status,
                "riskLevel": level,
            })
        elif kind == "image":
            image_rows.append({
                "id": f"MED-{row['id']}",
                "username": username,
                "submitAt": submit_at,
                "filename": filename or "未命名图片",
                "type": "其他",
                "analysisStatus": status,
                "annotation": content or str(analysis.get("conclusion") or "未标注")[:120],
                "riskLevel": level,
            })

    for rows in (text_rows, audio_rows, image_rows):
        rows.sort(key=lambda item: item["submitAt"], reverse=True)

    return success_response(data={
        "textSubmissions": text_rows,
        "audioSubmissions": audio_rows,
        "imageSubmissions": image_rows,
    })

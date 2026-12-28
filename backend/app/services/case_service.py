"""案例业务服务（原生 SQL，替代 SQLAlchemy ORM）。"""
from typing import Optional
import uuid

from app.core.dates import format_dt
from app.db import database as db


async def generate_case_id() -> str:
    return f"CASE-{uuid.uuid4().hex[:6].upper()}"


async def get_all_tags() -> list:
    return await db.query_a("SELECT * FROM case_tag_master ORDER BY id")


async def create_tag(data: dict) -> dict:
    row_id = await db.execute_a(
        "INSERT INTO case_tag_master (name, color, description) VALUES (?, ?, ?)",
        (data.get("name"), data.get("color", "#3b82f6"), data.get("description")),
    )
    return await db.query_one_a("SELECT * FROM case_tag_master WHERE id = ?", (row_id,))


async def get_cases(page: int = 1, page_size: int = 10, alert_level: Optional[str] = None,
              status: Optional[str] = None, keyword: Optional[str] = None) -> dict:
    where, params = [], []
    if status:
        where.append("c.status = ?")
        params.append(status)
    if keyword:
        where.append("c.name LIKE ?")
        params.append(f"%{keyword}%")

    where_sql = (" WHERE " + " AND ".join(where)) if where else ""
    total_row = await db.query_one_a(
        "SELECT COUNT(*) AS c FROM cases c" + where_sql, params
    )
    total=total_row['c']

    offset = (page - 1) * page_size
    rows = await db.query_a(
        "SELECT * FROM cases c" + where_sql + " ORDER BY c.updated_at DESC, c.id ASC" + ('' if alert_level else ' LIMIT ? OFFSET ?'),
        params if alert_level else params + [page_size, offset],
    )
    from app.services import risk_summary
    risks = {uid: result async for uid, result in risk_summary.summaries(
        (r["user_id"] for r in rows), unique_cases=True)}
    tags = {r["id"]: [] for r in rows}
    for start in range(0, len(rows), 100):
        ids = [r["id"] for r in rows[start:start+100]]
        marks = ",".join("?" for _ in ids)
        for tag in await db.query_a(
            "SELECT a.case_id, t.name FROM case_tags_association a JOIN case_tag_master t ON a.tag_id=t.id "
            f"WHERE a.case_id IN ({marks}) ORDER BY a.case_id, a.tag_id", ids):
            tags[tag["case_id"]].append(tag["name"])
    items = [_case_fields(r, tags[r["id"]], risks.get(r["user_id"])) for r in rows]
    if alert_level:
        items=[r for r in items if r['alert_level']==alert_level];total=len(items)
        items=items[offset:offset+page_size]
    return {"items": items, "total": total}


def _fmt_date(v):
    """None 兜底（而不是空串）—— 由 app.core.dates 统一实现，见那里的说明。"""
    return format_dt(v, fallback=None)


async def _case_to_dict(r: dict) -> dict:
    tags = [t["name"] for t in await db.query_a(
        "SELECT t.name FROM case_tags_association a JOIN case_tag_master t ON a.tag_id = t.id "
        "WHERE a.case_id = ?", (r["id"],))]
    from app.services import risk_summary
    current=None
    if r.get('user_id') is not None:
        count=await db.query_one_a('SELECT COUNT(*) AS n FROM cases WHERE user_id=?',(r['user_id'],))
        if count['n']==1:current=await risk_summary.summary(r['user_id'])
    return _case_fields(r, tags, current)


def _case_fields(r, tags, current):
    return {
        "id": r.get("id"),
        "case_id": r.get("case_id"),
        "name": r.get("name"),
        "age": r.get("age"),
        "gender": r.get("gender"),
        "department": r.get("department"),
        "alert_level": current['level'] if current else 'unknown',
        "risk_summary": current,
        "status": r.get("status"),
        "screening_count": r.get("screening_count"),
        "last_screening": _fmt_date(r.get("last_screening_date")),
        "tags": tags,
        "notes": r.get("notes"),
    }


async def get_case_by_id(case_id: int) -> Optional[dict]:
    row = await db.query_one_a("SELECT * FROM cases WHERE id = ?", (case_id,))
    if not row:
        return None
    return await _case_to_dict(row)


async def create_case(data: dict) -> dict:
    case_id = await generate_case_id()
    row_id = await db.execute_a(
        "INSERT INTO cases (case_id, user_id, name, age, gender, department, phone, id_number, "
        "alert_level, status, counselor_id, notes, screening_count, last_screening_date, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'green', 'active', ?, ?, ?, ?, CURRENT_TIMESTAMP)",
        (
            case_id, data.get("user_id"), data.get("name"), data.get("age"), data.get("gender"),
            data.get("department"), data.get("phone"), data.get("id_number"),
            data.get("counselor_id"), data.get("notes"), data.get("screening_count", 0),
            data.get("last_screening_date"),
        ),
    )
    row = await db.query_one_a("SELECT * FROM cases WHERE id = ?", (row_id,))
    await _set_case_tags(row_id, data.get("tags"))
    # 自动建立的个人案例只承载业务跟进，不把用户资料额外写入公共检索池。
    if not data.get("index", True):
        return await get_case_by_id(row_id)
    # 方案 1：新建案例后增量写入哈希索引
    try:
        from app.engines import get_hashing_engine
        tags = [t["name"] for t in await db.query_a(
            "SELECT t.name FROM case_tags_association a JOIN case_tag_master t ON a.tag_id = t.id "
            "WHERE a.case_id = ?", (row_id,))]
        get_hashing_engine().index_case_sync({
            "id": f"case-{row['id']}",
            "summary": f"{row['name']}。{row['notes'] or ''}",
            "tags": tags,
            "alert_level": row["alert_level"],
            "modality": "text",
            "date": row["created_at"].date().isoformat() if row["created_at"] else "",
            # 案例由咨询师在管理端建立，属于机构内部数据，直接进公共池
            "scope": "public",
        })
    except Exception:
        pass
    return await get_case_by_id(row_id)


async def ensure_personal_case(user_id: int, profile: dict = None) -> Optional[dict]:
    """确保启用中的个人账号有且仅有一个明确案例；历史歧义仍需人工处理。"""
    if user_id is None:
        return None
    cases = await db.query_a("SELECT * FROM cases WHERE user_id = ?", (user_id,))
    if len(cases) == 1:
        return cases[0]
    if len(cases) > 1:
        return None
    user = await db.query_one_a(
        "SELECT id, username, name, department, phone FROM users "
        "WHERE id = ? AND role = 'user' AND is_active = 1", (user_id,))
    if not user:
        return None
    source = profile or {}
    await create_case({
        "user_id": user_id,
        "name": source.get("name") or user["name"] or user["username"],
        "age": source.get("age"),
        "gender": source.get("gender"),
        "department": source.get("department") or user.get("department"),
        "phone": source.get("phone") or user.get("phone"),
        "index": False,
    })
    return await db.query_one_a(
        "SELECT * FROM cases WHERE user_id = ? ORDER BY id DESC LIMIT 1", (user_id,))


async def refresh_personal_case_stats(user_id: int) -> None:
    """从当前量表账本刷新缓存；零量表时清空日期并保留现有风险层级。"""
    if user_id is None:
        return
    cases = await db.query_a("SELECT id FROM cases WHERE user_id = ?", (user_id,))
    if len(cases) != 1:
        return
    count = await db.query_one_a(
        "SELECT COUNT(*) AS c FROM screenings WHERE user_id = ?", (user_id,))
    latest = await db.query_one_a(
        "SELECT alert_level, screening_date FROM screenings WHERE user_id = ? "
        "ORDER BY created_at DESC, id DESC LIMIT 1", (user_id,))
    await db.execute_a(
        "UPDATE cases SET screening_count = ?, last_screening_date = ?, "
        "alert_level = COALESCE(?, alert_level), updated_at = CURRENT_TIMESTAMP WHERE id = ?",
        (count["c"], latest["screening_date"] if latest else None,
         latest["alert_level"] if latest else None, cases[0]["id"]))


async def sync_personal_case(user_id: int, screening: dict) -> None:
    """量表提交时建案、刷新统计并关联当前记录，不通过姓名匹配旧档案。"""
    case = await ensure_personal_case(user_id, screening)
    if not case:
        return
    await refresh_personal_case_stats(user_id)
    await db.execute_a(
        "UPDATE screenings SET case_id=? WHERE id=? AND user_id=? AND case_id IS NULL",
        (case["id"], screening["id"], user_id))


async def update_case(case_id: int, data: dict) -> Optional[dict]:
    row = await db.query_one_a("SELECT * FROM cases WHERE id = ?", (case_id,))
    if not row:
        return None
    allowed = ("name", "age", "gender", "department", "phone", "id_number", "alert_level",
               "status", "counselor_id", "notes", "screening_count", "last_screening_date")
    sets, params = [], []
    for k in allowed:
        if k in data and data[k] is not None:
            sets.append(f"{k} = ?")
            params.append(data[k])
    if sets:
        params.append(case_id)
        await db.execute_a(
            "UPDATE cases SET " + ", ".join(sets) + ", updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            params,
        )
    if data.get("tags") is not None:
        await _set_case_tags(case_id, data["tags"])
    return await get_case_by_id(case_id)


async def delete_case(case_id: int) -> bool:
    row = await db.query_one_a("SELECT * FROM cases WHERE id = ?", (case_id,))
    if not row:
        return False
    await db.execute_a("DELETE FROM case_tags_association WHERE case_id = ?", (case_id,))
    await db.execute_a("DELETE FROM case_timeline WHERE case_id = ?", (case_id,))
    await db.execute_a("DELETE FROM cases WHERE id = ?", (case_id,))
    return True


async def _set_case_tags(case_id: int, tags) -> None:
    """按标签名列表设置案例标签（先清空再按名称匹配插入）。"""
    if tags is None:
        return
    await db.execute_a("DELETE FROM case_tags_association WHERE case_id = ?", (case_id,))
    for name in tags:
        tag = await db.query_one_a("SELECT * FROM case_tag_master WHERE name = ?", (name,))
        if tag:
            await db.execute_a(
                "INSERT INTO case_tags_association (case_id, tag_id) VALUES (?, ?)",
                (case_id, tag["id"]),
            )


async def get_timeline(case_id: int) -> list:
    return await db.query_a(
        "SELECT * FROM case_timeline WHERE case_id = ? ORDER BY event_date DESC, id DESC",
        (case_id,),
    )


async def add_timeline_event(case_id: int, data: dict) -> dict:
    row_id = await db.execute_a(
        "INSERT INTO case_timeline (case_id, event_type, title, description, event_date, created_at) "
        "VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)",
        (case_id, data.get("event_type"), data.get("title"), data.get("description"),
         data.get("event_date")),
    )
    return await db.query_one_a("SELECT * FROM case_timeline WHERE id = ?", (row_id,))

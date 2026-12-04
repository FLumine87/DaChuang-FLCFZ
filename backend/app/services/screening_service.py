"""筛查业务服务（原生 SQL，async；Worker 下 await D1，本地走 sqlite3）。"""
from datetime import datetime
import os
from typing import Optional
import uuid

from app.db import database as db


async def get_all_questionnaires() -> list:
    return await db.query_a("SELECT * FROM questionnaires WHERE is_active = 1 ORDER BY id")


async def create_questionnaire(data: dict) -> dict:
    row_id = await db.execute_a(
        "INSERT INTO questionnaires (code, name, description, max_score, questions, scoring_rules, is_active) "
        "VALUES (?, ?, ?, ?, ?, ?, 1)",
        (data.get("code"), data.get("name"), data.get("description"),
         data.get("max_score", 0), data.get("questions"), data.get("scoring_rules")),
    )
    return await db.query_one_a("SELECT * FROM questionnaires WHERE id = ?", (row_id,))


async def get_screenings(page: int = 1, page_size: int = 10, status: Optional[str] = None,
                         alert_level: Optional[str] = None, questionnaire_id: Optional[int] = None,
                         keyword: Optional[str] = None) -> dict:
    where, params = [], []
    if status:
        where.append("s.status = ?")
        params.append(status)
    if alert_level:
        where.append("s.alert_level = ?")
        params.append(alert_level)
    if questionnaire_id:
        where.append("s.questionnaire_id = ?")
        params.append(questionnaire_id)
    if keyword:
        where.append("s.name LIKE ?")
        params.append(f"%{keyword}%")

    where_sql = (" WHERE " + " AND ".join(where)) if where else ""
    base = (
        "SELECT s.*, q.name AS questionnaire_name, u.name AS counselor_name "
        "FROM screenings s "
        "LEFT JOIN questionnaires q ON s.questionnaire_id = q.id "
        "LEFT JOIN users u ON s.counselor_id = u.id"
    )
    total = (await db.query_one_a(
        "SELECT COUNT(*) AS c FROM screenings s" + where_sql, params))["c"]

    offset = (page - 1) * page_size
    rows = await db.query_a(
        base + where_sql + " ORDER BY s.created_at DESC LIMIT ? OFFSET ?",
        params + [page_size, offset],
    )
    return {"items": [_screening_to_dict(r) for r in rows], "total": total}


def _screening_to_dict(r: dict) -> dict:
    return {
        "id": r.get("id"),
        "screening_id": r.get("screening_id"),
        "name": r.get("name"),
        "age": r.get("age"),
        "gender": r.get("gender"),
        "questionnaire_name": r.get("questionnaire_name"),
        "score": r.get("score"),
        "max_score": r.get("max_score"),
        "status": r.get("status"),
        "alert_level": r.get("alert_level"),
        "screening_date": r.get("screening_date"),
        "created_at": r.get("created_at"),
        "counselor_name": r.get("counselor_name"),
    }


async def get_screening_by_id(screening_id: int) -> Optional[dict]:
    row = await db.query_one_a(
        "SELECT s.*, q.name AS questionnaire_name FROM screenings s "
        "LEFT JOIN questionnaires q ON s.questionnaire_id = q.id WHERE s.id = ?",
        (screening_id,),
    )
    if row:
        from app.services.screening_assessment import _json
        stored = _json(row.get("answers"))
        if "values" in stored:
            row["answers"] = stored["values"]
            metadata = _json(stored.get("_meta"))
            row["questionnaireVersion"] = metadata.get("questionnaireVersion")
            row["answerEncoding"] = metadata.get("answerEncoding")
    return row


async def create_screening(data: dict) -> dict:
    screening_id = f"SCR-{uuid.uuid4().hex[:6].upper()}"
    q = await db.query_one_a("SELECT * FROM questionnaires WHERE id = ?", (data.get("questionnaire_id"),))
    max_score = q["max_score"] if q else data.get("max_score", 100)
    row_id = await db.execute_a(
        "INSERT INTO screenings (screening_id, user_id, name, age, gender, department, phone, "
        "questionnaire_id, score, max_score, answers, status, alert_level, counselor_id, notes, "
        "screening_date, consent_status) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            screening_id, data.get("user_id"), data.get("name", "匿名用户"), data.get("age"), data.get("gender"),
            data.get("department"), data.get("phone"), data.get("questionnaire_id"),
            data.get("score", 0), max_score, data.get("answers"),
            data.get("status", "pending"), data.get("alert_level", "green"),
            data.get("counselor_id"), data.get("notes"),
            data.get("screening_date") or datetime.now(),
            # 只有个人端在用户点了「同意上传」后才会传 agreed；其余路径保持 unknown
            data.get("consent_status") or "unknown",
        ),
    )
    row = await db.query_one_a("SELECT * FROM screenings WHERE id = ?", (row_id,))
    # 方案 1：新建筛查后增量写入哈希索引（Worker 下引擎为 Mock，幂等无副作用）
    await _index_into_hashing({
        "id": f"scr-{row['id']}",
        "record_id": f"scr-{row['id']}",
        "user_id": row.get("user_id"),
        "summary": f"{row['name']}。{row['answers'] or ''} {row['notes'] or ''}",
        "alert_level": row["alert_level"],
        "modality": "text",
        "date": str(row["created_at"])[:10] if row["created_at"] else "",
    })
    return row


async def update_screening(screening_id: int, data: dict) -> Optional[dict]:
    row = await get_screening_by_id(screening_id)
    if not row:
        return None
    allowed = ("name", "age", "gender", "department", "phone", "score", "max_score",
               "answers", "status", "alert_level", "counselor_id", "notes", "screening_date")
    sets, params = [], []
    for k in allowed:
        if k in data and data[k] is not None:
            sets.append(f"{k} = ?")
            params.append(data[k])
    if sets:
        params.append(screening_id)
        await db.execute_a(
            "UPDATE screenings SET " + ", ".join(sets) + ", updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            params,
        )
    return await get_screening_by_id(screening_id)


async def delete_screening(screening_id: int) -> bool:
    row = await get_screening_by_id(screening_id)
    if not row:
        return False
    from app.engines import get_hashing_engine
    get_hashing_engine().delete_record_sync(f"scr-{screening_id}")
    await db.execute_a("DELETE FROM screenings WHERE id = ?", (screening_id,))
    return True


async def delete_supplement(supplement_id: int, *, user_id: Optional[int] = None) -> bool:
    sql = "SELECT user_id, url FROM screening_supplements WHERE id = ?"
    params = (supplement_id,)
    if user_id is not None:
        sql += " AND user_id = ?"
        params += (user_id,)
    row = await db.query_one_a(sql, params)
    if not row:
        return False

    from app.engines import get_hashing_engine
    from app.handlers.upload import resolve_upload_path

    get_hashing_engine().delete_record_sync(f"sup-{supplement_id}")
    await db.batch_a([
        ("DELETE FROM supplement_notes WHERE supplement_id = ?", (supplement_id,)),
        ("DELETE FROM screening_supplements WHERE id = ?", (supplement_id,)),
    ])
    url = (row["url"] or "").strip()
    path = resolve_upload_path(url)
    if path:
        shared = await db.query_one_a("SELECT id FROM screening_supplements WHERE url = ? LIMIT 1", (url,))
        owned = await db.query_one_a(
            "SELECT id FROM media_files WHERE file_path = ? AND uploaded_by = ?", (url, row["user_id"])
        )
        if owned and not shared:
            try:
                os.remove(path)
            except OSError:
                pass
    return True


async def complete_screening(screening_id: int, score: int) -> Optional[dict]:
    row = await get_screening_by_id(screening_id)
    if not row:
        return None
    alert_level = await _calculate_alert_level(row["questionnaire_id"], score)
    # A low total never hides an endorsed PHQ-9 safety item.
    from app.services.screening_assessment import _scale_result
    scale_result = _scale_result({**row, "status": "completed"})
    if scale_result and scale_result["safetyStatus"] == "needs_review":
        alert_level = "orange"
    await db.execute_a(
        "UPDATE screenings SET score = ?, status = 'completed', alert_level = ?, "
        "screening_date = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
        (score, alert_level, datetime.now(), screening_id),
    )
    row = await get_screening_by_id(screening_id)
    await _create_alert_if_needed(row)
    await _index_into_hashing({
        "id": f"scr-{row['id']}",
        "record_id": f"scr-{row['id']}",
        "user_id": row.get("user_id"),
        "summary": f"{row['name']}。{row['answers'] or ''} {row['notes'] or ''}",
        "alert_level": row["alert_level"],
        "modality": "text",
        "date": str(row["created_at"])[:10] if row["created_at"] else "",
    })
    return row


async def _calculate_alert_level(questionnaire_id: int, score: int) -> str:
    from app.services.screening_assessment import SPECS, classify_scale_score
    questionnaire = await db.query_one_a("SELECT code FROM questionnaires WHERE id=?", (questionnaire_id,))
    if questionnaire and questionnaire["code"] in SPECS:
        return classify_scale_score(questionnaire["code"], score)[0]
    rules = await db.query_a(
        "SELECT * FROM alert_rules WHERE questionnaire_id = ? AND is_active = 1 "
        "ORDER BY priority DESC",
        (questionnaire_id,),
    )
    for rule in rules:
        min_score = rule.get("min_score") or 0
        max_score = rule.get("max_score")
        if min_score <= score <= (max_score if max_score is not None else float("inf")):
            return rule["alert_level"]
    if score >= 80:
        return "red"
    elif score >= 60:
        return "orange"
    elif score >= 40:
        return "yellow"
    return "green"


async def _create_alert_if_needed(screening: dict) -> None:
    if screening.get("alert_level") not in ("orange", "red"):
        return
    alert_id = f"ALT-{uuid.uuid4().hex[:6].upper()}"
    trigger = f"{screening.get('questionnaire_name') or '量表'} 得分 {screening.get('score')}"
    alert_row_id = await db.execute_a(
        "INSERT INTO alerts (alert_id, screening_id, name, level, trigger, description, status, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, 'pending', CURRENT_TIMESTAMP)",
        (
            alert_id, screening["id"], screening["name"], screening["alert_level"],
            trigger, f"筛查得分触发{screening['alert_level']}级预警",
        ),
    )
    alert = await db.query_one_a("SELECT * FROM alerts WHERE id = ?", (alert_row_id,))
    if alert:
        await _index_into_hashing({
            "id": f"alt-{alert['id']}",
            "summary": f"{alert['name']}。{alert['trigger'] or ''} {alert['description'] or ''}",
            "alert_level": alert["level"],
            "modality": "text",
            "date": str(alert["created_at"])[:10] if alert["created_at"] else "",
            # 预警是系统由筛查结果派生的数据，不含新的用户输入，无需再过人工审核
            "scope": "public",
        })


async def _index_into_hashing(case_data: dict) -> None:
    """把一条记录增量写入哈希检索引擎（失败不影响主流程；Worker 下引擎为 Mock）。"""
    try:
        from app.engines import get_hashing_engine
        get_hashing_engine().index_case_sync(case_data)
    except Exception:
        pass

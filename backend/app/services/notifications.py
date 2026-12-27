"""Private web notifications for work already recorded in the business tables."""
from urllib.parse import urlencode

from app.core.exceptions import HttpError
from app.db import database as db
from app.services import review_requests_service as reviews
from app.services.risk_queue import CURRENT_EVIDENCE


LEGACY_NOTICES = """
    SELECT n.id, n.request_id, n.message, n.created_at, n.read_at,
           CASE WHEN u.role = 'admin' THEN 'case'
                WHEN r.screening_id IS NOT NULL AND n.event_key = r.id || ':reviewed' THEN 'screening'
                ELSE 'home' END AS target,
           CASE WHEN u.role = 'admin' THEN c.case_id ELSE r.screening_id END AS target_id, 0 AS priority
    FROM review_notifications n
    JOIN users u ON u.id = n.recipient_id
    JOIN review_requests r ON r.id = n.request_id
    JOIN cases c ON c.id = r.case_id
    WHERE n.recipient_id = ?
"""

STAFF_NOTICES = f"""
    SELECT 'pending-alert:' || a.alert_id AS id, NULL AS request_id,
           CASE WHEN t.track='safety' THEN '有一条安全线索待核实。' ELSE '有一条筛查预警待复核。' END AS message,
           a.created_at, NULL AS read_at,
           'admin-alert' AS target, a.alert_id AS target_id,
           CASE WHEN t.track='safety' AND a.level='red' THEN 2 WHEN t.track='safety' THEN 1 ELSE 0 END AS priority
    FROM alerts a LEFT JOIN screenings s ON s.id = a.screening_id
    LEFT JOIN cases c ON c.id = (
        SELECT CASE WHEN COUNT(*) = 1 THEN MIN(id) END
        FROM cases WHERE user_id = COALESCE(s.user_id, a.user_id)
    )
    LEFT JOIN risk_review_tasks t ON t.alert_id = a.alert_id
    LEFT JOIN screenings rule_scale ON t.track='routine' AND rule_scale.id=CAST(substr(json_extract(t.evidence,'$.scale.source_id'),7) AS INTEGER)
    LEFT JOIN users assignee ON assignee.id = a.assignee_id AND assignee.role = 'admin' AND assignee.is_active = 1
    LEFT JOIN users reviewer ON reviewer.id = COALESCE(s.counselor_id,rule_scale.counselor_id) AND reviewer.role = 'admin' AND reviewer.is_active = 1
    LEFT JOIN users owner ON owner.id = c.counselor_id AND owner.role = 'admin' AND owner.is_active = 1
    WHERE a.status = 'pending' AND a.level IN ('orange', 'red')
      AND {CURRENT_EVIDENCE}
      AND COALESCE(assignee.id, reviewer.id, owner.id, ?) = ?
"""

PERSONAL_NOTICES = """
    SELECT 'resolved-alert:' || e.id AS id, NULL AS request_id,
           '工作人员已完成一条筛查预警的复核。' AS message, e.created_at, NULL AS read_at,
           'personal-alert' AS target, a.alert_id AS target_id, 0 AS priority
    FROM alerts a JOIN alert_events e ON e.alert_id = a.id
    JOIN users staff ON staff.id = e.actor_id AND staff.role = 'admin'
    LEFT JOIN screenings s ON s.id = a.screening_id
    WHERE COALESCE(s.user_id, a.user_id) = ? AND e.from_status IN ('pending','processing') AND e.to_status = 'resolved'
      AND NOT EXISTS (
          SELECT 1 FROM risk_review_tasks rt
          JOIN risk_reviews rr ON rr.user_id=rt.user_id AND rr.item_id=rt.subject AND rr.action='resolve_safety'
          WHERE rt.alert_id=a.alert_id AND rt.track='safety'
      )
    UNION ALL
    SELECT 'due-plan:' || p.id || ':' || p.due_at, NULL,
           '你设定的一项行动计划已到期。', datetime(p.due_at, '-8 hours'), NULL, 'plan', p.id, 0
    FROM action_plans p
    WHERE p.user_id = ? AND p.source = 'user' AND p.rule_key IS NULL AND p.status = 'pending'
      AND datetime(p.due_at) <= datetime('now', '+8 hours')
    UNION ALL
    SELECT n.id, NULL, '工作人员已复核一条筛查记录。', n.created_at, NULL,
           CASE WHEN s.id IS NOT NULL THEN 'screening' ELSE 'supplement' END,
           COALESCE(s.screening_id, m.id), 0
    FROM risk_review_notices n
    LEFT JOIN screenings s ON n.source_id LIKE 'scale:%'
        AND s.id = CAST(substr(n.source_id, 7) AS INTEGER) AND s.user_id = n.recipient_id
    LEFT JOIN screening_supplements m ON n.source_id LIKE 'multimodal:%'
        AND m.id = CAST(substr(n.source_id, 12) AS INTEGER) AND m.user_id = n.recipient_id
    WHERE n.recipient_id = ? AND (s.id IS NOT NULL OR m.id IS NOT NULL)
"""

TARGETS = {
    'admin-alert': ('/admin/alerts', 'alert', '查看预警详情'),
    'personal-alert': ('/personal/alerts', 'alert', '查看复核结果'),
    'screening': ('/personal/records', 'record', '查看筛查结果'),
    'supplement': ('/personal/records', 'supplement', '查看筛查结果'),
    'plan': ('/personal/dashboard', 'plan', '查看行动计划'),
    'case': ('/admin/cases', 'case', '查看相关案例'),
}


def available_notices(uid, role):
    if role == 'admin':
        return LEGACY_NOTICES + ' UNION ALL ' + STAFF_NOTICES, (uid, uid, uid)
    if role == 'user':
        return LEGACY_NOTICES + ' UNION ALL ' + PERSONAL_NOTICES, (uid, uid, uid, uid)
    return LEGACY_NOTICES, (uid,)


def public_notice(row):
    target = TARGETS.get(row['target'])
    path, label = '/personal/dashboard', '前往个人首页'
    if target:
        base, key, label = target
        path = base + '?' + urlencode({key: row['target_id']})
    return {
        'id': row['id'], 'request_id': row['request_id'], 'message': row['message'],
        'created_at': row['created_at'], 'read_at': row['read_at'], 'path': path, 'link_label': label,
    }


async def list_notices(ctx):
    uid = reviews.actor_id(ctx)
    await reviews.ensure_schema()
    sources, args = available_notices(uid, ctx.user.get('role'))
    rows = await db.query_a(f"""
        WITH available AS ({sources}),
        visible AS (
            SELECT n.*, COALESCE(r.read_at, n.read_at) AS effective_read_at
            FROM available n LEFT JOIN web_notification_reads r ON r.recipient_id = ? AND r.notice_id = n.id
        )
        SELECT id, request_id, message, datetime(created_at, '+8 hours') AS created_at,
               target, target_id, effective_read_at AS read_at,
               SUM(CASE WHEN effective_read_at IS NULL THEN 1 ELSE 0 END) OVER () AS unread
        FROM visible
        ORDER BY effective_read_at IS NOT NULL, priority DESC, visible.created_at DESC, id DESC LIMIT 100
    """, (*args, uid))
    return {'unread': rows[0]['unread'] if rows else 0, 'items': [public_notice(row) for row in rows]}


async def mark_read(ctx, notice_id):
    uid = reviews.actor_id(ctx)
    await reviews.ensure_schema()
    sources, args = available_notices(uid, ctx.user.get('role'))
    row = await db.query_one_a(f"SELECT request_id FROM ({sources}) WHERE id = ?", (*args, notice_id))
    if not row:
        raise HttpError(404, '通知不存在')
    if row['request_id'] is not None:
        await db.execute_a("UPDATE review_notifications SET read_at=COALESCE(read_at,CURRENT_TIMESTAMP) "
                           "WHERE recipient_id=? AND id=?", (uid, notice_id))
    else:
        await db.execute_a("INSERT OR IGNORE INTO web_notification_reads(recipient_id, notice_id) VALUES (?, ?)",
                           (uid, notice_id))
    return {'ok': True}

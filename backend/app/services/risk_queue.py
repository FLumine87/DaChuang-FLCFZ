"""Materialize review tasks in the existing alerts queue. Summary reads stay read-only."""
from datetime import datetime, timezone
import json
import uuid

from app.config import settings
from app.db import database as db
from app.services import risk_summary


SYNC_OWNER = 'EXISTS (SELECT 1 FROM risk_task_sync WHERE user_id=? AND revision=?)'
OPEN_TASK = "a.status IN ('pending','processing')"
# Read paths use Beijing dates even if the API runs on a machine outside China.
CURRENT_EVIDENCE = "(t.track IS NULL OR t.track='safety' OR (t.current=1 AND t.valid_until>date('now','+8 hours')))"
STALE_EVIDENCE = f"(t.track='routine' AND {OPEN_TASK} AND NOT {CURRENT_EVIDENCE})"
CURRENT_LEVEL = (f"CASE WHEN t.track='routine' AND {OPEN_TASK} AND {CURRENT_EVIDENCE} THEN "
                 "CASE WHEN json_extract(t.evidence,'$.priority_until')>date('now','+8 hours') "
                 "THEN 'red' ELSE 'orange' END ELSE a.level END")


def _task_statements(uid, revision, track, subject, level, title, description, evidence, latest_day, valid_until):
    # A new routine episode requires a later qualifying observation than the one already handled.
    alert_id = 'ALT-RISK-' + risk_summary.digest([uid, track, subject, latest_day])[:20].upper()
    in_scope = ('SELECT 1 FROM risk_review_tasks t JOIN alerts a ON a.alert_id=t.alert_id '
                f'WHERE t.user_id=? AND t.track=? AND t.subject=? AND ({OPEN_TASK} OR t.latest_day>=?)')
    active_scope = ('SELECT t.alert_id FROM risk_review_tasks t JOIN alerts a ON a.alert_id=t.alert_id '
                    f'WHERE t.user_id=? AND t.track=? AND t.subject=? AND {OPEN_TASK}')
    packed = json.dumps(evidence, ensure_ascii=False, separators=(',', ':'))
    return [
        (f"INSERT OR IGNORE INTO alerts(alert_id,user_id,name,level,trigger,description,status) "
         f"SELECT ?,u.id,u.name,?,?,?,'pending' FROM users u WHERE u.id=? AND u.role='user' AND u.is_active=1 "
         f"AND {SYNC_OWNER} AND NOT EXISTS ({in_scope})",
         (alert_id, level, title, description, uid, uid, revision, uid, track, subject, latest_day)),
        (f'INSERT OR IGNORE INTO risk_review_tasks(alert_id,user_id,track,subject,latest_day,valid_until,evidence) '
         f'SELECT ?,?,?,?,?,?,? WHERE EXISTS (SELECT 1 FROM alerts WHERE alert_id=?) AND {SYNC_OWNER}',
         (alert_id, uid, track, subject, latest_day, valid_until, packed, alert_id, uid, revision)),
        (f"UPDATE alerts SET level=?,description=?,updated_at=CURRENT_TIMESTAMP "
         f"WHERE alert_id IN ({active_scope}) AND level='orange' AND ?='red' AND {SYNC_OWNER}",
         (level, description, uid, track, subject, level, uid, revision)),
        (f'UPDATE risk_review_tasks SET latest_day=MAX(latest_day,?),valid_until=?,current=1,evidence=? '
         f'WHERE alert_id IN ({active_scope}) AND {SYNC_OWNER}',
         (latest_day, valid_until, packed, uid, track, subject, uid, revision)),
    ]


async def refresh(user_id, *, source_id=None, now=None):
    """Reconcile after a saved record changes. A later request supersedes an earlier calculation."""
    if user_id is None:
        return None
    uid = int(user_id)
    # 实际风险预警走这里物化；即使尚无已完成量表，也要留下可跟进的案例。
    from app.services import case_service
    await case_service.ensure_personal_case(uid)
    revision = datetime.now(timezone.utc).isoformat(timespec='microseconds') + ':' + uuid.uuid4().hex
    summary = await risk_summary.summary(uid, now=now)
    statements = [
        ('INSERT INTO risk_task_sync(user_id,revision) VALUES (?,?) '
         'ON CONFLICT(user_id) DO UPDATE SET revision=excluded.revision WHERE excluded.revision>risk_task_sync.revision',
         (uid, revision)),
        (f"UPDATE risk_review_tasks SET current=0 WHERE user_id=? AND track='routine' AND {SYNC_OWNER}",
         (uid, uid, revision)),
    ]
    matching = []
    for flag in summary['safety']['flags']:
        if flag['status'] != 'needs_review' or not flag['recent']:
            continue
        urgent = flag['urgent']
        title = '安全线索 · 立即核实' if urgent else '安全线索 · 人工核实'
        description = '本人明确表达当下的安全线索，请优先安排专业核实。' if urgent else '有安全相关表达或量表条目需要人工澄清。'
        statements.extend(_task_statements(uid, revision, 'safety', flag['id'], 'red' if urgent else 'orange',
                                           title, description, flag, flag['at'][:10], None))
        if flag['source_id'] == source_id:
            matching.append(('safety', flag['id']))
    for decision in summary['decisions']:
        if decision['level'] not in ('orange', 'red'):
            continue
        code = decision['code']
        qualifying = [item for item in decision['record_days'] if item['weight'] >= 2]
        if settings.RISK_ROUTINE_ALERTS_ENABLED:
            statements.extend(_task_statements(uid, revision, 'routine', code, decision['level'],
                                               '综合筛查复核 · ' + decision['label'], '，'.join(decision['reasons']) + '。',
                                               {'rule_version': summary['rule_version'], **decision}, qualifying[0]['date'],
                                               decision['valid_until']))
        else:
            # Trial mode still updates the current evidence of open tasks created earlier.
            evidence = json.dumps({'rule_version': summary['rule_version'], **decision}, ensure_ascii=False)
            statements.append((f"UPDATE risk_review_tasks SET current=1,valid_until=?,evidence=? "
                               f"WHERE user_id=? AND track='routine' AND subject=? AND {SYNC_OWNER} "
                               "AND alert_id IN (SELECT alert_id FROM alerts WHERE status IN ('pending','processing'))",
                               (decision['valid_until'], evidence, uid, code, uid, revision)))
        if source_id == decision['scale']['source_id'] or any(row['source_id'] == source_id for row in qualifying):
            matching.append(('routine', code))
    await db.batch_a(statements)
    if not matching:
        return None
    rows = await db.query_a("SELECT t.track,t.subject,t.alert_id FROM risk_review_tasks t JOIN alerts a ON a.alert_id=t.alert_id "
                            "WHERE t.user_id=? AND t.current=1 AND a.status IN ('pending','processing') "
                            "ORDER BY (t.track='safety') DESC,(a.level='red') DESC,t.alert_id", (uid,))
    return next((row['alert_id'] for row in rows if (row['track'], row['subject']) in matching), None)

"""One user-level screening summary. Never average unlike scales or predict suicide.

Source records remain immutable. Reads recompute from the complete ledger so that
deletions, edits and Shanghai day boundaries cannot leave stale current levels.
"""
import hashlib
import json
import time
from datetime import datetime, timedelta, timezone

from app.core.exceptions import HttpError
from app.db import database as db
from app.services import risk_policy
from app.services import screening_assessment as rules

VERSION = 'recent-screening-v3'
CHINA = timezone(timedelta(hours=8))
LABELS = {'unknown':'待评估', 'green':'正常', 'yellow':'需要关注',
          'orange':'建议人工复核', 'red':'优先人工复核'}
ORDER = {'unknown':-1,'green':0,'yellow':1,'orange':2,'red':3}
DOMAINS = {'PHQ-9':'抑郁相关症状','GAD-7':'焦虑相关症状','ISI':'睡眠','PSQI':'睡眠质量',
           'PSS-10':'压力','UCLA-3':'孤独感','SAS':'焦虑自评'}
FEATURES = {'symptom','duration','frequency','functional_impact','safety'}
CONSENT_TTL = 300  # A stopped/offline personal service cannot leave AI consent live forever.
SCHEMA = [
    """CREATE TABLE IF NOT EXISTS risk_ai_consent (
      user_id INTEGER PRIMARY KEY,enabled INTEGER NOT NULL,history INTEGER NOT NULL,
      since_at TEXT NOT NULL,revision TEXT NOT NULL,sequence INTEGER NOT NULL,
      extractor_version TEXT NOT NULL,updated_at REAL NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS risk_extractions (
      user_id INTEGER NOT NULL,source_id TEXT NOT NULL,source_hash TEXT NOT NULL,
      extractor_version TEXT NOT NULL,status TEXT NOT NULL,findings TEXT NOT NULL DEFAULT '[]',
      error TEXT NOT NULL DEFAULT '',retry_at REAL NOT NULL DEFAULT 0,updated_at REAL NOT NULL,
      PRIMARY KEY(user_id,source_id,source_hash,extractor_version))""",
    """CREATE TABLE IF NOT EXISTS risk_reviews (
      id INTEGER PRIMARY KEY AUTOINCREMENT,user_id INTEGER NOT NULL,item_id TEXT NOT NULL,
      source_hash TEXT NOT NULL,action TEXT NOT NULL,note TEXT NOT NULL,
      actor_id INTEGER NOT NULL,created_at TEXT NOT NULL)""",
    'CREATE INDEX IF NOT EXISTS ix_risk_reviews_user ON risk_reviews(user_id,id)',
]


def dump(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'))


def digest(value):
    return hashlib.sha256(dump(value).encode()).hexdigest()


def stamp(value, *, utc=False):
    try:
        parsed=datetime.fromisoformat(str(value).replace('Z','+00:00'))
        return (parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc if utc else CHINA)).astimezone(CHINA)
    except (ValueError,TypeError):
        return None


async def ensure_schema():
    for sql in SCHEMA:
        await db.execute_a(sql)


BATCH_SIZE = 80


async def _by_owner(sql, uids):
    marks = ",".join("?" for _ in uids)
    grouped = {uid: [] for uid in uids}
    for row in await db.query_a(sql.format(ids=marks), uids):
        grouped[row["user_id"]].append(row)
    return grouped


async def _source_rows(uids):
    scales = await _by_owner(
        "SELECT s.*, q.code AS questionnaire_code, q.name AS questionnaire_name FROM screenings s "
        "LEFT JOIN questionnaires q ON s.questionnaire_id=q.id "
        "WHERE s.user_id IN ({ids}) AND s.status='completed'", uids)
    media = await _by_owner(
        "SELECT s.*, f.digest AS media_digest FROM screening_supplements s "
        "LEFT JOIN risk_media_fingerprints f ON f.user_id=s.user_id AND f.file_path=s.url "
        "WHERE s.user_id IN ({ids})", uids)
    return scales, media


async def sources(uid):
    uid = int(uid)
    scales, media = await _source_rows([uid])
    return _ledger(scales[uid], media[uid])


def _ledger(scales, media):
    result=[]
    for kind,rows in (('scale',scales),('multimodal',media)):
        for row in rows:
            # Business screening dates are local; supplements use SQLite UTC timestamps.
            at=stamp(row.get('screening_date') or row.get('created_at'),utc=kind=='multimodal')
            analysis=rules._json(row.get('analysis')) if kind=='multimodal' else {}
            assessment=analysis.get('assessment') or {}
            text=str(row.get('text') or '') if kind=='multimodal' else ''
            # Description/RAG/reference features are not a transcript of the user.
            if not text and row.get('kind')=='audio' and isinstance(analysis.get('transcript'),str):
                text=analysis['transcript']
            source={'id':f'{kind}:{row["id"]}','kind':row.get('kind') or 'scale',
                    'at':at.isoformat() if at else '', 'text':text,
                    'scale':rules._scale_result(row) if kind=='scale' else None,
                    'code':row.get('questionnaire_code'), 'assessment':assessment,
                    'reference':row.get('screening_id') or f'采集 #{row["id"]}',
                    'scale_version':rules._json(rules._json(row.get('answers')).get('_meta')).get('questionnaireVersion'),
                    'filename':str(row.get('filename') or '')}
            hashed = {**{k:v for k,v in source.items() if k!='filename'},
                      'raw_answers': row.get('answers'), 'raw_score': row.get('score')}
            source['hash'] = digest(hashed)
            if source['code'] == 'PHQ-9':
                values, metadata = rules._scale_answers(row)
                item9 = values.get('9')
                if (type(item9) is int and 1 <= item9 <= 3 and
                    metadata.get('questionnaireVersion') in (None, rules.QUESTIONNAIRE_VERSION) and
                    metadata.get('answerEncoding') in (None, 'option-index')):
                    source['safety_item'] = item9
                    if source['scale']:
                        old_scale = {**source['scale'], 'level': 'orange', 'requiresHumanReview': True}
                        source['legacy_safety_hash'] = digest({**hashed, 'scale': old_scale})
            saved_answers = assessment.get('followupAnswers') or {}
            if not isinstance(saved_answers, dict):
                saved_answers = {}
            statement = str(row.get('text') or '') if row.get('kind') == 'text' else ''
            if row.get('kind') == 'audio':
                statement = str(saved_answers.get('confirmedTranscript') or '')
            source.update(text=statement, followups=saved_answers, media_identity=row.get('media_digest') or row.get('url') or '')
            result.append(source)
    return sorted(result, key=lambda s: (s['at'], int(s['id'].split(':')[-1])), reverse=True)


def chunks(source):
    text=source['text']
    return [{'id':source['id']+f':part:{i}','source_id':source['id'],'source_hash':source['hash'],
             'at':source['at'],'text':text[start:start+4000]}
            for i,start in enumerate(range(0,len(text),3800))]


def in_window(source, today, days=risk_policy.WINDOW_DAYS):
    date=stamp(source['at'])
    return bool(date and today-timedelta(days=days-1)<=date.date()<=today)


def personal_material(ledger, today):
    """Join matching statements and media before assigning each original a reporting date."""
    aliases, rows = {}, []

    def root(key):
        while key in aliases:
            parent = aliases[key]
            if parent in aliases:
                aliases[key] = aliases[parent]
            key = parent
        return key

    for source in reversed(ledger):
        day = source['at'][:10]
        if source['kind'] == 'scale' or not day or day > today.isoformat():
            continue
        answers = source['followups']
        attachment = '。'.join(str(answers.get(field) or '') for field in ('sleepPattern', 'interestChange'))
        text = source['text']
        content = risk_policy.normalize_statement(text or attachment)
        key = ('text', content) if content else ('record', source['id'])
        if source['media_identity']:
            left, right = root(key), root(('media', source['media_identity']))
            if left != right:
                aliases[left] = right
        rows.append((source, '。'.join((text, attachment)), key))

    first_date = {}
    for source, text, key in rows:
        identity, day = root(key), source['at'][:10]
        if first_date.setdefault(identity, day) == day and in_window(source, today):
            yield source, text, identity


def active_consent(value):
    value=dict(value or {})
    if value.get('updated_at',0)<time.time()-CONSENT_TTL:value['enabled']=0
    return value


def allowed(source,consent):
    at=stamp(source['at']);since=stamp(consent.get('since_at'))
    return bool(consent.get('enabled') and (consent.get('history') or (at and since and at>=since)))


def validate_findings(raw,unit):
    if not isinstance(raw,list):raise HttpError(400,'线索格式无效')
    cleaned=[]
    for item in raw:
        if not isinstance(item,dict):continue
        quote=item.get('quote');feature=item.get('feature');certainty=item.get('certainty')
        if (feature not in FEATURES or certainty not in ('explicit','uncertain') or
            item.get('subject')!='self' or not isinstance(quote,str) or not quote.strip() or
            len(quote)>800 or quote not in unit['text']):continue
        # The model may suggest a feature, never a grade or a probability.
        value={'feature':feature,'quote':quote,'certainty':certainty,'subject':'self'}
        value['id']='ai:'+digest([unit['id'],unit['source_hash'],value])[:24]
        cleaned.append(value)
    return cleaned


async def extraction_context(uid,extractor_version):
    await ensure_schema()
    consent=active_consent(await db.query_one_a('SELECT * FROM risk_ai_consent WHERE user_id=?',(uid,)))
    if not consent or not consent['enabled'] or consent['extractor_version']!=extractor_version:
        return {'revision':'','units':[],'pending':0}
    today=datetime.now(CHINA).date()
    saved=await db.query_a('SELECT * FROM risk_extractions WHERE user_id=? AND extractor_version=?',(uid,extractor_version))
    cache={(r['source_id'],r['source_hash']):r for r in saved}
    pending=[]
    for source in await sources(uid):
        if not in_window(source,today) or not allowed(source,consent):continue
        for unit in chunks(source):
            old=cache.get((unit['id'],unit['source_hash']))
            if not old or (old['status']!='done' and old['retry_at']<=time.time()):pending.append(unit)
    return {'revision':consent['revision'],'units':pending[:4],'pending':len(pending)}


async def save_extraction(uid,data):
    await ensure_schema()
    consent=active_consent(await db.query_one_a('SELECT * FROM risk_ai_consent WHERE user_id=?',(uid,)))
    if not consent or not consent['enabled'] or consent['revision']!=data.get('revision') or consent['extractor_version']!=data.get('extractor_version'):
        raise HttpError(409,'授权或提取版本已变化，未采用旧任务')
    today=datetime.now(CHINA).date()
    source=next((s for s in await sources(uid) if s['id']==data.get('source_id')),None)
    if not source or not allowed(source,consent) or not in_window(source,today) or source['hash']!=data.get('source_hash'):
        raise HttpError(409,'来源已变更或失效，未采用旧任务')
    unit=next((u for u in chunks(source) if u['id']==data.get('id')),None)
    if not unit:raise HttpError(400,'来源分段不存在')
    failed=data.get('status')=='failed'
    findings=[] if failed else validate_findings(data.get('findings'),unit)
    await db.execute_a("INSERT INTO risk_extractions(user_id,source_id,source_hash,extractor_version,status,findings,error,retry_at,updated_at) SELECT ?,?,?,?,?,?,?,?,? WHERE EXISTS (SELECT 1 FROM risk_ai_consent WHERE user_id=? AND enabled=1 AND revision=?) ON CONFLICT(user_id,source_id,source_hash,extractor_version) DO UPDATE SET status=excluded.status,findings=excluded.findings,error=excluded.error,retry_at=excluded.retry_at,updated_at=excluded.updated_at",
                       (uid,unit['id'],source['hash'],consent['extractor_version'],'failed' if failed else 'done',dump(findings),'AI线索提取暂未完成，稍后自动重试' if failed else '',time.time()+300 if failed else 0,time.time(),uid,consent['revision']))
    return {'saved':True}


async def set_consent(uid,data):
    await ensure_schema()
    if not await db.query_one_a("SELECT 1 FROM users WHERE id=? AND role='user'",(uid,)):
        raise HttpError(404,'个人账号不存在')
    sequence=int(data.get('sequence',-1))
    await db.execute_a('INSERT INTO risk_ai_consent VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET enabled=excluded.enabled,history=excluded.history,since_at=excluded.since_at,revision=excluded.revision,sequence=excluded.sequence,extractor_version=excluded.extractor_version,updated_at=excluded.updated_at WHERE excluded.sequence>=risk_ai_consent.sequence',
                       (uid,int(bool(data.get('enabled'))),int(bool(data.get('history'))),str(data.get('since_at') or ''),str(data.get('revision') or ''),sequence,str(data.get('extractor_version') or ''),time.time()))
    current=await db.query_one_a('SELECT * FROM risk_ai_consent WHERE user_id=?',(uid,))
    if current and not current['enabled']:
        await db.execute_a('DELETE FROM risk_extractions WHERE user_id=?',(uid,))
    return {'saved':True}


async def summaries(user_ids, *, now=None, unique_cases=False):
    """Stream (owner, summary) with the same full ledger and rules as a single read."""
    uids = list(dict.fromkeys(int(uid) for uid in user_ids if uid is not None))
    if not uids:
        return
    await ensure_schema()
    for start in range(0, len(uids), BATCH_SIZE):
        batch = uids[start:start+BATCH_SIZE]
        if unique_cases:
            # Count across all cases, including those outside the current page or filter.
            marks = ",".join("?" for _ in batch)
            rows = await db.query_a(
                f"SELECT user_id FROM cases WHERE user_id IN ({marks}) GROUP BY user_id HAVING COUNT(*)=1",
                batch)
            unique = {r["user_id"] for r in rows}
            batch = [uid for uid in batch if uid in unique]
            if not batch:
                continue
        scales, media = await _source_rows(batch)
        reviews = await _by_owner("SELECT * FROM risk_reviews WHERE user_id IN ({ids}) ORDER BY id", batch)
        # SQLite may otherwise scan all open alerts for each batch. Probe a
        # unique alert ID only after selecting safety tasks for these owners.
        queued = await _by_owner(
            "SELECT t.user_id, t.evidence FROM risk_review_tasks t CROSS JOIN alerts a "
            "WHERE t.user_id IN ({ids}) AND t.track='safety' AND a.alert_id=t.alert_id "
            "AND a.status IN ('pending','processing')", batch)
        consent_rows = await db.query_a(
            "SELECT * FROM risk_ai_consent WHERE user_id IN (" + ",".join("?" for _ in batch) + ")", batch)
        consents = {r["user_id"]: r for r in consent_rows}
        active = [uid for uid in batch if active_consent(consents.get(uid)).get("enabled")]
        extractions = await _by_owner(
            "SELECT e.* FROM risk_extractions e JOIN risk_ai_consent c "
            "ON c.user_id=e.user_id AND c.extractor_version=e.extractor_version "
            "WHERE c.enabled=1 AND e.user_id IN ({ids})", active) if active else {}
        for uid in batch:
            ledger = _ledger(scales[uid], media[uid])
            consent = active_consent(consents.get(uid))
            cache = [r for r in extractions.get(uid, ()) if r["extractor_version"] == consent.get("extractor_version")] \
                if consent.get("enabled") else []
            yield uid, _summarize(ledger, reviews[uid], queued[uid], consent, cache, now)


async def summary(uid, *, now=None):
    async for _, result in summaries([uid], now=now):
        return result


def _summarize(ledger, reviews, queued, consent, cache, now):
    now = (now or datetime.now(CHINA)).astimezone(CHINA)
    today = now.date()
    recent = [s for s in ledger if in_window(s, today)]
    review_map = {r["item_id"]: r for r in reviews}
    cache={(r['source_id'],r['source_hash']):r for r in cache}
    reasons, flags, findings, dimensions = [], [], [], []
    scales, records, media_sources = {}, {}, set()
    eligible = done = failed = 0

    def add_flag(source, kind, urgent=False):
        # Use evidence content for safety acknowledgement. Re-rendering a report does not reopen a flag.
        if kind == 'scale':
            source_hash = digest([source['id'], source['safety_item']])
        elif kind == 'saved':
            source_hash = digest([source['id'], 'saved-safety'])
        else:
            source_hash = digest([source['id'], safety_text(source)])
        item_id = 'safety:' + digest([source['id'], source_hash, kind])[:24]
        old_hash = source.get('legacy_safety_hash', source['hash'])
        old_kind = 'current' if kind == 'unclear' else kind
        legacy_id = 'safety:' + digest([source['id'], old_hash, old_kind])[:24]
        review = review_map.get(item_id) or review_map.get(legacy_id)
        resolved = bool(review and review['source_hash'] in (source_hash, old_hash)
                        and review['action'] == 'resolve_safety')
        flags.append({
            'id': item_id, 'source_id': source['id'], 'source_hash': source_hash, 'at': source['at'],
            'kind': kind, 'recent': in_window(source, today), 'urgent': urgent and in_window(source, today),
            'status': 'resolved' if resolved else 'needs_review',
            'label': {'current': '本人明确表达当前安全线索', 'historical': '既往安全相关线索',
                      'scale': '量表安全相关条目', 'saved': '已保存的待核实安全提示',
                      'unclear': '安全相关表达需要澄清'}[kind],
        })

    def safety_text(source):
        followups = source['followups']
        return '。'.join((source['text'], *(str(followups.get(field) or '') for field in ('sleepPattern', 'interestChange'))))

    for source in ledger:
        text = safety_text(source)
        safety_kind = risk_policy.safety_observation(text)
        if source.get('safety_item'):
            add_flag(source, 'scale')
        if safety_kind:
            add_flag(source, safety_kind, urgent=safety_kind == 'current')
        elif source['assessment'].get('safetyStatus') == 'needs_review':
            linked = source['assessment'].get('screeningId')
            inherited = linked and any(s['kind'] == 'scale' and str(s['reference']) == str(linked) and s.get('safety_item')
                                       for s in ledger)
            if not inherited:
                add_flag(source, 'saved')

    for code, title in DOMAINS.items():
        comparable = [s for s in recent if s['code'] == code and s['scale']]
        if not comparable:
            dimensions.append({'code': code, 'label': title, 'level': 'unknown', 'severity': '资料不足',
                               'count': 0, 'trend': None, 'weight': None})
            continue
        latest = comparable[0]
        value = latest['scale']
        weight = risk_policy.scale_weight(code, value['score'])
        old = next((s for s in ledger if s['code'] == code and s['scale'] and s['scale']['version'] == value['version']
                    and s['at'][:10] < latest['at'][:10]), None)
        delta = value['score'] - old['scale']['score'] if old else None
        details = {'score': value['score'], 'max_score': value['maxScore'], 'severity': value['symptomSeverity'],
                   'at': latest['at'], 'source_id': latest['id'], 'version': value['version']}
        dimensions.append({'code': code, 'label': title, **details,
                           'level': ('yellow' if weight else 'green') if code in risk_policy.CORE else 'unknown',
                           'weight': weight, 'count': len(comparable),
                           'trend': {'delta': delta, 'label': '分数上升' if delta > 0 else '分数下降' if delta < 0 else '分数持平',
                                     'previous_at': old['at']} if old else None})
        if code in risk_policy.CORE:
            scales[code] = details

    for source, text, identity in personal_material(ledger, today):
        media_sources.add(identity)
        observations, _ = risk_policy.personal_observations(text, source['followups'])
        for code, (weight, duration) in observations.items():
            records.setdefault(code, []).append({'identity': identity, 'at': source['at'], 'date': source['at'][:10],
                'source_id': source['id'], 'weight': weight, 'duration_days': duration})

    for source in recent:
        if not allowed(source, consent):
            continue
        for unit in chunks(source):
            eligible += 1
            cached = cache.get((unit['id'], source['hash']))
            if not cached:
                continue
            if cached['status'] != 'done':
                failed += 1
                continue
            done += 1
            for finding in json.loads(cached['findings']):
                if finding['quote'] not in unit['text']:
                    continue
                review = review_map.get(finding['id'])
                status = review['action'] if review and review['source_hash'] == source['hash'] else 'pending'
                if status != 'dismiss_finding':
                    findings.append({**finding, 'source_id': source['id'], 'source_hash': source['hash'],
                                     'at': source['at'], 'status': status})

    current_ids = {flag['id'] for flag in flags}
    for row in queued:
        flag = json.loads(row['evidence'])
        if flag['id'] not in current_ids:
            flags.append({**flag, 'recent': in_window(flag, today), 'urgent': flag['urgent'] and in_window(flag, today)})
    active_flags = [flag for flag in flags if flag['status'] != 'resolved']
    recent_safety = [flag for flag in active_flags if flag['recent']]
    level, decisions = risk_policy.evaluate(scales, records, has_scale=any(s['scale'] for s in recent),
        multimodal_count=len(media_sources), has_safety=bool(recent_safety))
    for decision in decisions:
        if decision['level'] == 'unknown':
            continue
        ids = [row['source_id'] for row in decision['record_days']]
        if decision['scale']:
            ids.insert(0, decision['scale']['source_id'])
        reasons.append({'text': '，'.join(decision['reasons']) + '。', 'source_ids': ids, 'level': decision['level']})
    if records.get('other'):
        reasons.append({'text': '本人报告其他近期困扰，可按需补充情况。', 'level': 'yellow',
                        'source_ids': [row['source_id'] for row in records['other']]})
    if level == 'yellow' and recent_safety:
        reasons.append({'text': '近期有安全线索待人工核实。', 'level': 'yellow',
                        'source_ids': list(dict.fromkeys(flag['source_id'] for flag in recent_safety))})
    reasons.sort(key=lambda row: ORDER[row['level']], reverse=True)
    incomplete = sum(s['kind'] == 'scale' and not s['scale'] for s in recent)
    consent_version={k:consent.get(k) for k in ('enabled','history','since_at','revision','extractor_version')}
    version=digest([VERSION,today.isoformat(),[(s['id'],s['hash'],s['media_identity']) for s in ledger],reviews,
                    sorted(flags,key=lambda flag:flag['id']),
                    sorted(cache.values(),key=lambda r:r['source_id']),consent_version])[:24]
    ai_status='paused' if not consent.get('enabled') else 'not_needed' if not eligible else 'ready' if done==eligible else 'failed' if failed else 'pending'
    return {'level':level,'label':LABELS[level],'rule_version':VERSION,'data_version':version,
            'window_start':(today-timedelta(days=risk_policy.WINDOW_DAYS - 1)).isoformat(),'window_end':today.isoformat(),
            'window_days':risk_policy.WINDOW_DAYS,'decisions':decisions,
            'computed_at':now.isoformat(),'dimensions':dimensions,'reasons':reasons,
            'safety':{'status':'needs_review' if active_flags else 'not_identified',
                      'urgent':any(flag['urgent'] for flag in active_flags),'flags':flags},
            'coverage':{'records':len(recent),'scales':sum(s['kind']=='scale' for s in recent),
                        'multimodal':sum(s['kind']!='scale' for s in recent),'incompatible':incomplete,
                        'independent_multimodal':len(media_sources),
                        'dimension_count':sum(d['count']>0 for d in dimensions)},
            'ai':{'status':ai_status,'units':eligible,'completed':done,'failed':failed,'findings':findings},
            'evidence':[{'id':s['id'],'at':s['at'],'kind':s['kind'],'reference':s['reference']} for s in recent],
            'notice':'综合等级用于安排人工复核。量表分段依据各量表研究，联合门槛为待验证的项目试行规则。'}


async def case_user(case_id):
    # Case routes use the public code; numeric id is accepted only by the legacy route.
    case=await db.query_one_a('SELECT * FROM cases WHERE case_id=?',(case_id,))
    if not case:raise HttpError(404,'案例不存在')
    uid=case.get('user_id')
    count=await db.query_one_a('SELECT COUNT(*) AS n FROM cases WHERE user_id=?',(uid,)) if uid is not None else None
    if uid is None or count['n']!=1:raise HttpError(409,'缺少唯一账号关联，不能合并他人或不明确归属的筛查记录')
    return uid


async def review(uid,data,actor):
    note=str(data.get('note') or '').strip()
    action=data.get('action');item_id=str(data.get('item_id') or '')
    if not note or len(note)>2000 or action not in ('resolve_safety','followup_safety','confirm_finding','dismiss_finding'):
        raise HttpError(400,'请选择复核操作并填写复核依据（最多2000字）')
    current=await summary(uid)
    items=current['safety']['flags'] if action.endswith('_safety') else current['ai']['findings']
    item=next((x for x in items if x['id']==item_id and x['source_hash']==data.get('source_hash')),None)
    if not item:raise HttpError(409,'依据已变化或不属于该用户，请刷新后复核')
    statements = [
        ('INSERT INTO risk_reviews(user_id,item_id,source_hash,action,note,actor_id,created_at) VALUES (?,?,?,?,?,?,?)',
         (uid, item_id, item['source_hash'], action, note, actor, datetime.now(CHINA).isoformat())),
    ]
    linked = None
    if action == 'resolve_safety':
        linked = await db.query_one_a("SELECT a.id FROM alerts a JOIN risk_review_tasks t ON t.alert_id=a.alert_id "
                                      "WHERE t.track='safety' AND t.user_id=? AND t.subject=? "
                                      "AND a.status IN ('pending','processing')", (uid, item_id))
        if linked:
            statements.extend([
                ("INSERT INTO alert_events(alert_id,actor_id,from_status,to_status,note) "
                 "SELECT id,?,status,'resolved',? FROM alerts WHERE id=? AND status IN ('pending','processing')",
                 (actor, note, linked['id'])),
                ("UPDATE alerts SET status='resolved',resolved_at=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP "
                 "WHERE id=? AND status IN ('pending','processing')", (linked['id'],)),
            ])
    if action != 'followup_safety':
        notice_id = 'risk-review:' + digest([uid, item_id, item['source_hash'], action])
        statements.append(('INSERT OR IGNORE INTO risk_review_notices(id,recipient_id,source_id) VALUES (?,?,?)',
                           (notice_id, uid, item['source_id'])))
    await db.batch_a(statements)
    from app.services.risk_queue import refresh
    await refresh(uid)
    return await summary(uid)


async def population():
    users=await db.query_a("SELECT DISTINCT u.id FROM users u JOIN (SELECT user_id FROM screenings WHERE status='completed' UNION SELECT user_id FROM screening_supplements) r ON r.user_id=u.id WHERE u.role='user'")
    counts={level:0 for level in LABELS};safety=0
    async for _, value in summaries(user['id'] for user in users):
        counts[value['level']]+=1
        safety+=value['safety']['status']=='needs_review'
    return {'people':len(users),'distribution':counts,'safety_pending_people':safety,'window_days':risk_policy.WINDOW_DAYS,
            'rule_version':VERSION,'computed_at':datetime.now(CHINA).isoformat(),
            'notice':'按稳定账号去重的当前状态；历史预警事件数量另行统计，不将未关联记录拼接到个人。'}

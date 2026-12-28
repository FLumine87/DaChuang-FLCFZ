import hashlib
import hmac
import os
import json
import re
import time
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import inspect

from ...core.auth import require_user
from ...services import care, steward as service, steward_store as db

router = APIRouter(prefix='/steward', tags=['personal-steward'])


@router.get('/internal/context')
def internal_context(request: Request, user_id: str):
    secret=os.environ.get('STEWARD_SYNC_SECRET','')
    stamp=request.headers.get('x-steward-time','')
    try:
        fresh=abs(time.time()-int(stamp))<60
    except ValueError:
        fresh=False
    params={'user_id':user_id}
    message=f"{stamp}\nGET\n{request.url.path}\n{json.dumps(params,sort_keys=True,separators=(',',':'))}\n".encode()
    expected=hmac.new(secret.encode(),message,hashlib.sha256).hexdigest()
    if not secret or not fresh or not hmac.compare_digest(expected,request.headers.get('x-steward-signature','')):
        raise HTTPException(403,'内部服务身份校验失败')
    return {'context':service.context(user_id)}


def current(user=Depends(require_user)):
    return db.account(user)


def get_account(c, uid):
    return db.one(c, 'SELECT * FROM steward_accounts WHERE user_id=:u', {'u':uid})


def invalidate(c, uid):
    db.execute(c, "UPDATE steward_accounts SET snapshot='{}',fingerprint='',sync_version=-1 WHERE user_id=:u", {'u':uid})
    db.execute(c, "DELETE FROM steward_suggestions WHERE user_id=:u AND state='suggested'", {'u':uid})
    db.dirty(uid, c)


def expire_prompts(c,uid):
    if inspect(c).has_table('daily_checkins'):
        a=get_account(c,uid)
        db.execute(c,"UPDATE daily_checkins SET status='expired' WHERE status='pending' AND user_id IN (:u,:n)",{'u':uid,'n':a['username']})


@router.get('')
def state(a=Depends(current)):
    uid = a['user_id']
    risk=service.current_risk(uid)
    with db.transaction() as c:
        ev = db.rows(c, 'SELECT * FROM steward_evidence WHERE user_id=:u ORDER BY occurred_at DESC', {'u':uid})
        ids = {e['id'] for e in ev}
        memories = db.rows(c, "SELECT * FROM steward_memories WHERE user_id=:u AND status IN ('pending','confirmed') ORDER BY created_at DESC", {'u':uid})
        suggestions = db.rows(c, 'SELECT * FROM steward_suggestions WHERE user_id=:u ORDER BY created_at DESC', {'u':uid})
        for group in (memories, suggestions):
            group[:] = [x for x in group if set(db.load(x['evidence_ids'], [])) <= ids]
            for x in group:
                x['evidence_ids'] = db.load(x['evidence_ids'], [])
        # Same-scale series retain individual dates, rather than averaging unlike instruments.
        series = {}
        multimodal_history=[]
        for e in ev:
            p = db.load(e['payload'])
            if e['source']=='screening' and p.get('kind') in ('text','audio','image'):
                assessment=p.get('assessment') or {}
                multimodal_history.append({'id':e['id'],'at':e['occurred_at'],'kind':p['kind'],'summary':e['body'][:180],'filename':p.get('filename',''),'conclusion':assessment.get('conclusion') or '', 'level':assessment.get('level'),'analysis_mode':assessment.get('analysisMode'),'metadata_only':bool(p.get('metadata_only'))})
            if p.get('scale'):
                series.setdefault(p['scale'], []).append({'at':e['occurred_at'], 'score':p.get('score'), 'max':p.get('max_score'), 'id':e['id'], 'version':db.load(p.get('answers')).get('_meta', {}).get('questionnaireVersion')})
        return {'settings': db.load(a['settings']), 'version':a['version'], 'updated_at':a['updated_at'],
                'indicators':{**(service.profile_indicators(ev) if db.enabled(a) else {'mbti':None}),'risk':risk},
                'snapshot': service.valid_snapshot(a,c), 'status':'paused' if not db.enabled(a) else 'failed' if a['sync_error'] else 'updating' if a['dirty'] or a['lease'] > time.time() else 'ready',
                'error':a['sync_error'], 'evidence_count':len(ev), 'memories':memories if db.enabled(a) else [], 'suggestions':suggestions if db.enabled(a) else [], 'series':series if db.enabled(a) else {},'multimodal_history':multimodal_history if db.enabled(a) else []}


class SettingsInput(BaseModel):
    enabled: bool
    screening: bool = True
    chat: bool = False
    checkin: bool = False
    feedback: bool = False
    history: bool = True
    risk_ai: bool = False


@router.put('/settings')
def settings(body: SettingsInput, a=Depends(current)):
    uid, updated = a['user_id'], body.model_dump()
    with db.transaction() as c:
        db.lock_account(c, uid)
        old = {**db.DEFAULTS, **db.load(get_account(c,uid)['settings'])}
        updated = {**old, **body.model_dump(exclude_unset=True)}
        if not updated['enabled']:
            care.remove_private(c,uid)
        if not updated['feedback']:
            db.execute(c,"DELETE FROM care_tasks WHERE plan_id IS NOT NULL AND user_id=:u",dict(u=uid))
        if not updated['chat']:
            db.execute(c,"DELETE FROM care_tasks WHERE thread_id IS NOT NULL AND user_id=:u",dict(u=uid))
        if old['enabled'] and (not updated['enabled'] or any(old[k] and not updated[k] for k in ('screening','chat','checkin','feedback','history'))):
            expire_prompts(c,uid)
        if old['chat'] != updated['chat']:
            db.execute(c,"DELETE FROM steward_imports WHERE user_id=:u AND kind='graph'",{'u':uid})
        db.execute(c, 'UPDATE steward_accounts SET settings=:s,since=CASE WHEN :reset THEN :at ELSE since END WHERE user_id=:u', {'u':uid,'s':db.dump(updated), 'reset':not updated['history'] and (old['history'] or not old['enabled']), 'at':db.now()})
        for source in ('screening','chat','checkin','feedback'):
            if not updated[source]:
                db.execute(c, 'DELETE FROM steward_evidence WHERE user_id=:u AND source=:s', {'u':uid,'s':source})
        live = {r['id'] for r in db.rows(c,'SELECT id FROM steward_evidence WHERE user_id=:u',{'u':uid})}
        for m in db.rows(c,'SELECT * FROM steward_memories WHERE user_id=:u',{'u':uid}):
            if not set(db.load(m['evidence_ids'], [])) <= live:
                db.execute(c,'DELETE FROM steward_memories WHERE id=:id',{'id':m['id']})
        invalidate(c, uid)
    try:
        from ...services.risk_analysis import sync_consent
        sync_consent(uid)
    except Exception:
        pass  # The risk worker retries consent synchronization independently.
    try:
        service.project_graph(uid)
    except Exception:
        pass
    return {'saved':True}


@router.post('/refresh')
def refresh(a=Depends(current)):
    if not db.enabled(a):
        raise HTTPException(409,'请先开启心理管家')
    with db.transaction() as c:
        db.execute(c,"UPDATE steward_accounts SET fingerprint='' WHERE user_id=:u",{'u':a['user_id']})
        db.dirty(a['user_id'],c)
    return {'queued':True}


@router.get('/evidence')
def evidence(offset: int=0, ids: str='', a=Depends(current)):
    with db.transaction() as c:
        if not db.enabled(a):
            return []
        if ids:
            # Keep the 30-position cap before deduplication and bind every ID.
            params = {f"id{i}": value for i, value in enumerate(ids.split(",")[:30])}
            marks = ",".join(f":{name}" for name in params)
            items = db.rows(c, f"SELECT * FROM steward_evidence WHERE user_id=:u AND id IN ({marks})",
                            {**params, "u": a["user_id"]})
            items.sort(key=lambda row: row["occurred_at"])
        else:
            items = db.rows(c, "SELECT * FROM steward_evidence WHERE user_id=:u "
                            "ORDER BY occurred_at DESC,id LIMIT 50 OFFSET :o",
                            {"u": a["user_id"], "o": max(0, offset)})
        for item in items:
            item['payload'] = db.load(item['payload'])
        return items


def suppress(c, uid, eid):
    item = db.one(c,'SELECT * FROM steward_evidence WHERE id=:id AND user_id=:u',{'id':eid,'u':uid})
    if not item:
        return
    expire_prompts(c,uid)
    db.execute(c,'INSERT INTO steward_suppressed(user_id,source,source_key) VALUES (:u,:s,:k) ON CONFLICT DO NOTHING',{'u':uid,'s':item['source'],'k':item['source_key']})
    db.execute(c,'DELETE FROM steward_evidence WHERE id=:id AND user_id=:u',{'u':uid,'id':eid})
    for m in db.rows(c,'SELECT * FROM steward_memories WHERE user_id=:u',{'u':uid}):
        if eid in db.load(m['evidence_ids'], []):
            db.execute(c,'DELETE FROM steward_memories WHERE id=:id',{'id':m['id']})
    invalidate(c,uid)


@router.delete('/evidence/{eid}')
def forget_evidence(eid: str, a=Depends(current)):
    with db.transaction() as c:
        suppress(c,a['user_id'],eid)
    try:
        service.project_graph(a['user_id'])
    except Exception:
        pass
    return {'forgotten':True}


class MemoryInput(BaseModel):
    expires: float | None = Field(None, gt=0,lt=4102444800)
    content: str = Field(min_length=1,max_length=1000)


@router.post('/memories')
def remember(body: MemoryInput, a=Depends(current)):
    if not db.enabled(a):
        raise HTTPException(409,'请先开启心理管家')
    mid = uuid.uuid4().hex
    eid = service.evidence_id(a['user_id'],'manual',mid)
    with db.transaction() as c:
        # MBTI 是单一事实：保存新类型即取代旧的本人报告，避免多条类型并存互相冲突。
        if re.search(service.MBTI_PATTERN, body.content, re.I):
            for old in db.rows(c, "SELECT id,body FROM steward_evidence WHERE user_id=:u AND source='manual'", {'u':a['user_id']}):
                if re.search(service.MBTI_PATTERN, old['body'], re.I):
                    suppress(c, a['user_id'], old['id'])
        if body.expires and body.expires <= time.time():
            raise HTTPException(422,'请选择将来的日期')
        service.put_evidence(c,a['user_id'],'manual',mid,db.now(),body.content,{'expires':body.expires})
        db.execute(c,"INSERT INTO steward_memories(id,user_id,kind,content,evidence_ids,status,corrected,created_at) VALUES (:id,:u,'self_report',:t,:e,'confirmed',1,:at)",{'id':mid,'u':a['user_id'],'t':body.content,'e':db.dump([eid]),'at':db.now()})
        db.dirty(a['user_id'],c)
    return {'saved':True}


class MemoryChange(BaseModel):
    action: str = Field(pattern='^(confirm|correct|forget)$')
    content: str = Field(default='',max_length=1000)


@router.put('/memories/{mid}')
def change_memory(mid: str, body: MemoryChange, a=Depends(current)):
    uid=a['user_id']
    with db.transaction() as c:
        m=db.one(c,'SELECT * FROM steward_memories WHERE id=:id AND user_id=:u',{'id':mid,'u':uid})
        if not m:
            raise HTTPException(404,'记忆不存在')
        if body.action=='forget':
            for eid in db.load(m['evidence_ids'],[]):
                suppress(c,uid,eid)
        elif body.action=='confirm':
            db.execute(c,"UPDATE steward_memories SET status='confirmed' WHERE id=:id",{'id':mid})
        else:
            if not body.content.strip():
                raise HTTPException(400,'请填写纠正后的内容')
            # A correction must never silently extend permission to remember a fact.
            expires = []
            for eid in db.load(m['evidence_ids'],[]):
                source = db.one(c,"SELECT payload FROM steward_evidence WHERE id=:id AND user_id=:u",dict(id=eid,u=uid))
                until = db.load(source['payload']).get('expires') if source else None
                if until:
                    expires.append(until)
                suppress(c,uid,eid)
            correction_key=uuid.uuid4().hex
            service.put_evidence(c,uid,'manual',correction_key,db.now(),body.content,{'expires':min(expires)} if expires else {})
            db.execute(c,"INSERT INTO steward_memories(id,user_id,kind,content,evidence_ids,status,corrected,created_at) VALUES (:id,:u,'self_report',:t,:e,'confirmed',1,:at)",{'id':mid,'u':uid,'t':body.content,'e':db.dump([service.evidence_id(uid,'manual',correction_key)]),'at':db.now()})
        invalidate(c,uid)
    try:
        service.project_graph(uid)
    except Exception:
        pass
    return {'saved':True}


@router.delete('/memory')
def clear(a=Depends(current)):
    uid=a['user_id']
    with db.transaction() as c:
        care.remove_private(c,uid)
        for e in db.rows(c,'SELECT id FROM steward_evidence WHERE user_id=:u',{'u':uid}):
            suppress(c,uid,e['id'])
        for table in ('steward_memories','steward_suggestions'):
            db.execute(c,f'DELETE FROM {table} WHERE user_id=:u',{'u':uid})
        s=db.load(a['settings']);s.update(enabled=False,history=False)
        db.execute(c,'UPDATE steward_accounts SET settings=:s,since=:at WHERE user_id=:u',{'u':uid,'s':db.dump(s),'at':db.now()})
        invalidate(c,uid)
    try:
        from ...services.risk_analysis import sync_consent
        sync_consent(uid)
    except Exception:
        pass
    try:
        service.project_graph(uid)
    except Exception:
        pass
    return {'cleared':True}


class SuggestionAction(BaseModel):
    action: str = Field(pattern='^(accept|dismiss)$')
    title: str = Field(default='',max_length=200)


@router.post('/suggestions/{sid}')
def suggestion(sid: str, body: SuggestionAction, a=Depends(current)):
    with db.transaction() as c:
        item=db.one(c,'SELECT * FROM steward_suggestions WHERE id=:id AND user_id=:u',{'id':sid,'u':a['user_id']})
    if not item or not db.enabled(a):
        raise HTTPException(404,'建议不存在')
    if body.action=='accept':
        with db.transaction() as c:
            ids={r['id'] for r in db.rows(c,'SELECT id FROM steward_evidence WHERE user_id=:u',{'u':a['user_id']})}
        if not set(db.load(item['evidence_ids'],[])) <= ids:
            raise HTTPException(409,'建议依据已经变化，请刷新档案')
        try:
            result=service.bridge('plan',uid=a['user_id'],body={'user_id':a['user_id'],'suggestion_id':sid,'title':body.title.strip() or item['title'],'detail':item['detail']})
        except Exception:
            raise HTTPException(503,'行动计划暂未保存，请稍后重试')
        with db.transaction() as c:
            db.execute(c,"UPDATE steward_suggestions SET state='accepted',plan_id=:p WHERE id=:id AND user_id=:u",{'p':result['id'],'id':sid,'u':a['user_id']})
    else:
        with db.transaction() as c:
            db.execute(c,"UPDATE steward_suggestions SET state='dismissed' WHERE id=:id AND user_id=:u",{'id':sid,'u':a['user_id']})
    return {'saved':True}


@router.get('/graph')
def graph(a=Depends(current)):
    result=state(a)
    uid=a['user_id'];nodes=[{'id':uid,'name':'我','label':'User'}];links=[]
    with db.transaction() as c:
        ev=db.rows(c,'SELECT * FROM steward_evidence WHERE user_id=:u',{'u':uid}) if db.enabled(a) else []
        derived=service.derived_graph(a,c,{e['id'] for e in ev})
    for e in ev:
        nodes.append({'id':e['id'],'name':e['body'][:30],'label':'Evidence','category':e['source']})
        links.append({'source':uid,'target':e['id'],'relation':'本人记录','category':e['occurred_at'][:10]})
    for m in result['memories']:
        nodes.append({'id':m['id'],'name':m['content'],'label':'Memory','category':m['status']})
        links.append({'source':uid,'target':m['id'],'relation':'已确认' if m['status']=='confirmed' else '待确认','category':m['status']})
        for eid in m['evidence_ids']:
            links.append({'source':m['id'],'target':eid,'relation':'依据','category':'依据'})
    for item in derived:
        nodes.append({'id':item['id'],'name':item['name'],'label':item['kind'],'category':item['status']})
        links.append({'source':uid,'target':item['id'],'relation':item['status']})
        for eid in item['evidence_ids']:
            links.append({'source':item['id'],'target':eid,'relation':'依据'})
    from ...core.neo4j import neo4j_health
    return {'user_id':uid,'nodes':nodes,'links':links,'neo4j_connected':neo4j_health(),'mock':False,'steward':True}


class ChatInput(BaseModel):
    mode: str = Field('auto', pattern='^(auto|listen|act|think|casual)$')
    message_id: str | None = None
    id: str = Field(pattern='^[a-zA-Z0-9_-]{8,80}$')
    message: str = Field(min_length=1,max_length=4000)
    history: list[dict] = Field(default_factory=list,max_length=12)
    thread_id: str = Field(default='legacy', pattern='^(legacy|[a-f0-9]{32})$')
    checkin_id: int | None = Field(default=None, gt=0)


class ChatThreadInput(BaseModel):
    id: str = Field(pattern='^[a-f0-9]{32}$')


def thread_record(c, uid, thread_id):
    return db.one(c, 'SELECT id,title,updated_at,deleted_at FROM steward_chat_threads WHERE user_id=:u AND id=:t',
                  {'u': uid, 't': thread_id})


def insert_thread(c, uid, thread_id, title=''):
    at = db.now()
    db.execute(c, """INSERT INTO steward_chat_threads(user_id,id,title,created_at,updated_at)
                     VALUES (:u,:t,:title,:at,:at) ON CONFLICT(user_id,id) DO NOTHING""",
               {'u': uid, 't': thread_id, 'title': title, 'at': at})


def active_thread(c, uid, thread_id, *, create_legacy=False):
    if create_legacy and thread_id == 'legacy':
        insert_thread(c, uid, thread_id, '历史对话')
    row = thread_record(c, uid, thread_id)
    if row is None:
        raise HTTPException(404, '对话不存在')
    if row['deleted_at']:
        raise HTTPException(410, '对话已删除')
    return row


@router.get('/chat/threads')
def list_threads(include_legacy: bool = False, a=Depends(current)):
    uid = a['user_id']
    with db.transaction() as c:
        if include_legacy or db.one(c, """SELECT 1 FROM steward_evidence AS e
            WHERE e.user_id=:u AND e.source='chat' AND NOT EXISTS
            (SELECT 1 FROM steward_chat_runs AS r WHERE r.id=e.source_key) LIMIT 1""", {'u': uid}):
            insert_thread(c, uid, 'legacy', '历史对话')
        return db.rows(c, """SELECT id,title,updated_at FROM steward_chat_threads
                            WHERE user_id=:u AND deleted_at IS NULL ORDER BY updated_at DESC,id""", {'u': uid})


@router.post('/chat/threads')
def create_thread(body: ChatThreadInput, a=Depends(current)):
    uid = a['user_id']
    with db.transaction() as c:
        insert_thread(c, uid, body.id)
        row = active_thread(c, uid, body.id)
    return {key: row[key] for key in ('id', 'title', 'updated_at')}


class SafetyInput(BaseModel):
    message: str = Field(min_length=1,max_length=4000)


@router.post('/safety')
def safety(body: SafetyInput,a=Depends(current)):
    from ...services.clinical_lexicon import scan_crisis
    return {'crisis_hits':scan_crisis(body.message)}


@router.post('/chat/runs')
def submit_chat(body: ChatInput,a=Depends(current)):
    uid, thread_id = a['user_id'], body.thread_id
    seed = f'{uid}:{body.id}' if thread_id == 'legacy' else f'{uid}:{thread_id}:{body.id}'
    rid = hashlib.sha256(seed.encode()).hexdigest()
    with db.transaction() as c:
        db.lock_account(c, uid)
        active_thread(c, uid, thread_id, create_legacy=True)
        row = db.one(c, 'SELECT message,checkin_id,status FROM steward_chat_runs WHERE id=:id', {'id': rid})
        if row:
            if row['message'] != body.message or row['checkin_id'] != body.checkin_id:
                raise HTTPException(409, '消息标识已用于其他内容')
            if row['status'] == 'failed':
                db.execute(c, "UPDATE steward_chat_runs SET status='queued',error='' WHERE id=:id", {'id': rid})
            return {'id': rid}
        at = db.now()
        if thread_id == 'legacy':
            history = [
                {'role': item['role'], 'content': str(item.get('text') or item.get('content') or '')[:4000]}
                for item in body.history if item.get('role') in ('user', 'assistant')
            ]
        else:
            earlier = db.rows(c, """SELECT message,reply,status FROM steward_chat_runs
                WHERE user_id=:u AND thread_id=:t ORDER BY created_at DESC,id DESC LIMIT 6""",
                {'u': uid, 't': thread_id})
            history = []
            for turn in reversed(earlier):
                history.append({'role': 'user', 'content': turn['message']})
                if turn['status'] == 'done':
                    history.append({'role': 'assistant', 'content': turn['reply']})
        if body.checkin_id is not None:
            saved = db.execute(c, """UPDATE daily_checkins SET status='replied',reply=:m,replied_at=:at
                WHERE id=:checkin AND user_id IN (:u,:name) AND status='pending'""",
                {'m': body.message.strip(), 'at': at, 'checkin': body.checkin_id, 'u': uid, 'name': a['username']})
            if saved.rowcount != 1:
                raise HTTPException(409, '问询已处理或无法访问')
        if body.message_id:
            changed=db.execute(c,'''UPDATE care_tasks SET status='replied',version=version+1
                WHERE user_id=:u AND id=:id AND status='delivered' AND expires>:now AND due<=:now''',
                dict(u=uid,id=body.message_id,now=time.time()))
            if not changed.rowcount:
                raise HTTPException(409,'关怀已处理或失效')
        db.execute(c,'INSERT INTO care_chat VALUES (:id,:mode,:task)',dict(id=rid,mode=body.mode,task=body.message_id))
        db.execute(c, """INSERT INTO steward_chat_runs(id,user_id,thread_id,checkin_id,message,history,created_at)
                     VALUES (:id,:u,:t,:checkin,:m,:h,:at)""",
                   {'id': rid, 'u': uid, 't': thread_id, 'checkin': body.checkin_id,
                    'm': body.message, 'h': db.dump(history), 'at': at})
        db.execute(c, """UPDATE steward_chat_threads SET updated_at=:at,
                     title=CASE WHEN title='' THEN :title ELSE title END WHERE user_id=:u AND id=:t""",
                   {'at': at, 'title': ' '.join(body.message.split())[:40], 'u': uid, 't': thread_id})
    return {'id':rid}


@router.get('/chat/runs/{rid}')
def chat_run(rid: str,a=Depends(current)):
    with db.transaction() as c:
        row=db.one(c,'SELECT id,message,reply,status,error,created_at FROM steward_chat_runs WHERE id=:id AND user_id=:u',{'id':rid,'u':a['user_id']})
    if not row:
        raise HTTPException(404,'对话不存在')
    return row


@router.post('/chat/runs/{rid}/retry')
def retry_chat(rid: str,a=Depends(current)):
    chat_run(rid,a)
    with db.transaction() as c:
        db.execute(c,"UPDATE steward_chat_runs SET status='queued',error='' WHERE id=:id AND user_id=:u AND status='failed'",{'id':rid,'u':a['user_id']})
    return {'queued':True}


@router.get('/chat/history')
def chat_history(thread_id: str = 'legacy', a=Depends(current)):
    with db.transaction() as c:
        if thread_id != 'legacy' or thread_record(c, a['user_id'], thread_id):
            active_thread(c, a['user_id'], thread_id)
        return db.rows(c, """SELECT id,message,reply,status,error,created_at FROM steward_chat_runs
                            WHERE user_id=:u AND thread_id=:t ORDER BY created_at DESC,id DESC LIMIT 200""",
                       {'u': a['user_id'], 't': thread_id})[::-1]


def delete_threads(c, a, thread_ids):
    uid = a['user_id']
    sources = set()
    checkin_ids = set()
    legacy_messages = []
    for thread_id in thread_ids:
        params = {'u': uid, 't': thread_id}
        runs = db.rows(c, 'SELECT id,checkin_id,message,created_at FROM steward_chat_runs WHERE user_id=:u AND thread_id=:t', params)
        sources.update(('chat', run['id']) for run in runs)
        checkin_ids.update(run['checkin_id'] for run in runs if run['checkin_id'] is not None)
        if thread_id == 'legacy':
            orphaned = db.rows(c, """SELECT source_key,body,occurred_at FROM steward_evidence AS e
                WHERE e.user_id=:u AND e.source='chat' AND NOT EXISTS
                (SELECT 1 FROM steward_chat_runs AS r WHERE r.id=e.source_key)""", params)
            sources.update(('chat', row['source_key']) for row in orphaned)
            legacy_messages = [(run['message'], run['created_at']) for run in runs]
            legacy_messages.extend((row['body'], row['occurred_at']) for row in orphaned)
        # Keep only a tombstone so a retry or an old browser cannot recreate the thread.
        db.execute(c, """UPDATE steward_chat_threads SET title='',deleted_at=:at
                         WHERE user_id=:u AND id=:t AND deleted_at IS NULL""", {**params, 'at': db.now()})
        db.execute(c, 'DELETE FROM care_tasks WHERE user_id=:u AND thread_id=:t', params)
        db.execute(c, 'DELETE FROM steward_chat_runs WHERE user_id=:u AND thread_id=:t', params)

    if (legacy_messages or checkin_ids) and inspect(c).has_table('daily_checkins'):
        checkins = db.rows(c, """SELECT id,reply,replied_at FROM daily_checkins
                                 WHERE user_id IN (:u,:n) AND status='replied' AND reply<>''""",
                           {'u': uid, 'n': a['username']})
        for item in checkins:
            if item['id'] not in checkin_ids and not service.matches_legacy_reply(item, legacy_messages):
                continue
            checkin_ids.add(item['id'])
            db.execute(c, "UPDATE daily_checkins SET reply='' WHERE id=:id", {'id': item['id']})
    sources.update(('checkin', str(checkin_id)) for checkin_id in checkin_ids)
    if sources:
        evidence_ids = {service.evidence_id(uid, source, key) for source, key in sources}
        for source, key in sources:
            db.execute(c, 'DELETE FROM steward_evidence WHERE user_id=:u AND source=:s AND source_key=:k',
                       {'u': uid, 's': source, 'k': key})
        for table in ('steward_memories', 'steward_suggestions'):
            for row in db.rows(c, f'SELECT id,evidence_ids FROM {table} WHERE user_id=:u', {'u': uid}):
                if evidence_ids.intersection(db.load(row['evidence_ids'], [])):
                    db.execute(c, f'DELETE FROM {table} WHERE id=:id AND user_id=:u', {'id': row['id'], 'u': uid})
        expire_prompts(c, uid)
        db.execute(c, "UPDATE steward_accounts SET snapshot='{}',fingerprint='' WHERE user_id=:u", {'u': uid})
        db.dirty(uid, c)


def sync_thread_deletion(uid):
    try:
        service.project_graph(uid)
    except Exception:
        pass  # The worker retries the SQL projection.


@router.delete('/chat/threads/{thread_id}')
def delete_thread(thread_id: str, a=Depends(current)):
    uid = a['user_id']
    with db.transaction() as c:
        db.lock_account(c, uid)
        row = thread_record(c, uid, thread_id)
        if row is None:
            raise HTTPException(404, '对话不存在')
        if not row['deleted_at']:
            delete_threads(c, a, [thread_id])
    sync_thread_deletion(uid)
    return {'deleted': True}


@router.delete('/chat/history')
def clear_chat(a=Depends(current)):
    uid = a['user_id']
    with db.transaction() as c:
        db.lock_account(c, uid)
        insert_thread(c, uid, 'legacy', '历史对话')
        threads = db.rows(c, 'SELECT id FROM steward_chat_threads WHERE user_id=:u AND deleted_at IS NULL', {'u': uid})
        delete_threads(c, a, [thread['id'] for thread in threads])
    sync_thread_deletion(uid)
    return {'cleared':True}


class HistoryImport(BaseModel):
    messages: list[dict] = Field(max_length=200)


@router.post('/chat/import')
def import_chat(body: HistoryImport,a=Depends(current)):
    if not body.messages:
        return {'imported': True}
    uid = a['user_id']
    with db.transaction() as c:
        db.lock_account(c, uid)
        settings = get_account(c, uid)
        if not db.enabled(settings, 'chat') or not db.load(settings['settings'])['history']:
            raise HTTPException(409, '需要先允许聊天记忆和历史导入')
        legacy = thread_record(c, uid, 'legacy')
        if legacy and legacy['deleted_at']:
            return {'imported': False, 'legacy_deleted': True}
        active_thread(c, uid, 'legacy', create_legacy=True)
        for m in body.messages:
            if m.get('role')!='user' or not str(m.get('text','')).strip():
                continue
            key=hashlib.sha256(db.dump([m.get('at'),m.get('id'),m.get('text')]).encode()).hexdigest()
            at=str(m.get('at') or '')
            if not at:
                continue
            service.put_evidence(c,a['user_id'],'chat','import:'+key,at,str(m['text'])[:4000],{})
        db.dirty(a['user_id'],c)
    return {'imported':True}

"""Isolated regression tests: never use the checkout's health records or model key."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from app.core.auth import require_user
from app.db.models import DailyCheckin
from app.services import steward as service, steward_store as store
from app.api.v1.steward import router, clear


class StewardTests(unittest.TestCase):
    def test_risk_uses_business_canonical_summary_and_never_mbti(self):
        self.enable()
        with store.transaction() as c:
            service.put_evidence(c,'1','screening','older','2026-11-16T00:00:00+00:00','原始量表',{'scale':'PHQ-9','alert_level':'orange'})
            service.put_evidence(c,'1','screening','newer',store.now(),'原始量表',{'scale':'PHQ-9','alert_level':'green'})
            service.put_evidence(c,'1','manual','type',store.now(),'我的 MBTI 是 INFP',{})
        canonical={'level':'yellow','data_version':'shared-v1','rule_version':'test','safety':{'status':'not_identified'},'computed_at':store.now()}
        with patch.object(service,'bridge',return_value=canonical) as bridge:
            data=self.client.get('/steward').json()
            self.assertEqual(bridge.call_args.args[0],'risk-summary')
        self.assertEqual(data['indicators']['risk']['level'],'yellow')
        self.assertEqual(data['indicators']['risk']['data_version'],'shared-v1')
        self.assertEqual(data['indicators']['mbti']['type'],'INFP')
        self.assertEqual(data['indicators']['mbti']['status'],'self_report')

    def test_no_screening_does_not_imply_low_risk_and_references_are_not_risk(self):
        self.enable()
        with store.transaction() as c:
            service.put_evidence(c,'1','screening','retrieval',store.now(),'参考结果',{'assessment':{'analysisMode':'retrieval','level':'red'}})
        self.assertEqual(self.client.get('/steward').json()['indicators']['risk']['level'],'unknown')

    def test_readable_portrait_is_available_without_memory_confirmation(self):
        self.enable();eid=self.seed()
        raw={'observations':[{'text':'近期有睡眠困扰','evidence_ids':[eid]}], 'portrait':[{'text':'你愿意表达自己的感受，也在寻找适合自己的调整方式。','evidence_ids':[eid]}], 'mbti':{'type':'INFP','reason':'推测','evidence_ids':[eid]}}
        with patch.object(service.llm_client,'chat',return_value=json.dumps(raw,ensure_ascii=False)):service.refresh('1')
        data=self.client.get('/steward').json()
        self.assertTrue(data['snapshot']['portrait'])
        self.assertNotIn('mbti',data['snapshot'],'one observation cannot assign a type')

    def test_missing_portrait_triggers_focused_generation(self):
        self.enable();eid=self.seed()
        observation={'observations':[{'text':'近期表达了睡眠困扰','evidence_ids':[eid]}]}
        portrait={'portrait':[{'text':'你愿意表达感受，也在主动寻找照顾自己的方法。','evidence_ids':[eid]}]}
        with patch.object(service.settings,'llm_base_url','https://maas-api.cn-huabei-1.xf-yun.com/v1'),patch.object(service.llm_client,'chat',side_effect=[json.dumps(observation),json.dumps(portrait)]) as chat:service.refresh('1')
        self.assertTrue(self.client.get('/steward').json()['snapshot']['portrait'])
        self.assertEqual(len(chat.call_args_list),2)
        for call in chat.call_args_list:
            self.assertEqual(call.kwargs['extra_body'],{'thinking':{'type':'disabled'}})

    def test_mbti_self_report_replaces_previous_type(self):
        self.enable()
        for t in ('ISFJ','ESFJ','ESFJ'):
            self.assertEqual(self.client.post('/steward/memories',json={'content':f'我的 MBTI 是 {t}'}).status_code,200)
        with store.transaction() as c:
            ev=store.rows(c,"SELECT body FROM steward_evidence WHERE user_id='1' AND source='manual'")
            mem=store.rows(c,"SELECT content FROM steward_memories WHERE user_id='1'")
        self.assertEqual([e['body'] for e in ev],['我的 MBTI 是 ESFJ'])
        self.assertEqual([m['content'] for m in mem],['我的 MBTI 是 ESFJ'])
        data=self.client.get('/steward').json()
        self.assertEqual(data['indicators']['mbti']['type'],'ESFJ')
        # 再次更正类型时仍然只保留最新报告，旧类型不并存。
        self.client.post('/steward/memories',json={'content':'我的 MBTI 是 ISFJ'})
        with store.transaction() as c:
            ev=store.rows(c,"SELECT body FROM steward_evidence WHERE user_id='1' AND source='manual'")
        self.assertEqual([e['body'] for e in ev],['我的 MBTI 是 ISFJ'])
        data=self.client.get('/steward').json()
        self.assertEqual(data['indicators']['mbti']['type'],'ISFJ')

    def test_portrait_drops_mbti_echo_and_duplicates(self):
        self.enable();eid=self.seed()
        raw={'observations':[{'text':'近期有睡眠困扰','evidence_ids':[eid]}],
             'portrait':[{'text':'我的 MBTI 是 ISFJ','evidence_ids':[eid]},
                         {'text':'您愿意表达感受，也在寻找适合自己的调整方式。','evidence_ids':[eid]},
                         {'text':'您愿意表达感受，也在寻找适合自己的调整方式','evidence_ids':[eid]}]}
        with patch.object(service.llm_client,'chat',return_value=json.dumps(raw,ensure_ascii=False)):service.refresh('1')
        portrait=self.client.get('/steward').json()['snapshot']['portrait']
        self.assertEqual([p['text'] for p in portrait],['您愿意表达感受，也在寻找适合自己的调整方式。'])

    def test_mbti_only_portrait_falls_back_to_focused_generation(self):
        self.enable();eid=self.seed()
        main={'observations':[{'text':'近期有睡眠困扰','evidence_ids':[eid]}],
              'portrait':[{'text':'我的 MBTI 是 ISFJ','evidence_ids':[eid]},
                          {'text':'我是 ISFJ。','evidence_ids':[eid]}]}
        focused={'portrait':[{'text':'您愿意说出自己的困扰，这是照顾自己的开始。','evidence_ids':[eid]}]}
        with patch.object(service.llm_client,'chat',side_effect=[json.dumps(main,ensure_ascii=False),json.dumps(focused,ensure_ascii=False)]):service.refresh('1')
        portrait=self.client.get('/steward').json()['snapshot']['portrait']
        self.assertEqual([p['text'] for p in portrait],['您愿意说出自己的困扰，这是照顾自己的开始。'])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.engine = create_engine('sqlite:///' + str(Path(self.tmp.name)/'test.db'), connect_args={'check_same_thread':False})
        self.engine_patch = patch.object(store, 'engine', self.engine); self.engine_patch.start()
        store.init()
        self.graph = patch.object(service,'project_graph',return_value=True);self.graph.start()
        self.user = {'sub':'1','username':'alice','role':'user'}
        app=FastAPI();app.include_router(router)
        app.dependency_overrides[require_user]=lambda:self.user
        self.client=TestClient(app)
        self.client.get('/steward')

    def tearDown(self):
        self.client.close();self.graph.stop();self.engine_patch.stop();self.engine.dispose();self.tmp.cleanup()

    def enable(self,**extra):
        self.assertEqual(self.client.put('/steward/settings',json={**store.DEFAULTS,'enabled':True,**extra}).status_code,200)

    def seed(self,source='screening',key='a',body='最近准备考试，晚上入睡比较困难。',at=None):
        with store.transaction() as c:
            service.put_evidence(c,'1',source,key,at or store.now(),body,{})
        return service.evidence_id('1',source,key)

    def analyze(self,eid,callback=None):
        with store.transaction() as c:
            ids=[e['id'] for e in store.rows(c,'SELECT id FROM steward_evidence WHERE user_id=\'1\'')]
        value={'observations':[{'text':'最近提到入睡困扰','evidence_ids':[eid]}], 'traits':[{'text':'可能倾向自己处理压力','evidence_ids':ids}], 'suggestions':[{'title':'安排短暂放松','detail':'选择自己愿意尝试的小事','reason':'最近提到睡眠困扰','evidence_ids':[eid]}]}
        def call(*args,**kwargs):
            if callback:callback()
            return json.dumps(value,ensure_ascii=False)
        with patch.object(service.llm_client,'chat',side_effect=call):service.refresh('1')
        return self.client.get('/steward').json()

    def test_worker_runs_full_sync_then_dirty_cleanup_and_care(self):
        from queue import Queue
        from threading import Event

        self.enable()
        store.account({'sub': '2', 'role': 'user'})
        with store.transaction() as c:
            store.execute(c, 'UPDATE steward_accounts SET dirty=0,lease=0,retry_at=0')
        dispatched = Queue()
        care_ran = Event()
        with patch.object(service, 'process_user', side_effect=lambda uid: dispatched.put(('sync', uid))), \
             patch.object(service, 'cleanup_user', side_effect=lambda uid: dispatched.put(('cleanup', uid))), \
             patch.object(service.care, 'tick', side_effect=lambda submit: care_ran.set()):
            close = service.start_worker()
            try:
                # The first tick includes clean enabled accounts, after which only
                # dirty rows should be dispatched until the next full sync.
                self.assertTrue(care_ran.wait(5), 'dispatcher did not complete its first tick')
                self.assertEqual(dispatched.get(timeout=4), ('sync', '1'))
                with store.transaction() as c:
                    store.execute(c, "UPDATE steward_accounts SET lease=0 WHERE user_id='1'")
                    store.dirty('2', c)
                self.assertEqual(dispatched.get(timeout=5), ('cleanup', '2'))
            finally:
                close()

    def test_evidence_by_id_preserves_scope_order_duplicates_and_input_cap(self):
        def fetch(*ids):
            response = self.client.get('/steward/evidence', params={'ids': ','.join(ids)})
            self.assertEqual(response.status_code, 200)
            return [record['id'] for record in response.json()]
        first = self.seed(key='first', at='2026-04-01')
        self.assertEqual(fetch(first), [])
        self.enable()
        other = self.seed(key='later', at='2026-04-02')
        self.assertEqual(fetch(other, 'missing', first, first), [first, other])
        self.assertEqual(fetch(*([first]*30+[other])), [first])
        self.user = {'sub':'2', 'username':'bob', 'role':'user'}
        self.enable()
        self.assertEqual(fetch(first, other), [])

    def test_no_consent_no_context_and_account_isolation(self):
        self.seed();self.assertEqual(service.context('1'),'')
        self.enable();eid=self.seed();self.analyze(eid)
        self.user={'sub':'2','username':'bob','role':'user'}
        self.assertEqual(self.client.get('/steward').json()['evidence_count'],0)
        self.assertEqual(self.client.get('/steward/evidence').json(),[])
        self.assertEqual(service.context('2'),'')
        self.user={'sub':'1','username':'alice','role':'admin'}
        self.assertEqual(self.client.get('/steward').status_code,403)

    def test_grounding_confirmation_and_forgiving_source(self):
        self.enable();eid=self.seed();self.seed(key='b',at='2026-01-01T00:00:00+00:00');state=self.analyze(eid)
        self.assertEqual(state['snapshot']['source'],'ai')
        self.assertEqual(state['memories'][0]['status'],'pending')
        self.assertNotIn('可能倾向',service.context('1'))
        mid=state['memories'][0]['id']
        self.client.put('/steward/memories/'+mid,json={'action':'confirm'})
        self.assertIn('可能倾向',service.context('1'))
        self.client.put('/steward/memories/'+mid,json={'action':'correct','content':'我更喜欢和朋友讨论压力'})
        self.assertNotIn('入睡比较困难',service.context('1'))
        self.assertIn('我更喜欢和朋友讨论压力',service.context('1'))
        with store.transaction() as c:
            service.put_evidence(c,'1','screening','a',store.now(),'旧错误重新导入',{})
            self.assertIsNone(store.one(c,'SELECT id FROM steward_evidence WHERE id=:id',{'id':eid}))

    def test_withdrawal_immediately_invalidates_old_derived_state(self):
        self.enable(chat=True);eid=self.seed('chat');self.analyze(eid)
        self.client.put('/steward/settings',json={**store.DEFAULTS,'enabled':True,'chat':False})
        state=self.client.get('/steward').json()
        self.assertEqual(state['snapshot'],{})
        self.assertEqual(state['evidence_count'],0)
        self.assertEqual(state['memories'],[])
        self.assertNotIn('入睡',service.context('1'))

    def test_clear_during_model_request_cannot_resurrect(self):
        self.enable();eid=self.seed()
        state=self.analyze(eid,lambda:clear(store.account(self.user)))
        self.assertFalse(state['settings']['enabled'])
        self.assertEqual(state['memories'],[])
        self.assertEqual(state['snapshot'],{})
        self.assertEqual(state['evidence_count'],0)

    def test_invalid_model_citations_filtered_and_old_state_not_current(self):
        out=service.parse_output(json.dumps({'summary':'编造','observations':[{'text':'编造','evidence_ids':['foreign']}]}),{'own'})
        self.assertEqual(out['observations'],[])
        self.assertNotEqual(out['summary'],'编造')
        self.enable();eid=self.seed(at='2020-01-01');state=self.analyze(eid)
        self.assertEqual(state['snapshot']['observations'],[])
        self.assertIn('不足',state['snapshot']['summary'])

    def test_home_highlight_is_saved_only_with_recent_observation_evidence(self):
        self.enable(chat=True)
        recent = self.seed('chat')
        old = self.seed('chat', key='old', at='2020-01-01')
        highlight = {'advice': '固定起床时间，观察睡眠。', 'evidence_ids': [recent]}
        value = {
            'observations': [{'text': '最近提到入睡困扰', 'evidence_ids': [recent, old]}],
            'portrait': [{'text': '您愿意说出最近的困扰', 'evidence_ids': [recent]}],
            'home_highlight': highlight,
        }
        for invalid in (
            {**highlight, 'evidence_ids': [old]},
            {**highlight, 'evidence_ids': ['another-user']},
            {**highlight, 'advice': '可以记下感受。也可以做两件事。'},
            {**highlight, 'advice': '固定起床时间，观察下睡眠'},
        ):
            output = service.parse_output(json.dumps({**value, 'home_highlight': invalid}),
                                          {recent, old}, recent_ids={recent})
            self.assertNotIn('home_highlight', output)
            self.assertTrue(output['observations'])

        with patch.object(service.llm_client, 'chat', return_value=json.dumps(value)) as model:
            service.refresh('1')
            service.refresh('1')
        model.assert_called_once()
        state = self.client.get('/steward').json()
        self.assertEqual(state['snapshot']['home_highlight'], {
            'advice': '固定起床时间，观察睡眠', 'evidence_ids': [recent],
        })
        self.enable(chat=False)
        self.assertNotIn('home_highlight', self.client.get('/steward').json()['snapshot'])

    def test_model_outage_preserves_previous_snapshot(self):
        self.enable();eid=self.seed();self.analyze(eid);self.seed(key='b',body='新增记录')
        with patch.object(service.llm_client,'chat',return_value=''):
            with self.assertRaises(RuntimeError):service.refresh('1')
        self.assertEqual(self.client.get('/steward').json()['version'],1)

    def test_durable_chat_idempotency_and_reconnect(self):
        self.enable(chat=True)
        body={'id':'message_12345','message':'我喜欢散步','history':[]}
        rid=self.client.post('/steward/chat/runs',json=body).json()['id']
        self.assertEqual(self.client.post('/steward/chat/runs',json=body).json()['id'],rid)
        with patch.object(service.llm_client,'stream_chat_messages',return_value=iter(['我在','听。'])):service.process_chat(rid)
        rows=self.client.get('/steward/chat/history').json()
        self.assertEqual(len(rows),1);self.assertEqual(rows[0]['reply'],'我在听。');self.assertEqual(rows[0]['status'],'done')
        self.user={'sub':'2','username':'bob','role':'user'}
        self.assertEqual(self.client.get('/steward/chat/runs/'+rid).status_code,404)

    def test_partial_chat_failure_is_explicit_and_retry_uses_same_job(self):
        rid=self.client.post('/steward/chat/runs',json={'id':'message_12345','message':'你好'}).json()['id']
        def broken(*args,**kwargs):
            yield '半句话'
            raise RuntimeError('broken')
        with patch.object(service.llm_client,'stream_chat_messages',side_effect=broken):service.process_chat(rid)
        row=self.client.get('/steward/chat/runs/'+rid).json()
        self.assertEqual(row['status'],'failed');self.assertEqual(row['reply'],'半句话')
        self.client.post('/steward/chat/runs',json={'id':'message_12345','message':'你好'})
        with patch.object(service.llm_client,'stream_chat_messages',return_value=iter(['完整回复'])):service.process_chat(rid)
        self.assertEqual(self.client.get('/steward/chat/runs/'+rid).json()['reply'],'完整回复')

    def test_chat_threads_isolate_history_and_remove_derived_memory(self):
        self.enable(chat=True)
        root = '/steward/chat'
        first, second = 'a' * 32, 'b' * 32
        for thread in (first, second):
            self.assertEqual(self.client.post(root + '/threads', json={'id': thread}).status_code, 200)

        def send(thread, text):
            result = self.client.post(root + '/runs', json={
                'id': 'message_12345', 'thread_id': thread, 'message': text,
                'history': [{'role': 'user', 'text': '其他会话的浏览器记录'}],
            })
            self.assertEqual(result.status_code, 200)
            return result.json()['id']

        removed = send(first, '第一段的专属记忆')
        retained = send(second, '第二段的专属记忆')
        with patch.object(service.llm_client, 'stream_chat_messages', return_value=iter(['收到'])) as model:
            service.process_chat(retained)
        self.assertNotIn('其他会话的浏览器记录', json.dumps(model.call_args.args, ensure_ascii=False))
        self.assertEqual([r['id'] for r in self.client.get(root + '/history', params={'thread_id': first}).json()], [removed])

        fixture = {'user_id': '1', 'username': 'alice', 'version': 1, 'scales': [], 'plans': [], 'multimodal': []}
        with patch.object(service, 'bridge', return_value=fixture):
            service.reconcile('1')
            evidence = service.evidence_id('1', 'chat', removed)
            self.analyze(evidence)
            self.assertIn('第一段的专属记忆', service.context('1'))
            self.assertEqual(self.client.delete(root + '/threads/' + first).status_code, 200)
            service.process_chat(removed)
            service.reconcile('1')
            context = service.context('1')
        self.assertNotIn('第一段的专属记忆', context)
        self.assertIn('第二段的专属记忆', context)
        self.assertEqual(self.client.get(root + '/runs/' + removed).status_code, 404)
        self.assertEqual(self.client.post(root + '/threads', json={'id': first}).status_code, 410)
        self.assertEqual(self.client.get('/steward').json()['snapshot'], {})
        self.user = {'sub': '2', 'username': 'bob', 'role': 'user'}
        self.assertEqual(self.client.delete(root + '/threads/' + second).status_code, 404)

    def test_delete_legacy_history_blocks_backfill(self):
        self.enable(chat=True)
        root = '/steward/chat'
        messages = [{'id': 11, 'role': 'user', 'text': '仅存在旧版缓存', 'at': store.now()}]
        self.assertEqual(self.client.post(root + '/import', json={'messages': messages}).status_code, 200)
        self.assertIn('仅存在旧版缓存', service.context('1'))
        self.assertEqual(self.client.delete(root + '/threads/legacy').status_code, 200)
        self.assertEqual(self.client.post(root + '/import', json={'messages': messages}).json(),
                         {'imported': False, 'legacy_deleted': True})
        self.assertNotIn('仅存在旧版缓存', service.context('1'))
        self.assertEqual(self.client.get(root + '/threads?include_legacy=true').json(), [])

    def test_deleted_thread_cannot_be_resurrected_by_an_inflight_reply_or_profile(self):
        self.enable(chat=True)
        root = '/steward/chat'
        thread = 'd' * 32
        self.client.post(root + '/threads', json={'id': thread})
        rid = self.client.post(root + '/runs', json={'id': 'message_12345', 'thread_id': thread,
                                                     'message': '正在生成时删除'}).json()['id']
        eid = self.seed('chat', rid)

        def stream(_):
            yield '旧回复'
            self.analyze(eid, lambda: self.client.delete(root + '/threads/' + thread))
            yield '删除后到达的回复'

        with patch.object(service.llm_client, 'stream_chat_messages', side_effect=stream):
            service.process_chat(rid)
        self.assertEqual(self.client.get(root + '/runs/' + rid).status_code, 404)
        state = self.client.get('/steward').json()
        self.assertEqual(state['snapshot'], {})
        self.assertEqual(state['memories'], [])

    def test_original_single_history_migrates_into_a_legacy_thread(self):
        with tempfile.TemporaryDirectory() as temp:
            engine = create_engine('sqlite:///' + str(Path(temp) / 'old.db'))
            try:
                with engine.begin() as conn:
                    conn.exec_driver_sql("""CREATE TABLE steward_chat_runs (
                        id TEXT PRIMARY KEY,user_id TEXT NOT NULL,message TEXT NOT NULL,reply TEXT NOT NULL DEFAULT '',
                        history TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'queued',error TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL,lease REAL NOT NULL DEFAULT 0)""")
                    conn.exec_driver_sql("INSERT INTO steward_chat_runs(id,user_id,message,history,created_at) VALUES ('old','1','旧版消息','[]','2026-11-01')")
                with patch.object(store, 'engine', engine):
                    store.init()
                    store.init()
                    rows = self.client.get('/steward/chat/threads').json()
                    self.assertEqual([row['id'] for row in rows], ['legacy'])
                    self.assertEqual(self.client.get('/steward/chat/history').json()[0]['message'], '旧版消息')
            finally:
                engine.dispose()

    def test_checkin_reply_from_removed_thread_cannot_reenter_memory(self):
        self.enable(chat=True, checkin=True)
        DailyCheckin.__table__.create(self.engine)
        with store.transaction() as conn:
            store.execute(conn, "INSERT INTO daily_checkins(id,user_id,message,status,reply,source,checkin_date,created_at,replied_at) VALUES (1,'alice','今天近况如何','pending','','login',:day,:at,'')", {'day': store.now()[:10], 'at': store.now()})
        root = '/steward/chat'
        thread = 'c' * 32
        self.client.post(root + '/threads', json={'id': thread})
        result = self.client.post(root + '/runs', json={'id': 'message_12345', 'thread_id': thread,
                                                       'message': '随对话删除的问询答复', 'checkin_id': 1})
        self.assertEqual(result.status_code, 200)
        fixture = {'user_id': '1', 'username': 'alice', 'version': 1, 'scales': [], 'plans': [], 'multimodal': []}
        with patch.object(service, 'bridge', return_value=fixture):
            service.reconcile('1')
            self.assertIn('随对话删除的问询答复', service.context('1'))
            self.assertEqual(self.client.delete(root + '/threads/' + thread).status_code, 200)
            service.reconcile('1')
            self.assertNotIn('随对话删除的问询答复', service.context('1'))
        with store.transaction() as conn:
            self.assertEqual(store.one(conn, 'SELECT status, reply FROM daily_checkins WHERE id=1'), {'status': 'replied', 'reply': ''})

    def test_sync_deduplicates_and_source_deletion_invalidates(self):
        self.enable()
        fixture={'user_id':'1','username':'alice','version':1,'scales':[],'plans':[],'multimodal':[{'id':1,'kind':'text','text':'自己的原文','created_at':store.now(),'analysis':json.dumps({'hits':[{'text':'别人的案例'}]})}]}
        with patch.object(service,'bridge',return_value=fixture):service.reconcile('1');service.reconcile('1')
        rows=self.client.get('/steward/evidence').json()
        self.assertEqual(len(rows),1);self.assertNotIn('别人的案例',json.dumps(rows,ensure_ascii=False))
        fixture['version']=2;fixture['multimodal']=[]
        with patch.object(service,'bridge',return_value=fixture):service.reconcile('1')
        self.assertEqual(self.client.get('/steward/evidence').json(),[])

    def test_multimodal_history_includes_all_types_without_mixing_chat_or_scales(self):
        self.enable()
        with store.transaction() as c:
            for i,kind in enumerate(('text','audio','image')):
                service.put_evidence(c,'1','screening',kind,f'2026-11-{10+i}T08:00:00+00:00','本人筛查内容',{'kind':kind,'filename':kind+'.test','assessment':{'conclusion':'当次参考','analysisMode':'retrieval'}})
            service.put_evidence(c,'1','chat','chat',store.now(),'聊天不是筛查',{'kind':'text'})
            service.put_evidence(c,'1','screening','scale',store.now(),'量表记录',{'scale':'PHQ-9','score':7,'max_score':27})
        state=self.client.get('/steward').json()
        self.assertEqual([e['kind'] for e in state['multimodal_history']],['image','audio','text'])
        self.assertEqual(state['multimodal_history'][0]['filename'],'image.test')
        self.assertEqual(state['multimodal_history'][0]['conclusion'],'当次参考')
        self.assertEqual(state['multimodal_history'][0]['analysis_mode'],'retrieval')
        self.assertEqual(len(state['series']['PHQ-9']),1)
        eid=state['multimodal_history'][0]['id']
        self.assertEqual(self.client.get('/steward/evidence',params={'ids':eid}).json()[0]['body'],'本人筛查内容')
        self.user={'sub':'2','username':'bob','role':'user'}
        self.assertEqual(self.client.get('/steward').json()['multimodal_history'],[])
        self.assertEqual(self.client.get('/steward/evidence',params={'ids':eid}).json(),[])
        self.user={'sub':'1','username':'alice','role':'user'}
        self.client.put('/steward/settings',json={**store.DEFAULTS,'enabled':False})
        self.assertEqual(self.client.get('/steward').json()['multimodal_history'],[])

    def test_media_without_transcript_migrates_once_and_is_not_model_evidence(self):
        self.enable()
        fixture={'user_id':'1','username':'alice','version':5,'scales':[],'plans':[],
                 'multimodal':[{'id':1,'kind':'audio','text':None,'description':None,'filename':'test.wav','created_at':store.now(),'analysis':None},
                               {'id':2,'kind':'image','filename':'test.png','created_at':store.now(),'analysis':None}]}
        # Simulate an existing, fully synced account from before this migration.
        with store.transaction() as c:store.execute(c,"UPDATE steward_accounts SET sync_version=5 WHERE user_id='1'")
        with patch.object(service,'bridge',side_effect=[fixture,{'user_id':'1','username':'alice','version':5}]) as bridge:
            service.reconcile('1');service.reconcile('1')
            self.assertIsNone(bridge.call_args_list[0].kwargs['after'])
            self.assertEqual(bridge.call_args_list[1].kwargs['after'],5)
        data=self.client.get('/steward').json()
        self.assertEqual(len(data['multimodal_history']),2)
        self.assertTrue(all(x['metadata_only'] for x in data['multimodal_history']))
        with store.transaction() as c:ev=store.rows(c,"SELECT * FROM steward_evidence WHERE user_id='1'")
        self.assertEqual(service.select_evidence(ev,ev),[])
        self.assertNotIn('筛查记录（未附带文字）',service.context('1'))
        self.assertNotIn('test.wav',service.context('1'))
        with patch.object(service.llm_client,'chat') as model:
            service.refresh('1');model.assert_not_called()
        self.assertEqual(self.client.get('/steward').json()['snapshot']['source'],'insufficient')
        # Removing a raw media record removes its history entry on the next sync.
        fixture['version']=6;fixture['multimodal']=fixture['multimodal'][:1]
        with patch.object(service,'bridge',return_value=fixture):service.reconcile('1')
        self.assertEqual([x['kind'] for x in self.client.get('/steward').json()['multimodal_history']],['audio'])

    def test_media_filename_backfill_preserves_existing_analysis(self):
        self.enable()
        payload={'kind':'audio','assessment':{'conclusion':None,'level':None,'safetyStatus':None,'analysisMode':None}}
        with store.transaction() as c:
            eid=service.put_evidence(c,'1','screening','multimodal:1',store.now(),'本人的语音转写',payload)
        self.analyze(eid)
        with store.transaction() as c:
            service.put_evidence(c,'1','screening','multimodal:1',store.now(),'本人的语音转写',{**payload,'filename':'test.wav'})
        self.assertTrue(self.client.get('/steward').json()['snapshot'])
        with patch.object(service.llm_client,'chat') as model:
            service.refresh('1');model.assert_not_called()

    def test_legacy_graph_requires_confirmation_and_does_not_become_recent_state(self):
        self.enable(chat=True)
        from app.services import kg_service
        graph={'neo4j_connected':True,'links':[{'relation':'LIKES','target':'Interest:散步'},{'relation':'SHOWS_SYMPTOM','target':'Symptom:失眠'}]}
        with patch.object(kg_service,'get_subgraph',return_value=graph):service.import_legacy_graph('1','alice')
        result=self.client.get('/steward').json()
        self.assertEqual(len(result['memories']),1)
        self.assertEqual(result['memories'][0]['status'],'pending')
        self.assertNotIn('散步',service.context('1'))
        self.client.put('/steward/memories/'+result['memories'][0]['id'],json={'action':'confirm'})
        self.assertIn('喜欢散步',service.context('1'))
        with patch.object(service.llm_client,'chat') as model:service.refresh('1');model.assert_not_called()
        self.assertEqual(self.client.get('/steward').json()['snapshot']['source'],'insufficient')

    def test_stream_rejects_truncation_and_silent_eof(self):
        from unittest.mock import MagicMock
        for lines in (["data: {\"choices\":[{\"delta\":{\"content\":\"半句\"}}]}"],
                      ["data: {\"choices\":[{\"delta\":{\"content\":\"半句\"},\"finish_reason\":\"length\"}]}","data: [DONE]"]):
            client=MagicMock();response=MagicMock()
            client.__enter__.return_value.stream.return_value.__enter__.return_value=response
            response.iter_lines.return_value=iter(lines)
            with patch.object(service.llm_client,'mock_mode',return_value=False),patch.object(service.llm_client.httpx,'Client',return_value=client):
                with self.assertRaises(RuntimeError):list(service.llm_client.stream_chat_messages([]))

    def test_chat_volume_cannot_displace_screening_evidence(self):
        chats=[{'id':str(i),'source':'chat','body':'日常聊天','payload':'{}'} for i in range(100)]
        scales=[{'id':'scale','source':'screening','body':'量表结果','payload':'{"scale":"PHQ-9"}'}, {'id':'media','source':'screening','body':'多模态近况','payload':'{}'}]
        chosen=service.select_evidence(chats+scales,chats+scales)
        self.assertIn('scale',[e['id'] for e in chosen]);self.assertIn('media',[e['id'] for e in chosen])
        self.assertLessEqual(len(chosen),65)

    def test_graph_distinguishes_evidence_memory_observation_and_suggestion(self):
        self.enable();eid=self.seed();self.seed(key='b',at='2026-01-01T00:00:00+00:00');self.analyze(eid)
        with patch('app.core.neo4j.neo4j_health',return_value=False):
            graph=self.client.get('/steward/graph').json()
        self.assertTrue({'Evidence','Memory','Observation','Suggestion'} <= {n['label'] for n in graph['nodes']})
        ids={n['id'] for n in graph['nodes']}
        self.assertTrue(all(e['source'] in ids and e['target'] in ids for e in graph['links']))

    def test_disabled_account_retries_graph_cleanup_when_graph_was_offline(self):
        with patch.object(service,'project_graph',return_value=False):service.cleanup_user('1')
        with store.transaction() as c:
            a=store.one(c,'SELECT * FROM steward_accounts WHERE user_id=\'1\'')
        self.assertEqual(a['dirty'],1)
        with patch.object(service,'project_graph',return_value=True):service.cleanup_user('1')
        with store.transaction() as c:
            a=store.one(c,'SELECT * FROM steward_accounts WHERE user_id=\'1\'')
        self.assertEqual(a['dirty'],0)

    def test_canonical_risk_outage_never_falls_back_to_an_independent_grade(self):
        with patch.object(service,'bridge',side_effect=RuntimeError('offline')):
            self.assertEqual(service.current_risk('1'),{'level':'unknown','available':False})

    def test_risk_worker_requires_explicit_additional_consent(self):
        from app.services import risk_analysis
        self.enable()
        with patch.object(risk_analysis,'bridge',return_value={'saved':True}),patch.object(risk_analysis.llm_client,'chat') as model:
            risk_analysis.process_user('1');model.assert_not_called()

    def test_risk_worker_uses_existing_model_and_publishes_only_structured_findings(self):
        from app.services import risk_analysis
        self.enable(risk_ai=True)
        published=[];consent={}
        def bridge(path,**kwargs):
            if path=='risk-consent':consent.update(kwargs['body']);return {'saved':True}
            if path=='risk-context':return {'revision':consent['revision'],'units':[{'id':'m:1:part:0','source_id':'m:1','source_hash':'h','at':store.now(),'text':'这周安排变化了'}]}
            if path=='risk-extraction':published.append(kwargs['body']);return {'saved':True}
        output={'findings':[{'feature':'duration','quote':'这周','certainty':'explicit','subject':'self'}]}
        with patch.object(risk_analysis,'bridge',side_effect=bridge),patch.object(risk_analysis.llm_client,'chat',return_value=json.dumps(output)) as model:
            risk_analysis.process_user('1')
            self.assertTrue(model.call_args.kwargs['strict'])
        self.assertEqual(published[0]['status'],'done');self.assertEqual(published[0]['findings'],output['findings'])
        self.assertNotIn('level',published[0]);self.assertEqual(published[0]['revision'],consent['revision'])

    def test_risk_worker_clear_during_model_request_cannot_publish(self):
        from app.services import risk_analysis
        self.enable(risk_ai=True);consent={};published=[]
        def bridge(path,**kwargs):
            if path=='risk-consent':consent.update(kwargs['body']);return {'saved':True}
            if path=='risk-context':return {'revision':consent['revision'],'units':[{'id':'m:1:part:0','source_id':'m:1','source_hash':'h','at':store.now(),'text':'合成内容'}]}
            if path=='risk-extraction':published.append(kwargs['body'])
        def model(*args,**kwargs):
            clear(store.account(self.user));return '{"findings":[]}'
        with patch.object(risk_analysis,'bridge',side_effect=bridge),patch.object(risk_analysis.llm_client,'chat',side_effect=model):risk_analysis.process_user('1')
        self.assertEqual(published,[]);self.assertFalse(consent['enabled'])

    def test_risk_worker_invalid_model_output_reports_failure_instead_of_empty_success(self):
        from app.services import risk_analysis
        self.enable(risk_ai=True);consent={};published=[]
        def bridge(path,**kwargs):
            if path=='risk-consent':consent.update(kwargs['body']);return {'saved':True}
            if path=='risk-context':return {'revision':consent['revision'],'units':[{'id':'m:1:part:0','source_id':'m:1','source_hash':'h','at':store.now(),'text':'合成内容'}]}
            if path=='risk-extraction':published.append(kwargs['body'])
        with patch.object(risk_analysis,'bridge',side_effect=bridge),patch.object(risk_analysis.llm_client,'chat',return_value='unfinished json'):risk_analysis.process_user('1')
        self.assertEqual(published[0]['status'],'failed')


if __name__=='__main__':unittest.main()

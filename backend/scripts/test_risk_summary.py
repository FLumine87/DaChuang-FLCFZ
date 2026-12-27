"""Unified-risk regression suite: temporary databases, synthetic input, no model/network."""
import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from datetime import datetime,timedelta,timezone
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.config import settings
from app.core.exceptions import HttpError
from app.db import database as db
from app.services import risk_queue, risk_summary as risk, screening_assessment as rules


class RiskTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.previous=settings.DATABASE_URL
        settings.DATABASE_URL='sqlite:///'+str(Path(self.tmp.name)/'risk.db')
        db._local_conn=None;db.init_db_sync()
        self.uid=db.execute("INSERT INTO users(username,password_hash,name,role) VALUES ('risk_alice','x','合成用户','user')")
        self.other=db.execute("INSERT INTO users(username,password_hash,name,role) VALUES ('risk_bob','x','另一合成用户','user')")
        self.case='CASE-RISK-TEST'
        db.execute("INSERT INTO cases(case_id,user_id,name) VALUES (?,?,'合成档案')",(self.case,self.uid))
        self.now=datetime.now(risk.CHINA).replace(hour=10,minute=0,second=0,microsecond=0)
        self.number=0

    async def asyncTearDown(self):
        db._local_conn.close();db._local_conn=None;settings.DATABASE_URL=self.previous;self.tmp.cleanup()

    def scale(self,code='PHQ-9',score=0,days=0,item9=None,version=None):
        count,maximum=rules.SPECS[code];values={str(i):0 for i in range(1,count+1)}
        left=score
        for i in range(1,count+1):values[str(i)]=min(maximum,left);left-=values[str(i)]
        if item9 is not None:values['9']=item9
        meta={'questionnaireVersion':version or rules.QUESTIONNAIRE_VERSION,'answerEncoding':'option-index'}
        q=db.query_one('SELECT id FROM questionnaires WHERE code=?',(code,))
        qid=q['id'] if q else db.execute('INSERT INTO questionnaires(code,name,max_score) VALUES (?,?,?)',(code,code,count*maximum))
        self.number+=1
        at=(self.now-timedelta(days=days)).isoformat()
        sid=db.execute("INSERT INTO screenings(screening_id,user_id,name,questionnaire_id,score,max_score,answers,status,alert_level,screening_date,created_at) VALUES (?,?,'合成筛查',?,?,?,?, 'completed','red',?,?)",
                       (f'SCR-TEST-{self.number}',self.uid,qid,score,count*maximum,json.dumps({'values':values,'_meta':meta}),at,at))
        return f'scale:{sid}',sid

    def media(self,text='',days=0,kind='text',assessment=None,uid=None):
        at=(self.now-timedelta(days=days)).astimezone(timezone.utc).isoformat()
        sid=db.execute('INSERT INTO screening_supplements(user_id,kind,text,analysis,created_at) VALUES (?,?,?,?,?)',
                       (uid or self.uid,kind,text,json.dumps({'assessment':assessment or {}}),at))
        return f'multimodal:{sid}',sid

    async def state(self):return await risk.summary(self.uid,now=self.now)

    async def grant(self,enabled=True,sequence=1,version='test-model-v1',history=True):
        return await risk.set_consent(self.uid,{'enabled':enabled,'history':history,'since_at':self.now.isoformat(),
             'revision':str(sequence),'sequence':sequence,'extractor_version':version})

    async def complete(self,unit,findings=None,version='test-model-v1',revision='1',status='done'):
        return await risk.save_extraction(self.uid,{**unit,'extractor_version':version,'revision':revision,
                                                   'findings':findings or [],'status':status})

    async def test_empty_and_media_metadata_are_unknown(self):
        self.assertEqual((await self.state())['level'],'unknown')
        self.media(kind='image');s=await self.state()
        self.assertEqual(s['level'],'unknown');self.assertEqual(s['coverage']['multimodal'],1)

    async def test_latest_per_scale_and_independent_dimensions(self):
        self.scale(score=22,days=10);self.scale(score=0,days=1);self.scale('GAD-7',score=7,days=2)
        s=await self.state();self.assertEqual(s['level'],'yellow')
        phq=s['dimensions'][0];self.assertEqual(phq['score'],0);self.assertEqual(phq['trend']['delta'],-22)
        self.assertNotIn('red',[d['level'] for d in s['dimensions']])

    async def test_pss_does_not_create_a_yellow_overall_grade(self):
        self.scale('PSS-10',score=40)
        s=await self.state();self.assertEqual(s['level'],'green')
        stress = next(item for item in s['dimensions'] if item['code'] == 'PSS-10')
        self.assertIsNotNone(stress['score'])
        self.assertEqual(stress['level'], 'unknown')

    async def test_incompatible_scale_is_not_guessed(self):
        _,sid=self.scale('PSS-10');db.execute('UPDATE screenings SET answers=? WHERE id=?',('{}',sid))
        s=await self.state();self.assertEqual(s['level'],'unknown');self.assertEqual(s['coverage']['incompatible'],1)

    async def test_retained_old_alert_colours_do_not_determine_current_grade(self):
        self.scale(score=0)  # The stored historical colour is deliberately red.
        state = await self.state()
        self.assertEqual(state['level'], 'green')
        self.assertEqual(state['label'], '正常')
        self.assertEqual(state['decisions'][0]['missing'], [])

    async def test_retrieval_similarity_cannot_prove_low_or_high_risk(self):
        self.media(kind='image',assessment={'analysisMode':'retrieval','level':'green','conclusion':'参考积极'})
        self.assertEqual((await self.state())['level'],'unknown')
        self.media(kind='audio',assessment={'analysisMode':'retrieval','level':'red'})
        self.assertEqual((await self.state())['level'],'unknown')
        self.media(kind='text',assessment={'analysisMode':'retrieval','level':'yellow'})
        self.assertEqual((await self.state())['level'],'green')

    async def test_duplicate_media_does_not_meet_minimum_assessment_count(self):
        for day in (0, 1, 2):
            self.media('开心', days=day)
        s = await self.state()
        self.assertEqual(s['coverage']['independent_multimodal'], 1)
        self.assertEqual(s['level'], 'unknown')

    async def test_retrieval_safety_is_not_lost(self):
        self.media(kind='audio',assessment={'analysisMode':'retrieval','level':'red','safetyStatus':'needs_review'})
        s=await self.state();self.assertEqual(s['level'],'unknown');self.assertEqual(s['safety']['status'],'needs_review')

    async def test_safety_not_overridden_by_low_new_score_or_ordinary_alert_resolution(self):
        self.scale(score=0,item9=1,days=4);self.scale(score=0,days=0)
        db.execute("INSERT INTO alerts(alert_id,user_id,name,level,status) VALUES ('ALT-TEST',?,'测试','orange','resolved')",(self.uid,))
        s=await self.state();self.assertEqual(s['level'],'yellow');self.assertEqual(len(s['safety']['flags']),1)
        flag=s['safety']['flags'][0]
        await risk.review(self.uid,{'item_id':flag['id'],'source_hash':flag['source_hash'],'action':'resolve_safety','note':'合成复核：确认需解除该条历史提示'},999)
        self.assertEqual((await self.state())['safety']['status'],'not_identified')

    async def test_direct_current_safety_is_distinct_from_old_unresolved_prompt(self):
        self.media('我现在想伤害自己',days=1)
        current = await self.state()
        self.assertEqual(current['level'], 'unknown')
        self.assertTrue(current['safety']['urgent'])
        s=await risk.summary(self.uid,now=self.now+timedelta(days=31))
        self.assertEqual(s['level'],'unknown');self.assertEqual(s['safety']['status'],'needs_review')
        self.assertFalse(s['safety']['flags'][0]['recent'])

    async def test_negation_quotation_and_other_people_do_not_trigger_personal_safety(self):
        for text in ('我没有想死','朋友说想死','电影里想死','“想死”只是引用的例子'):
            self.media(text)
        self.assertEqual((await self.state())['safety']['status'],'not_identified')

    async def test_distinct_negative_dates_and_positive_records_cannot_cancel_them(self):
        for _ in range(5):self.media('我有些难过',days=0)
        self.assertEqual((await self.state())['level'],'yellow')
        self.media('我很难过',days=1);self.media('我很难过',days=2);self.media('我很开心',days=0)
        self.assertEqual((await self.state())['level'],'yellow')

    async def test_all_modalities_own_text_and_functional_impact(self):
        self.media('严重影响工作，我很焦虑',kind='audio')
        self.assertEqual((await self.state())['level'], 'unknown')
        self.media(kind='audio', assessment={'followupAnswers': {'confirmedTranscript': '我很焦虑，严重影响工作'}})
        s=await self.state();self.assertEqual(s['level'],'yellow')
        self.assertTrue(any('生活影响' in x['text'] for x in s['reasons']))

    async def test_owner_isolation_and_cross_user_review_rejection(self):
        self.media('我现在想伤害自己',uid=self.other)
        self.assertEqual((await self.state())['level'],'unknown')
        other=await risk.summary(self.other,now=self.now);flag=other['safety']['flags'][0]
        with self.assertRaises(HttpError):await risk.review(self.uid,{'item_id':flag['id'],'source_hash':flag['source_hash'],'action':'resolve_safety','note':'不能跨账号复核'},999)

    async def test_personal_and_admin_endpoints_share_identical_data_version(self):
        from app.router import dispatch
        self.scale(score=7)
        with patch('app.core.auth.decode_access_token',return_value={'sub':str(self.uid),'role':'user'}):
            status,personal=await dispatch('GET','/api/personal/risk-summary',headers={'Authorization':'Bearer test'})
            self.assertEqual(status,200)
            denied,_=await dispatch('POST',f'/api/admin/cases/{self.case}/risk-reviews',body=b'{}',headers={'Authorization':'Bearer test'})
            self.assertEqual(denied,403)
        with patch('app.core.auth.decode_access_token',return_value={'sub':'999','role':'admin'}):
            status,admin=await dispatch('GET',f'/api/admin/cases/{self.case}/risk-summary',headers={'Authorization':'Bearer test'})
            self.assertEqual(status,200)
        self.assertEqual(personal['data']['level'],admin['data']['level'])
        self.assertEqual(personal['data']['data_version'],admin['data']['data_version'])

    async def test_ambiguous_case_cannot_merge_an_account(self):
        db.execute("INSERT INTO cases(case_id,user_id,name) VALUES ('CASE-DUP',?,'重复档案')",(self.uid,))
        with self.assertRaises(HttpError):await risk.case_user(self.case)

    async def test_ai_permission_required_and_late_output_rejected(self):
        self.media('这是一条合成原文')
        self.assertEqual((await risk.extraction_context(self.uid,'test-model-v1'))['units'],[])
        await self.grant();unit=(await risk.extraction_context(self.uid,'test-model-v1'))['units'][0]
        await self.grant(False,sequence=2)
        with self.assertRaises(HttpError):await self.complete(unit)
        # A stale grant cannot resurrect a more recent withdrawal.
        await self.grant(True,sequence=1)
        self.assertEqual((await risk.extraction_context(self.uid,'test-model-v1'))['units'],[])

    async def test_ai_quotes_are_grounded_and_never_set_a_grade(self):
        text='课程安排改变后，我难以适应。';self.media(text);await self.grant()
        unit=(await risk.extraction_context(self.uid,'test-model-v1'))['units'][0]
        await self.complete(unit,[{'feature':'functional_impact','quote':text,'certainty':'uncertain','subject':'self','level':'red'},
                                  {'feature':'safety','quote':'不存在的句子','certainty':'explicit','subject':'self'}])
        s=await self.state();self.assertEqual(s['level'],'unknown');self.assertEqual(len(s['ai']['findings']),1)
        self.assertNotIn('level',s['ai']['findings'][0])
        item=s['ai']['findings'][0]
        await risk.review(self.uid,{'item_id':item['id'],'source_hash':item['source_hash'],'action':'confirm_finding','note':'合成人工确认生活影响线索'},999)
        confirmed = await self.state()
        self.assertEqual(confirmed['level'], 'unknown')
        self.assertEqual(confirmed['ai']['findings'][0]['status'], 'confirm_finding')

    async def test_source_edit_delete_and_prompt_version_invalidate_ai(self):
        _,sid=self.media('最初的合成原文');await self.grant()
        unit=(await risk.extraction_context(self.uid,'test-model-v1'))['units'][0]
        db.execute('UPDATE screening_supplements SET text=? WHERE id=?',('更正后的原文',sid))
        with self.assertRaises(HttpError):await self.complete(unit)
        fresh=(await risk.extraction_context(self.uid,'test-model-v1'))['units'][0];await self.complete(fresh)
        self.assertEqual((await self.state())['ai']['status'],'ready')
        await self.grant(sequence=2,version='new-model')
        self.assertEqual((await self.state())['ai']['status'],'pending')
        db.execute('DELETE FROM screening_supplements WHERE id=?',(sid,))
        self.assertEqual((await self.state())['coverage']['records'],0)

    async def test_history_permission_and_retry_preserve_rule_results(self):
        self.media('我很焦虑',days=1);await self.grant(history=False)
        self.assertEqual((await risk.extraction_context(self.uid,'test-model-v1'))['units'],[])
        self.media('我有点难过');ctx=await risk.extraction_context(self.uid,'test-model-v1')
        await self.complete(ctx['units'][0],status='failed')
        s=await self.state();self.assertEqual(s['ai']['status'],'failed');self.assertEqual(s['level'],'yellow')
        self.assertEqual((await risk.extraction_context(self.uid,'test-model-v1'))['units'],[])

    async def test_full_ledger_and_long_original_are_not_silently_truncated(self):
        for i in range(70):self.media(f'合成日常记录 {i}')
        self.media('长原文。'*1800)
        await self.grant()
        completed=0
        while True:
            ctx=await risk.extraction_context(self.uid,'test-model-v1')
            if not ctx['units']:break
            for unit in ctx['units']:await self.complete(unit);completed+=1
        s=await self.state()
        self.assertEqual(s['coverage']['records'],71);self.assertEqual(s['ai']['completed'],completed)
        self.assertGreater(completed,71);self.assertEqual(s['ai']['status'],'ready')

    async def test_population_counts_people_not_events(self):
        self.media('我有些难过');self.media('我有些难过')
        self.media(kind='image',uid=self.other)
        s=await risk.population();self.assertEqual(s['people'],2)
        self.assertEqual(s['distribution']['yellow'],1);self.assertEqual(s['distribution']['unknown'],1)

    async def test_stale_consent_and_shanghai_window_expiration(self):
        self.scale(score=7,days=29);self.media('合成原文');await self.grant()
        db.execute('UPDATE risk_ai_consent SET updated_at=0 WHERE user_id=?',(self.uid,))
        self.assertEqual((await risk.extraction_context(self.uid,'test-model-v1'))['units'],[])
        s=await self.state();self.assertEqual(s['ai']['status'],'paused')
        tomorrow=await risk.summary(self.uid,now=self.now+timedelta(days=1))
        self.assertEqual(tomorrow['level'],'unknown')

    async def test_workbench_and_case_list_use_current_grade_instead_of_latest_record_colour(self):
        from app.services import agent_workspace,case_service
        from app.handlers.admin import _admin_case_dict
        _,sid=self.scale(score=0)
        self.media('我近期没有情绪低落')
        case=db.query_one('SELECT * FROM cases WHERE case_id=?',(self.case,))
        personal=await self.state()
        item=await _admin_case_dict(case,[])
        self.assertEqual(item['alertLevel'],personal['level'])
        subjects=await agent_workspace.current_subjects([{'user_id':self.uid,'subject':f'case:{case["id"]}','linked':True,'alert_level':'red'}],'live')
        self.assertEqual(subjects[0]['alert_level'],'green')
        filtered=await case_service.get_cases(alert_level='green')
        self.assertEqual(filtered['total'],1)

    async def test_unsigned_risk_context_and_extraction_rejected(self):
        from app.router import dispatch
        for method,path in [('GET','risk-context'),('GET','risk-summary'),('POST','risk-consent'),('POST','risk-extraction')]:
            status,_=await dispatch(method,'/api/internal/steward/'+path,query_string=f'user_id={self.uid}',body=b'{}')
            self.assertEqual(status,403)

    async def test_linked_safety_is_not_counted_twice_and_filename_edits_do_not_reopen_it(self):
        _,sid=self.scale(item9=1)
        code=db.query_one('SELECT screening_id FROM screenings WHERE id=?',(sid,))['screening_id']
        _,media=self.media(kind='audio',assessment={'safetyStatus':'needs_review','screeningId':code})
        current=await self.state();self.assertEqual(len(current['safety']['flags']),1)
        flag=current['safety']['flags'][0]
        await risk.review(self.uid,{'item_id':flag['id'],'source_hash':flag['source_hash'],'action':'resolve_safety','note':'合成：已核实关联量表提示'},999)
        db.execute('UPDATE screening_supplements SET filename=? WHERE id=?',('new-name.wav',media))
        self.assertEqual((await self.state())['safety']['status'],'not_identified')

    async def test_safety_after_six_thousand_characters_is_not_skipped(self):
        self.media('普通的合成文字。'*1000+'我现在想伤害自己')
        self.assertTrue((await self.state())['safety']['urgent'])

    async def test_severe_lone_scale_and_wrong_domain_stay_yellow(self):
        self.scale(score=20)
        severe = await self.state()
        self.assertEqual(severe['level'], 'yellow')
        self.assertEqual(severe['decisions'][0]['scale']['severity'], '重度症状')
        self.scale('GAD-7', score=17)
        for day, detail in enumerate(('入睡困难', '早醒', '夜间醒来')):
            self.media(f'我持续两周{detail}，严重影响学习', days=day)
        result = await self.state()
        self.assertEqual(result['level'], 'yellow')
        self.assertEqual(result['decisions'][1]['qualifying_days'], 0)
        self.assertEqual(result['decisions'][2]['qualifying_days'], 3)

    async def test_beijing_window_and_incomplete_new_scale(self):
        oldest = risk.risk_policy.WINDOW_DAYS - 1
        self.scale('GAD-7', score=13, days=oldest)
        _, incomplete = self.scale('GAD-7', score=0)
        db.execute('UPDATE screenings SET answers=? WHERE id=?', ('{}', incomplete))
        self.media('我持续一周反复担忧课程', days=oldest)
        self.media('我几乎每天感到焦虑', days=0)
        self.assertEqual((await self.state())['level'], 'orange')
        tomorrow = self.now.replace(hour=0) + timedelta(days=1)
        expired = await risk.summary(self.uid, now=tomorrow.astimezone(timezone.utc))
        self.assertEqual(expired['level'], 'yellow')
        self.assertIsNone(expired['decisions'][1]['scale'])

    async def test_source_duplicates_and_same_day_submissions_cannot_escalate(self):
        self.scale('GAD-7', score=17)
        self.media('我持续两周反复担忧', days=2)
        self.media('我持续两周反复担忧！', days=1)
        self.media(kind='audio', assessment={'followupAnswers': {'confirmedTranscript': '我持续两周反复担忧。'}})
        self.media('我最近每天焦虑', days=2)
        self.assertEqual((await self.state())['decisions'][1]['qualifying_days'], 1)
        self.media('我几乎每天紧张', days=1)
        self.assertEqual((await self.state())['level'], 'orange')
        self.media('我的同学最近持续三周焦虑，严重影响学习')
        self.media('我最近焦虑，离买书还有两周')
        self.media('我最近两周偶尔焦虑')
        self.assertEqual((await self.state())['decisions'][1]['qualifying_days'], 2)

    async def test_corrected_transcript_links_prior_text_and_duplicate_audio(self):
        self.scale('GAD-7', score=13)
        statement = '我持续两周反复担忧课程'
        self.media(statement, days=3)
        for day, content in ((2, '我持续两周很焦虑'), (1, statement)):
            _, sid = self.media(kind='audio', days=day, assessment={'followupAnswers': {'confirmedTranscript': content}})
            db.execute("UPDATE screening_supplements SET url='/uploads/same-recording' WHERE id=?", (sid,))
        checked = await self.state()
        self.assertEqual(checked['decisions'][1]['qualifying_days'], 1)
        self.assertEqual(checked['level'], 'yellow')

    async def test_reuploaded_photo_only_contributes_one_source_when_user_answers(self):
        self.scale('ISI', score=22)
        answers = {'followupAnswers': {'symptomDomain': 'ISI', 'symptomStatus': 'present', 'duration': 'two_weeks_or_more'}}
        for i in range(2):
            _, sid = self.media(kind='image', days=i, assessment=answers)
            url = f'/uploads/photo-{i}'
            db.execute('UPDATE screening_supplements SET url=? WHERE id=?', (url, sid))
            db.execute('INSERT INTO risk_media_fingerprints(user_id,file_path,digest) VALUES(?,?,?)', (self.uid, url, 'same-content'))
        result = await self.state()
        self.assertEqual(result['decisions'][2]['qualifying_days'], 1)
        self.assertEqual(result['level'], 'yellow')

    async def test_queue_updates_in_place_and_retains_history_when_deleted(self):
        from app.core.auth import RequestContext
        from app.services.notifications import list_notices
        from app.services.screening_service import delete_supplement
        staff = db.query_one("SELECT id FROM users WHERE role='admin' AND is_active=1 ORDER BY id LIMIT 1")['id']
        db.execute('UPDATE cases SET counselor_id=? WHERE case_id=?', (staff, self.case))
        inbox = RequestContext('GET', '/api/notifications'); inbox.user = {'sub': str(staff), 'role': 'admin'}
        self.scale('GAD-7', score=13)
        self.media('我持续一周反复担忧课程', days=2)
        first, _ = self.media('我几乎每天都焦虑，很难放松', days=1)
        self.assertEqual((await self.state())['level'], 'orange')
        with patch.object(settings, 'RISK_ROUTINE_ALERTS_ENABLED', False):
            self.assertIsNone(await risk_queue.refresh(self.uid, source_id=first, now=self.now))
        with patch.object(settings, 'RISK_ROUTINE_ALERTS_ENABLED', True):
            results = await asyncio.gather(*(risk_queue.refresh(self.uid, source_id=first, now=self.now) for _ in range(4)))
            alert_id = results[0]
            self.assertIsNotNone(alert_id)
            self.assertEqual(results, [alert_id] * 4)
            self.assertEqual([item['path'] for item in (await list_notices(inbox))['items']], [f'/admin/alerts?alert={alert_id}'])
            self.scale('GAD-7', score=17, days=0)
            scale = db.query_one('SELECT MAX(id) AS id FROM screenings')['id']
            # The more recent complete result on this day supersedes the earlier one.
            db.execute('UPDATE screenings SET screening_date=? WHERE id=?', ((self.now + timedelta(minutes=1)).isoformat(), scale))
            third, sid = self.media('我持续两周难以控制担忧，严重影响学习')
            red = await self.state()
            self.assertEqual(red['level'], 'red')
            self.assertEqual(await risk_queue.refresh(self.uid, source_id=third, now=self.now), alert_id)
            self.assertEqual(db.query_one('SELECT COUNT(*) AS n FROM risk_review_tasks')['n'], 1)
            self.assertEqual((await list_notices(inbox))['unread'], 1)
            self.assertEqual(db.query_one('SELECT level FROM alerts WHERE alert_id=?', (alert_id,))['level'], 'red')
            with patch('app.engines.get_hashing_engine'):
                await delete_supplement(sid, user_id=self.uid)
            self.assertEqual((await self.state())['level'], 'orange')
            live = db.query_one(f'SELECT {risk_queue.CURRENT_LEVEL} AS level FROM alerts a '
                                'JOIN risk_review_tasks t ON t.alert_id=a.alert_id WHERE a.alert_id=?', (alert_id,))
            self.assertEqual(live['level'], 'orange')
            with patch('app.engines.get_hashing_engine'):
                await delete_supplement(int(first.split(':')[1]), user_id=self.uid)
            self.assertEqual((await self.state())['level'], 'yellow')
            retained = db.query_one('SELECT current FROM risk_review_tasks WHERE alert_id=?', (alert_id,))
            self.assertEqual(retained['current'], 0)
            self.assertEqual((await list_notices(inbox))['unread'], 0)

    async def test_safety_queue_is_independent_and_resolved_once(self):
        from app.services.alert_service import update_alert
        admin = db.query_one("SELECT id FROM users WHERE role='admin' ORDER BY id LIMIT 1")['id']
        self.scale(item9=1)
        prior, _ = self.media('我以前有自杀想法，目前没有这种想法。')
        direct, _ = self.media('我此刻有自伤念头，需要帮助。')
        self.assertEqual((await self.state())['level'], 'yellow')
        urgent = await risk_queue.refresh(self.uid, source_id=direct, now=self.now)
        self.assertIsNotNone(urgent)
        self.assertEqual(await risk_queue.refresh(self.uid, source_id=direct, now=self.now), urgent)
        self.assertNotEqual(await risk_queue.refresh(self.uid, source_id=prior, now=self.now), urgent)
        queue = db.query('SELECT a.id,a.alert_id,a.level,t.track FROM alerts a JOIN risk_review_tasks t ON a.alert_id=t.alert_id')
        self.assertEqual(len(queue), 3)
        self.assertTrue(all(row['track'] == 'safety' for row in queue))
        urgent_task = next(row for row in queue if row['alert_id'] == urgent)
        self.assertEqual(urgent_task['level'], 'red')
        await update_alert(urgent_task['id'], {'status': 'processing'}, admin)
        for _ in range(2):
            await update_alert(urgent_task['id'], {'status': 'resolved', 'follow_up_notes': '合成测试已核实'}, admin)
        self.assertFalse((await self.state())['safety']['urgent'])
        self.assertIsNone(await risk_queue.refresh(self.uid, source_id=direct, now=self.now))
        self.assertEqual(db.query_one("SELECT COUNT(*) AS n FROM alert_events WHERE alert_id=? AND to_status='resolved'", (urgent_task['id'],))['n'], 1)

    async def test_compatible_saved_item_nine_needs_review_even_if_whole_scale_is_incomplete(self):
        _, sid = self.scale()
        db.execute('UPDATE screenings SET answers=? WHERE id=?', (json.dumps({'9': 1}), sid))
        state = await self.state()
        self.assertEqual(state['level'], 'unknown')
        self.assertEqual(state['coverage']['incompatible'], 1)
        self.assertEqual(state['safety']['flags'][0]['kind'], 'scale')
        self.assertFalse(state['safety']['urgent'])

    async def test_migration_reuses_safety_review_recorded_under_old_rule(self):
        src, _ = self.scale(item9=1)
        ledger = next(item for item in await risk.sources(self.uid) if item['id'] == src)
        old_hash = ledger['legacy_safety_hash']
        old_id = 'safety:' + risk.digest([src, old_hash, 'scale'])[:24]
        db.execute('INSERT INTO risk_reviews(user_id,item_id,source_hash,action,note,actor_id,created_at) VALUES (?,?,?,?,?,?,?)',
                   (self.uid, old_id, old_hash, 'resolve_safety', '旧版复核已完成', 1, self.now.isoformat()))
        self.assertEqual((await self.state())['safety']['flags'][0]['status'], 'resolved')
        self.assertIsNone(await risk_queue.refresh(self.uid, source_id=src, now=self.now))


if __name__=='__main__':unittest.main()

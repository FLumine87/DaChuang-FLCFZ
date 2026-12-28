import json
import sqlite3
import unittest
from urllib.parse import quote
from unittest.mock import patch

from app.core.security import create_access_token
from app.db import database as db
from app.router import dispatch
from app.services import risk_summary


class NotificationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        conn = sqlite3.connect(':memory:', check_same_thread=False)
        conn.row_factory = sqlite3.Row
        self.addCleanup(conn.close)
        self.enterContext(patch.object(db, '_local_conn', conn))
        db.init_db_sync()
        self.staff = self.user('notice-staff', 'admin')
        self.second_staff = self.user('notice-staff-two', 'admin')
        self.student = self.user('notice-student', 'user')
        self.other = self.user('notice-other', 'user')
        self.questionnaire = db.query_one("SELECT id FROM questionnaires WHERE code='PHQ-9'")["id"]

    def user(self, name, role):
        return db.execute('INSERT INTO users(username,password_hash,name,role) VALUES (?,?,?,?)',
                          (name, 'unused', name, role))

    def alert(self, code, assignee=None, level='orange', counselor=None):
        screening = db.execute("INSERT INTO screenings(screening_id,user_id,name,status,questionnaire_id,counselor_id) VALUES (?,?,'私密姓名','completed',?,?)",
                               ('SCR-' + code, self.student, self.questionnaire, counselor))
        db.execute("INSERT INTO alerts(alert_id,screening_id,name,level,status,assignee_id,description) VALUES (?,?,'私密姓名',?,'pending',?,'私密描述')",
                   (code, screening, level, assignee))

    async def call(self, method, path, uid, payload=None, query=''):
        role = db.query_one('SELECT role FROM users WHERE id=?', (uid,))['role']
        token = create_access_token({'sub': str(uid), 'role': role})
        return await dispatch(method, path, query, json.dumps(payload or {}).encode(),
                              {'Authorization': 'Bearer ' + token})

    async def inbox(self, uid):
        code, response = await self.call('GET', '/api/notifications', uid)
        self.assertEqual(code, 200, response)
        return response['data']

    async def read(self, uid, notice_id):
        return (await self.call('PUT', '/api/notifications/' + quote(notice_id, safe='') + '/read', uid))[0]

    async def test_unassigned_alerts_are_shared_but_assigned_alerts_are_private(self):
        self.alert('ALT-SHARED')
        self.alert('ALT-OWNER', assignee=self.staff)
        self.alert('ALT-YELLOW', level='yellow')
        self.alert('ALT-COUNSELOR', counselor=self.staff)
        first = await self.inbox(self.staff)
        self.assertEqual({item['path'] for item in first['items']}, {
            '/admin/alerts?alert=ALT-SHARED', '/admin/alerts?alert=ALT-OWNER', '/admin/alerts?alert=ALT-COUNSELOR',
        })
        self.assertEqual(first['unread'], 3)
        self.assertNotIn('私密', str(first))
        self.assertEqual((await self.inbox(self.student))['unread'], 0)
        self.assertEqual(await self.read(self.second_staff, 'pending-alert:ALT-OWNER'), 404)
        self.assertEqual(await self.read(self.staff, 'pending-alert:ALT-SHARED'), 200)
        self.assertEqual((await self.inbox(self.staff))['unread'], 2)
        self.assertEqual((await self.inbox(self.second_staff))['unread'], 1)
        self.assertEqual((await self.call('PUT', '/api/admin/alerts/ALT-SHARED', self.staff,
                                          {'status': 'processing'}))[0], 200)
        self.assertEqual((await self.inbox(self.second_staff))['items'], [])

    async def test_a_unique_case_owner_receives_unassigned_alerts(self):
        db.execute("INSERT INTO cases(case_id,user_id,name,counselor_id) VALUES ('CASE-NOTICE',?,'私密姓名',?)",
                   (self.student, self.staff))
        self.alert('ALT-CASE')
        self.assertEqual((await self.inbox(self.staff))['unread'], 1)
        self.assertEqual((await self.inbox(self.second_staff))['unread'], 0)

    async def test_only_staff_completion_notifies_the_screening_owner(self):
        self.alert('ALT-STAFF')
        self.alert('ALT-SELF')
        for status in ('tracking', 'resolved'):
            code, response = await self.call('PUT', '/api/personal/warnings/ALT-SELF', self.student, {'status': status})
            self.assertEqual(code, 200, response)
        self.assertEqual((await self.inbox(self.student))['items'], [])
        for payload in ({'status': 'processing'}, {'status': 'resolved', 'follow_up_notes': '内部处置记录'}):
            code, response = await self.call('PUT', '/api/admin/alerts/ALT-STAFF', self.staff, payload)
            self.assertEqual(code, 200, response)
        personal = await self.inbox(self.student)
        self.assertEqual(personal['unread'], 1)
        self.assertEqual(personal['items'][0]['path'], '/personal/alerts?alert=ALT-STAFF')
        self.assertNotIn('内部处置记录', str(personal))
        self.assertEqual(await self.read(self.other, personal['items'][0]['id']), 404)
        self.assertEqual(await self.read(self.student, personal['items'][0]['id']), 200)
        self.assertEqual((await self.inbox(self.student))['unread'], 0)

    async def test_only_overdue_personal_plans_stay_in_the_inbox_until_completed(self):
        for title, source, due, state in (
            ('私密计划', 'user', '2000-01-01 23:59:00', 'pending'),
            ('未来计划', 'user', '2099-01-01 23:59:00', 'pending'),
            ('无截止日期', 'user', None, 'pending'),
            ('已完成计划', 'user', '2000-01-01 23:59:00', 'done'),
            ('自动计划', 'auto', '2000-01-01 23:59:00', 'pending'),
        ):
            db.execute('INSERT INTO action_plans(user_id,title,source,due_at,status) VALUES (?,?,?,?,?)',
                       (self.student, title, source, due, state))
        data = await self.inbox(self.student)
        self.assertEqual(data['unread'], 1)
        self.assertNotIn('私密计划', str(data))
        notice = data['items'][0]
        self.assertEqual(notice['path'], '/personal/dashboard?plan=1')
        for _ in range(2):
            self.assertEqual(await self.read(self.student, notice['id']), 200)
        self.assertEqual((await self.inbox(self.student))['unread'], 0)
        self.assertEqual((await self.inbox(self.other))['items'], [])
        self.assertEqual((await self.call('POST', '/api/personal/plans/1/complete', self.student))[0], 200)
        self.assertEqual((await self.inbox(self.student))['items'], [])

    async def test_undated_plan_can_set_a_reminder_time(self):
        pid = db.execute("INSERT INTO action_plans(user_id,title,source,status) VALUES (?,?,?,'pending')",
                         (self.student, '补设提醒', 'user'))
        self.assertEqual((await self.inbox(self.student))['items'], [])
        code, response = await self.call('PUT', f'/api/personal/plans/{pid}', self.student,
                                         {'dueAt': '2000-01-01T09:30'})
        self.assertEqual(code, 200, response)
        self.assertEqual(response['data']['plan']['dueAt'], '2000-01-01 09:30')
        notices = (await self.inbox(self.student))['items']
        self.assertEqual(len(notices), 1)
        self.assertEqual(notices[0]['path'], f'/personal/dashboard?plan={pid}')
        # 格式不对、别人的计划、已归档计划都不能改
        self.assertEqual((await self.call('PUT', f'/api/personal/plans/{pid}', self.student,
                                          {'dueAt': 'not-a-date'}))[0], 400)
        self.assertEqual((await self.call('PUT', f'/api/personal/plans/{pid}', self.other,
                                          {'dueAt': '2099-01-01 09:00'}))[0], 404)
        self.assertEqual((await self.call('POST', f'/api/personal/plans/{pid}/complete', self.student))[0], 200)
        self.assertEqual((await self.call('PUT', f'/api/personal/plans/{pid}', self.student,
                                          {'dueAt': '2099-01-01 09:00'}))[0], 400)

    async def test_case_review_links_to_the_exact_collection(self):
        media = db.execute("INSERT INTO screening_supplements(user_id,kind,text,created_at) "
                           "VALUES (?,'text','私密素材。我去年想过自杀，现在没有这种想法。',datetime('now','-20 days'))", (self.student,))
        item = (await risk_summary.summary(self.student))['safety']['flags'][0]
        data = {'item_id': item['id'], 'source_hash': item['source_hash'], 'note': '内部备注', 'action': 'followup_safety'}
        await risk_summary.review(self.student, data, self.staff)
        self.assertEqual((await self.inbox(self.student))['items'], [])
        for _ in range(2):
            await risk_summary.review(self.student, {**data, 'action': 'resolve_safety'}, self.staff)
        inbox = await self.inbox(self.student)
        self.assertEqual(inbox['unread'], 1)
        self.assertEqual(inbox['items'][0]['path'], f'/personal/records?supplement={media}')
        self.assertNotIn('私密', str(inbox))
        self.assertNotIn('内部备注', str(inbox))

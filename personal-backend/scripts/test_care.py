"""Synthetic accounts, temporary SQLite and controlled time. No external model or push calls."""

import os
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
import sys
from unittest.mock import patch
from zoneinfo import ZoneInfo

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.api.v1 import care as api, steward
from app.core.auth import require_user
from app.services import care, care_push, steward_store as db, steward as service


class CareTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        engine = create_engine("sqlite:///" + str(Path(folder.name) / "care.db"))
        self.addCleanup(engine.dispose)
        self.enterContext(patch.object(db, "engine", engine))
        self.enterContext(patch.object(service, "project_graph", return_value=True))
        self.enterContext(patch.object(service, "current_risk", return_value={}))
        self.enterContext(
            patch.object(service, "bridge", return_value=dict(user_id="1", username="alice", version=-1))
        )
        db.init()
        db.init()
        app = FastAPI()
        app.include_router(api.router)
        app.include_router(steward.router)
        self.user = dict(sub="1", username="alice", role="user")
        app.dependency_overrides[require_user] = lambda: self.user
        self.client = self.enterContext(TestClient(app))
        self.client.put("/steward/settings", json=dict(enabled=True, chat=True, feedback=True))
        self.patch(active=True, quiet_start=0, quiet_end=0)

    def patch(self, **kwargs):
        response = self.client.patch("/steward/preferences", json=kwargs)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def create(self, **kwargs):
        data = dict(
            request_id="synthetic", title="约好练习", due=time.time() + 120, expires=time.time() + 7200
        )
        data.update(kwargs)
        response = self.client.post("/steward/followups", json=data)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def inbox(self):
        return self.client.get("/steward/care").json()

    def test_restart_duplicate_and_reply(self):
        t = self.create()
        self.assertEqual(t["id"], self.create(due=t["due"], expires=t["expires"])["id"])
        db.init()
        with patch.object(time, "time", return_value=t["due"] + 2):
            care.dispatch("1")
            care.dispatch("1")
            messages = self.inbox()["messages"]
            self.assertEqual(len(messages), 1)
            mid = messages[0]["id"]
            url = "/steward/messages/" + mid + "/actions"
            self.assertEqual(self.client.post(url, json=dict(action="read", version=2)).status_code, 200)
            self.assertTrue(self.inbox()["messages"][0]["opened"])
            payload = dict(id="request_01", message="我想自己讲一遍", message_id=mid)
            for _ in range(2):
                self.assertEqual(self.client.post("/steward/chat/runs", json=payload).status_code, 200)
            self.assertFalse(self.inbox()["messages"])
            payload["id"] = "request_02"
            self.assertEqual(self.client.post("/steward/chat/runs", json=payload).status_code, 409)

    def test_cross_user_reschedule_cancel_pause(self):
        t = self.create()
        path = "/steward/followups/" + t["id"]
        self.user.update(sub="2", username="bob")
        self.client.put("/steward/settings", json=dict(enabled=True))
        self.assertEqual(self.client.patch(path, json=dict(action="cancel", version=1)).status_code, 404)
        self.user.update(sub="1", username="alice", role="admin")
        self.assertEqual(self.client.get("/steward/care").status_code, 403)
        self.user["role"] = "user"
        self.assertEqual(
            self.client.patch(
                path, json=dict(action="reschedule", due=t["due"] + 600, expires=t["expires"], version=1)
            ).status_code,
            200,
        )
        with patch.object(time, "time", return_value=t["due"] + 1):
            care.dispatch("1")
            self.assertFalse(self.inbox()["messages"])
        self.patch(pause=t["expires"], pause_all=True)
        with patch.object(time, "time", return_value=t["due"] + 601):
            care.dispatch("1")
            self.assertFalse(self.inbox()["messages"])
        self.assertEqual(self.client.patch(path, json=dict(action="cancel", version=2)).status_code, 200)
        self.assertFalse(self.inbox()["followups"])

    def test_screening_deleted_and_consent_revoked(self):
        with db.transaction() as c:
            eid = service.put_evidence(
                c, "1", "screening", "multimodal:2", db.now(), "我感到很开心", dict(kind="text")
            )
        self.create(source="multimodal:2")
        self.client.delete("/steward/evidence/" + eid)
        self.assertFalse(self.inbox()["followups"])
        self.create(request_id="standalone")
        self.client.put("/steward/settings", json=dict(enabled=False))
        self.assertEqual(self.client.get("/steward/care").status_code, 409)
        self.client.put("/steward/settings", json=dict(enabled=True))
        self.assertFalse(self.inbox()["followups"])

    def test_repeated_topic_and_recaps(self):
        here = datetime(2027, 5, 13, 19, tzinfo=ZoneInfo("Asia/Shanghai"))
        with db.transaction() as c:
            db.execute(c, "UPDATE care_preferences SET since=:t", dict(t=here.timestamp() - 604800))
            for n, text in enumerate(
                ["我睡不着", "我睡不着！", "我昨天又早醒", "朋友说我睡不着", "我没有失眠"]
            ):
                at = here.replace(day=13 - n).isoformat()
                service.put_evidence(c, "1", "chat", str(n), at, text, {})
        with patch.object(time, "time", return_value=here.timestamp()):
            care.dispatch("1")
            self.assertEqual(len(self.inbox()["messages"]), 1)
            self.assertEqual(len(self.inbox()["messages"][0]["refs"]), 2)
            reports = self.client.get("/steward/recaps").json()["reports"]
            self.assertEqual([r['period'] for r in reports], ['recent'])
            self.assertTrue(any("2 天提到了睡眠" in i["text"] for r in reports for i in r["items"]))
            self.patch(muted=["睡眠"])
            care.dispatch("1")
            self.assertFalse(self.inbox()["messages"])

    def test_suggestion_batch_respects_consent_quiet_and_dedup(self):
        now = datetime(2027, 5, 13, 14, tzinfo=ZoneInfo("Asia/Shanghai"))
        with db.transaction() as c:
            eid = service.put_evidence(c, '1', 'chat', 'recent', now.replace(hour=11).isoformat(),
                                       '我准备周末去学摄影', {})
            db.execute(c, "UPDATE care_preferences SET since=:t", dict(t=now.timestamp()))
            db.execute(c, "UPDATE steward_accounts SET snapshot=:s", dict(s=db.dump({"source":"ai"})))
            for i in range(3):
                db.execute(c, """INSERT INTO steward_suggestions
                    (id,user_id,title,detail,reason,evidence_ids,created_at)
                    VALUES (:id,'1',:title,'步骤','理由',:e,:at)""",
                    dict(id=str(i), title=f"练习{i}", e=db.dump([eid]), at=db.now()))
        with patch.object(time, "time", return_value=now.timestamp()):
            care.dispatch("1")
            self.assertFalse(self.inbox()["messages"])
            with db.transaction() as c:
                db.execute(c, "UPDATE care_preferences SET since=:t", dict(t=now.timestamp()-86400))
            self.patch(quiet_start=13, quiet_end=15)
            care.dispatch("1")
            self.assertFalse(self.inbox()["messages"])
            self.patch(quiet_start=0, quiet_end=0)
            care.dispatch("1")
            care.dispatch("1")
            messages = self.inbox()["messages"]
            self.assertEqual([m["topic"] for m in messages], ["行动建议"])
            self.assertEqual(messages[0]["refs"], [eid])
            self.patch(active=False)
            self.assertFalse(self.inbox()["messages"])

    def test_user_specific_prompt_and_draft_limits(self):
        now = datetime(2027, 5, 13, 19, tzinfo=ZoneInfo('Asia/Shanghai'))
        with db.transaction() as c:
            db.execute(c, "UPDATE care_preferences SET since=:t", dict(t=now.timestamp()-86400))
            eid = service.put_evidence(c, '1', 'chat', 'original', now.replace(hour=10).isoformat(),
                                       '我准备周末去学摄影', {})
            snapshot = service.parse_output(db.dump({'questions':[{
                'text':'周末的摄影准备得怎么样了？','evidence_ids':[eid],
                'drafts':['想先聊聊相机','想先聊聊相机','https://example.org','我还在考虑','多余草稿']
            }]}), {eid})
            db.execute(c,'UPDATE steward_accounts SET snapshot=:s',dict(s=db.dump(snapshot)))
        with patch.object(time,'time',return_value=now.timestamp()):
            care.dispatch('1')
            item = self.inbox()['messages'][0]
            self.assertEqual(item['drafts'],['想先聊聊相机','我还在考虑'])
            self.assertEqual(len(self.client.get('/steward/evidence').json()),1)
            self.client.delete('/steward/evidence/'+eid)
            self.assertFalse(self.inbox()['messages'])
            self.assertFalse(self.client.get('/steward/recaps').json()['reports'])

    def test_recent_without_reminder_setup_and_legacy_digest(self):
        with db.transaction() as c:
            db.execute(c, "DELETE FROM care_preferences")
            service.put_evidence(c,'1','chat','x',db.now(),'我今天很开心',{})
            care.schedule(c,'1','old','care','每周回顾','过往通知',time.time()-2,time.time()+1000,[])
        # Resetting preferences restores quiet hours. Set this fixture to local noon.
        tomorrow = datetime.now(ZoneInfo("Asia/Shanghai")) + timedelta(days=1)
        due = tomorrow.replace(hour=12, minute=0, second=0).timestamp()
        self.create(request_id='preserve_explicit', due=due, expires=due+3600)
        db.init()
        with db.transaction() as c:
            self.assertFalse(db.one(c,"SELECT 1 FROM care_tasks WHERE topic='每周回顾'"))
            db.execute(c, "DELETE FROM care_preferences")
        self.assertEqual(len(self.inbox()['followups']),1)
        report = self.client.get('/steward/recaps').json()['reports']
        self.assertEqual([r['period'] for r in report], ['recent'])
        self.assertEqual(len(report[0]['items']),1)
        with patch.object(time,'time',return_value=time.time()+8*86400):
            self.assertFalse(self.client.get('/steward/recaps').json()['reports'])

    def test_old_listen_mode_needs_explicit_opt_in(self):
        with db.transaction() as c:
            db.execute(c, "UPDATE care_preferences SET settings=:settings", dict(settings=db.dump(dict(active=True,mode="listen"))))
        self.assertFalse(self.inbox()['preferences']['active'])
        self.assertTrue(self.patch(active=True)['active'])

    def test_resource_feedback_and_expiry(self):
        p = dict(care.DEFAULTS)
        event = dict(topics=[], payload={"feedback": "helpful"}, body="「沟通模拟」")
        self.assertEqual(care.resources(p, [event])[0]["title"], "沟通模拟")
        p["blocked"] = ["沟通模拟"]
        self.assertNotIn("沟通模拟", [r["title"] for r in care.resources(p, [event])])
        self.client.post("/steward/memories", json=dict(content="周五演练", expires=time.time() + 50))
        with patch.object(time, "time", return_value=time.time() + 60):
            care.tick(lambda *args: None)
        self.assertFalse(self.client.get("/steward/evidence").json())

    def test_snooze_respects_pause_and_keeps_same_message(self):
        now = datetime(2027, 5, 13, 12, tzinfo=ZoneInfo("Asia/Shanghai")).timestamp()
        with db.transaction() as c:
            care.schedule(c, "1", "sleep", "care", "睡眠", "关怀", now, now + 7200, [])
        with patch.object(time, "time", return_value=now):
            care.dispatch("1")
            m = self.inbox()["messages"][0]
            result = self.client.post(
                "/steward/messages/" + m["id"] + "/actions",
                json=dict(version=m["version"], action="snooze", due=now + 3600),
            )
            self.assertEqual(result.status_code, 200)
            self.patch(pause=now + 3700)
        with patch.object(time, "time", return_value=now + 3601):
            care.dispatch("1")
            self.assertFalse(self.inbox()["messages"])
        with patch.object(time, "time", return_value=now + 3701):
            care.dispatch("1")
            self.assertEqual([r["id"] for r in self.inbox()["messages"]], [m["id"]])

    def test_preview_and_urgent_suppress_ordinary(self):
        t = self.create()
        with db.transaction() as c:
            care.schedule(c, "1", "ordinary", "care", "学业", "回访", t["due"], t["expires"], [])
        with patch.object(time, "time", return_value=t["due"] + 10):
            with patch.dict(os.environ, STEWARD_CARE="preview"):
                care.dispatch("1")
                self.assertFalse(self.inbox()["messages"])
            with patch.object(service, "current_risk", return_value={"urgent": True}):
                care.dispatch("1")
                self.assertEqual([r["id"] for r in self.inbox()["messages"]], [t["id"]])
        with patch.object(time, "time", return_value=t["expires"] + 1):
            care.dispatch("1")
            self.assertFalse(self.inbox()["messages"])

    def test_correction_preserves_expiration_when_care_off(self):
        until = time.time() + 60
        self.client.post("/steward/memories", json=dict(content="周六演练", expires=until))
        with db.transaction() as c:
            mid = db.one(c, "SELECT id FROM steward_memories")["id"]
        result = self.client.put("/steward/memories/" + mid, json=dict(content="周日演练", action="correct"))
        self.assertEqual(result.status_code, 200)
        with patch.dict(os.environ, STEWARD_CARE="off"), patch.object(time, "time", return_value=until + 1):
            care.tick(lambda *args: self.fail("care disabled"))
        self.assertFalse(self.client.get("/steward/evidence").json())

    def test_browser_subscription_payload_retry_and_removal(self):
        url = "/steward/push/subscriptions"
        sub = dict(endpoint="https://fcm.googleapis.com/synthetic", keys=dict(auth="dummy", p256dh="dummy"))
        self.assertFalse(care_push.valid_endpoint("https://fcm.googleapis.com@localhost/e"))
        self.assertFalse(care_push.valid_endpoint("https://[malformed"))
        t = self.create()
        with (
            patch.dict(
                os.environ,
                CARE_VAPID_PUBLIC_KEY="test",
                CARE_VAPID_PRIVATE_KEY="test",
                CARE_VAPID_SUBJECT="test",
            ),
            patch("pywebpush.webpush") as send,
        ):
            self.assertEqual(self.client.post(url, json=sub).status_code, 200)
            with patch.object(time, "time", return_value=t["due"] + 1):
                care.dispatch("1")
                care.dispatch("1")
            send.assert_called_once()
            self.assertEqual(db.load(send.call_args.kwargs["data"]), {"id": t["id"]})
            t = self.create(request_id="retry-request", due=t["due"] + 60)
            retry = Exception()
            retry.response = type("Response", (), dict(status_code=503))()
            send.side_effect = retry
            for seconds in [1, 5, 35, 65]:
                with patch.object(time, "time", return_value=t["due"] + seconds):
                    care.dispatch("1")
            self.assertEqual(send.call_count, 3)
            gone = Exception()
            gone.response = type("Response", (), dict(status_code=410))()
            send.side_effect = gone
            care_push.send("1", sub, t["id"])
            with db.transaction() as c:
                self.assertFalse(db.rows(c, "SELECT * FROM care_devices"))

    def test_ordinary_budget_and_midnight(self):
        p = {**care.DEFAULTS, "active": True}
        self.assertTrue(care.quiet(p, 23))
        self.assertTrue(care.quiet(p, 6))
        now = datetime(2027, 5, 13, 12, tzinfo=ZoneInfo("Asia/Shanghai")).timestamp()
        with db.transaction() as c:
            for topic in ("睡眠", "学业"):
                care.schedule(c, "1", topic, "care", topic, "关怀", now, now + 7200, [])
            care.deliver(c, "1", p, now)
            self.assertEqual(db.one(c, "SELECT count(*) n FROM care_tasks WHERE sent IS NOT NULL")["n"], 1)
            self.assertFalse(care.allowed(c, "1", p, now, "心情"))


if __name__ == "__main__":
    unittest.main()

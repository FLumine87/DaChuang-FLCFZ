import base64
import json
import sqlite3
import tempfile
import unittest
from contextlib import ExitStack, closing
from pathlib import Path
from unittest.mock import AsyncMock, patch

from app import engines
from app.core.auth import RequestContext
from app.core.exceptions import HttpError
from app.core.security import create_access_token
from app.db import database as db
from app.engines.hashing import bridge_manager, features
from app.engines.hashing.bridge_store import BridgeStore
from app.engines.hashing.engine import DynamicCrossModalHashingEngine
from app.engines.hashing.image_bridge import ImageTextBridge
from app.handlers import admin, personal, upload
from app.router import dispatch
from app.services import case_service, screening_assessment, screening_service
from tests.test_review_flow import _new_engine


class _NoopEngine:
    """只验证删除调用链，不构建真实哈希引擎。"""

    def delete_record_sync(self, record_id):
        pass


class ScreeningManagementTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.resources = ExitStack()
        self.addCleanup(self.resources.close)
        conn = self.resources.enter_context(closing(sqlite3.connect(":memory:", check_same_thread=False)))
        conn.row_factory = sqlite3.Row
        self.resources.enter_context(patch.object(db, "_local_conn", conn))
        db.init_db_sync()
        self.owner = db.execute(
            "INSERT INTO users(username, password_hash, name, role) VALUES ('pr-fixture-owner', 'unused', '测试用户', 'user')"
        )
        self.visitor = self.owner + 1

    def context(self, *, body=None, role="user", user_id=None):
        ctx = RequestContext("POST", "/", body=json.dumps(body or {}).encode())
        ctx.user = {"sub": str(self.owner if user_id is None else user_id), "role": role}
        return ctx

    async def test_all_builtin_questionnaires_submit_and_seed_keeps_existing_id(self):
        existing = db.query_one("SELECT id FROM questionnaires WHERE code = 'PHQ-9'")["id"]
        db.init_db_sync()
        templates = db.query("SELECT code, id, max_score, questions FROM questionnaires")
        self.assertEqual({q["code"] for q in templates}, set(screening_assessment.SPECS))
        self.assertEqual(next(q["id"] for q in templates if q["code"] == "PHQ-9"), existing)

        with patch.object(screening_service, "_index_into_hashing", AsyncMock()):
            for row in templates:
                code = row["code"]
                with self.subTest(code=code):
                    answers = {str(q["id"]): q["options"][0]["value"] if q["options"] else 0
                               for q in json.loads(row["questions"])}
                    if code == "PSQI":
                        answers.update({"1": 1320, "2": 15, "3": 420, "4": 480})
                        db.execute("DELETE FROM questionnaires WHERE code = 'PSQI'")
                    result = await personal.submit_personal_screening(self.context(body={
                        "questionnaire": code,
                        "answers": answers,
                        "questionnaireVersion": screening_assessment.QUESTIONNAIRE_VERSION,
                        "answerEncoding": "option-index",
                        "consent": True,
                    }))
                    self.assertEqual(result["data"]["maxScore"], row["max_score"])

    async def test_admin_delete_removes_search_results_and_pending_training(self):
        folder = self.resources.enter_context(tempfile.TemporaryDirectory())
        self.resources.enter_context(patch.object(features, "TEXT_BACKEND", "tf"))
        manager = bridge_manager.BridgeManager(folder)
        self.resources.enter_context(patch.object(bridge_manager, "_MANAGER", manager))
        with patch.object(DynamicCrossModalHashingEngine, "_sync_unit_to_bridges"):
            engine = _new_engine(folder)
        self.resources.callback(engine._store.close)
        self.resources.enter_context(patch.object(engines, "_HASHING_ENGINE", engine))

        sid = db.execute(
            "INSERT INTO screening_supplements(user_id, kind, text) VALUES (?, 'text', '测试专用文本')",
            (self.owner,),
        )
        db.execute(
            "INSERT INTO supplement_notes(supplement_id, user_id, content) VALUES (?, ?, '测试便签')",
            (sid, self.owner),
        )
        qid = db.query_one("SELECT id FROM questionnaires WHERE code = 'PHQ-9'")["id"]
        scale = db.execute(
            "INSERT INTO screenings(screening_id, user_id, name, questionnaire_id) VALUES ('SCR-TEST-DELETE', ?, '测试用户', ?)",
            (self.owner, qid),
        )
        await case_service.sync_personal_case(
            self.owner, db.query_one("SELECT * FROM screenings WHERE id=?", (scale,)))
        self.assertEqual(db.query_one("SELECT screening_count FROM cases WHERE user_id=?", (self.owner,))["screening_count"], 1)
        sup_key, scale_key = f"sup-{sid}", f"scr-{scale}"
        query = "测试专用文本"
        with patch.object(engine, "_sync_unit_to_bridges"):
            for key in (sup_key, scale_key):
                self.assertTrue(engine.index_case_sync({"id": key, "summary": query, "user_id": self.owner}))
                engine.set_review_scope(key, "public")
        for pair in (bridge_manager.TEXT_IMAGE, bridge_manager.AUDIO_IMAGE):
            bridge = ImageTextBridge()
            bridge.pair = pair
            store = BridgeStore(folder, pair)
            store.save_model(bridge)
            store.save_units({key: {**engine.units[key], "code": [1] * bridge.K}
                              for key in (sup_key, scale_key)})
            self.assertIn(sup_key, manager.get(pair).units)

        viewer = {"user_id": self.visitor, "role": "user"}
        hits, _ = await engine.search_with_info(query, top_k=10, viewer=viewer)
        self.assertTrue({sup_key, scale_key} <= {h["id"] for h in hits})
        with self.assertRaises(HttpError):
            await personal.delete_personal_supplement(self.context(user_id=self.visitor), str(sid))
        await admin.delete_admin_supplement(self.context(role="admin"), str(sid))
        await admin.delete_admin_screening(self.context(role="admin"), "SCR-TEST-DELETE")
        self.assertIsNone(db.query_one("SELECT id FROM supplement_notes WHERE supplement_id = ?", (sid,)))
        self.assertIsNone(db.query_one("SELECT id FROM screening_supplements WHERE id = ?", (sid,)))
        self.assertIsNone(db.query_one("SELECT id FROM screenings WHERE id = ?", (scale,)))
        case = db.query_one("SELECT screening_count,last_screening_date FROM cases WHERE user_id=?", (self.owner,))
        self.assertEqual(case["screening_count"], 0)
        self.assertIsNone(case["last_screening_date"])
        self.assertEqual(engine._store.pending_count(), 0)
        hits, _ = await engine.search_with_info(query, top_k=10, viewer=viewer)
        self.assertFalse({sup_key, scale_key} & {h["id"] for h in hits})

        for pair in (bridge_manager.TEXT_IMAGE, bridge_manager.AUDIO_IMAGE):
            self.assertFalse({sup_key, scale_key} & set(manager.get(pair).units))
        reopened = DynamicCrossModalHashingEngine()
        reopened._store = engine._store
        reopened.state_path = engine.state_path
        engine._store.close()
        await reopened.initialize()
        hits, _ = await reopened.search_with_info(query, top_k=10, viewer=viewer)
        self.assertFalse({sup_key, scale_key} & {h["id"] for h in hits})

    async def test_personal_delete_removes_only_own_scale_record_and_keeps_alert(self):
        qid = db.query_one("SELECT id FROM questionnaires WHERE code = 'PHQ-9'")["id"]
        screening = db.execute(
            "INSERT INTO screenings(screening_id,user_id,name,questionnaire_id,status) "
            "VALUES ('SCR-PERSONAL-DELETE',?,'测试用户',?,'completed')",
            (self.owner, qid),
        )
        db.execute(
            "INSERT INTO alerts(alert_id,user_id,name,level,screening_id) "
            "VALUES ('ALT-KEEP-AFTER-DELETE',?,'测试','yellow',?)",
            (self.owner, screening),
        )
        self.resources.enter_context(patch.object(engines, "get_hashing_engine", lambda: _NoopEngine()))

        def headers(user_id):
            token = create_access_token({"sub": str(user_id), "role": "user"})
            return {"Authorization": f"Bearer {token}"}

        path = "/api/personal/screenings/SCR-PERSONAL-DELETE"
        self.assertEqual((await dispatch("DELETE", path, headers=headers(self.visitor)))[0], 404)
        self.assertIsNotNone(db.query_one("SELECT id FROM screenings WHERE id = ?", (screening,)))

        await personal.delete_personal_screening(self.context(), "SCR-PERSONAL-DELETE")
        self.assertIsNone(db.query_one("SELECT id FROM screenings WHERE id = ?", (screening,)))
        kept = db.query_one("SELECT screening_id FROM alerts WHERE alert_id = 'ALT-KEEP-AFTER-DELETE'")
        self.assertIsNotNone(kept)
        self.assertIsNone(kept["screening_id"])

    async def test_personal_screening_delete_route_removes_own_record(self):
        qid = db.query_one("SELECT id FROM questionnaires WHERE code = 'PHQ-9'")["id"]
        screening = db.execute(
            "INSERT INTO screenings(screening_id,user_id,name,questionnaire_id,status) "
            "VALUES ('SCR-ROUTE-DELETE',?,'测试用户',?,'completed')",
            (self.owner, qid),
        )
        self.resources.enter_context(patch.object(engines, "get_hashing_engine", lambda: _NoopEngine()))
        token = create_access_token({"sub": str(self.owner), "role": "user"})
        status, response = await dispatch(
            "DELETE", "/api/personal/screenings/SCR-ROUTE-DELETE",
            headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(status, 200)
        self.assertEqual(response["data"]["deleted"], "SCR-ROUTE-DELETE")
        self.assertIsNone(db.query_one("SELECT id FROM screenings WHERE id = ?", (screening,)))

    async def test_admin_search_sample_media_requires_admin_and_matches_uploader(self):
        folder = self.resources.enter_context(tempfile.TemporaryDirectory())
        self.resources.enter_context(patch.object(upload, "UPLOAD_ROOT", folder))
        raw = b"test capture bytes"
        Path(folder, "sample.wav").write_bytes(raw)
        url = "/uploads/sample.wav"
        sid = db.execute(
            "INSERT INTO screening_supplements(user_id, kind, url) VALUES (?, 'audio', ?)", (self.owner, url)
        )
        db.execute(
            "INSERT INTO media_files(file_id, file_type, file_name, file_path, uploaded_by) "
            "VALUES ('test-sample', 'audio', 'sample.wav', ?, ?)", (url, self.owner)
        )
        admin_id = db.query_one("SELECT id FROM users WHERE username='adminer'")["id"]
        path = f"/api/admin/supplements/{sid}/media"

        def headers(user_id, role):
            token = create_access_token({"sub": str(user_id), "role": role})
            return {"Authorization": f"Bearer {token}"}

        self.assertEqual((await dispatch("GET", path, headers=headers(self.owner, "user")))[0], 403)
        auth = headers(admin_id, "admin")
        status, listing = await dispatch("GET", "/api/admin/supplements", headers=auth)
        self.assertEqual(status, 200)
        self.assertTrue(listing["data"]["items"][0]["hasMedia"])
        self.assertNotIn("url", listing["data"]["items"][0])
        status, response = await dispatch("GET", path, headers=auth)
        self.assertEqual(status, 200)
        self.assertEqual(base64.b64decode(response["data"]["content"]), raw)
        db.execute("UPDATE screening_supplements SET user_id = ? WHERE id = ?", (self.visitor, sid))
        self.assertEqual((await dispatch("GET", path, headers=auth))[0], 404)

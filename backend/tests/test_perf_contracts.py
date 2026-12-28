"""Isolated contracts for SQL, visibility, safety, inference and transport."""
import asyncio
import json
import sqlite3
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.core.auth import RequestContext
from app.db import database as db
from app.engines.hashing import linalg, text_encoder
from app.engines.hashing.cmfh import OnlineSupervisedCMFH
from app.engines.hashing.engine import DynamicCrossModalHashingEngine
from app.engines.hashing.multi_table_index import MultiTableHashIndex
from app.engines.rag import deepseek_rag_engine as rag
from app.handlers import admin, personal
from app.server import ApiHandler
from app.services import alert_service, risk_summary, screening_assessment


class QueryContracts(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.conn = self.enterContext(closing(sqlite3.connect(":memory:")))
        self.conn.row_factory = sqlite3.Row
        self.enterContext(patch.object(db, "_local_conn", self.conn))
        db.init_db_sync()
        self.qid = db.query_one("SELECT id FROM questionnaires WHERE code='PHQ-9'")["id"]

    async def test_indexes_rerunnable_and_failed_writes_do_not_poison_next_batch(self):
        migration = Path(__file__).resolve().parents[1] / "worker/seed/011_read_indexes.sql"
        self.assertIn(db.READ_INDEXES.strip(), migration.read_text(encoding="utf-8"))
        self.conn.executescript(migration.read_text(encoding="utf-8"))
        db.init_db_sync()
        insert = "INSERT INTO alerts(alert_id,name) VALUES (?, 'fixture')"
        db.execute(insert, ("one",))
        with self.assertRaises(sqlite3.IntegrityError):
            db.execute(insert, ("one",))
        self.assertFalse(self.conn.in_transaction)
        await db.batch_a([(insert, ("two",))])
        self.assertEqual(db.query_one("SELECT count(*) AS n FROM alerts")["n"], 2)

    async def test_direct_and_screening_ownership_deduplicate_without_losing_history(self):
        sid = db.execute("INSERT INTO screenings(screening_id,user_id,name,questionnaire_id) "
                         "VALUES ('code',77,'same',?)", (self.qid,))
        for aid, uid, link in [("both",77,sid), ("direct",77,None), ("linked",None,sid), ("other",88,None)]:
            db.execute("INSERT INTO alerts(alert_id,user_id,screening_id,name,level) VALUES (?,?,?,'same','red')",
                       (aid, uid, link))
        for text in ("first", "latest"):
            db.execute("INSERT INTO screening_supplements(user_id,screening_id,kind,text) VALUES (77,'code','text',?)",
                       (text,))
        ctx = RequestContext("GET", "/", "alert=linked")
        ctx.user = {"sub": "77", "role": "user"}
        home = (await personal.get_personal_dashboard(ctx))["data"]
        self.assertEqual([a["id"] for a in home["warningEvents"]], ["linked", "direct", "both"])
        self.assertEqual(home["warningDistribution"][-1]["value"], 3)
        self.assertEqual(home["screeningRecords"][0]["supplement"]["text"], "latest")
        self.assertEqual((await personal.get_personal_warnings(ctx))["data"][0]["id"], "linked")
        self.assertEqual(len((await personal.get_personal_profile(ctx))["data"]["warningEvents"]), 3)

    async def test_admin_join_and_note_batches_obey_sql_parameter_limit(self):
        self.conn.executemany("INSERT INTO screenings(screening_id,name,questionnaire_id) VALUES (?,'same',?)",
                              ((f"r{i}", self.qid) for i in range(205)))
        self.conn.execute("INSERT INTO supplement_notes(supplement_id,user_id,content) VALUES(205,11,'owned')")
        self.conn.execute("INSERT INTO supplement_notes(supplement_id,user_id,content) VALUES(204,12,'other')")
        self.conn.commit()
        self.conn.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 100)
        with patch.object(db, "query_a", wraps=db.query_a) as query:
            result = await admin.get_admin_screenings(RequestContext("GET", "/"))
            self.assertEqual(query.await_count, 2)
        self.assertEqual(len(result["data"]), 205)
        self.assertEqual(result["data"][0]["counselor"], "未分配")
        notes = await personal._notes_by_supplement(11, list(range(1, 206)))
        self.assertEqual(list(notes), [205])

    async def test_review_priority_before_pagination_and_filtered_counts(self):
        for aid, status, level, track in [
            ("s", "pending", "orange", "safety"), ("r", "pending", "red", None),
            ("old", "pending", "orange", "routine"), ("legacy", "legacy", "legacy", None)
        ]:
            db.execute("INSERT INTO alerts(alert_id,name,level,status) VALUES (?,'fixture',?,?)", (aid, level, status))
            if track:
                db.execute("INSERT INTO risk_review_tasks(alert_id,user_id,track,subject,latest_day,valid_until,evidence) "
                           "VALUES (?,88,?,?,'2020-01-01','2020-01-02','{}')", (aid, track, aid))
        for page, expected in [(1, "s"), (2, "r")]:
            response = await admin.get_admin_alerts(RequestContext("GET", "/", f"status=pending&page={page}&page_size=1"))
            self.assertEqual(response["data"]["total"], 2)
            self.assertEqual(response["data"]["items"][0]["id"], expected)
        stats = await alert_service.get_stats()
        self.assertEqual((stats["total"], stats["pending"], stats["by_level"]["orange"]), (4, 3, 2))
        self.assertEqual((await alert_service.get_alerts(level="red"))["total"], 1)

    async def test_queued_safety_survives_a_batch_without_recent_screenings(self):
        now = datetime.now(risk_summary.CHINA)
        for owner, status, track in [(7, "pending", "safety"), (8, "processing", "safety"),
                                     (9, "closed", "safety"), (10, "pending", "routine")]:
            key = f"t{owner}"
            evidence = {"id": key, "urgent": True, "at": now.isoformat(), "status": "new"}
            db.execute("INSERT INTO alerts(alert_id,name,status) VALUES (?, 'fixture', ?)", (key, status))
            db.execute("INSERT INTO risk_review_tasks(alert_id,user_id,track,subject,latest_day,valid_until,evidence) "
                       "VALUES (?,?,?,?,?,?,?)", (key, owner, track, key, "2026-01-01", "2026-01-02", json.dumps(evidence)))
        values = {uid: summary["safety"] async for uid, summary in
                  risk_summary.summaries([7,8,9,10,11], now=now)}
        self.assertEqual([s["id"] for s in values[7]["flags"]], ["t7"])
        self.assertEqual([s["id"] for s in values[8]["flags"]], ["t8"])
        self.assertTrue(values[8]["urgent"])
        for uid in (9,10,11):
            self.assertEqual(values[uid]["flags"], [])

    async def test_batch_isolation_complete_ledger_and_ambiguous_accounts(self):
        now = datetime.now(risk_summary.CHINA)
        ids = list(range(1001, 1103))
        self.conn.executemany("INSERT INTO cases(case_id,user_id,name) VALUES (?,?,'same')",
                              [(f"c{uid}", uid) for uid in ids] + [("ambiguous", 1002)])
        for uid in (1001, 1002, 1102):
            answers = {str(i): int(uid == 1102 and i == 9) for i in range(1,10)}
            db.execute("INSERT INTO screenings(screening_id,user_id,name,questionnaire_id,status,answers,screening_date) "
                       "VALUES (?,?,'same',?,'completed',?,?)",
                       (f"s{uid}", uid, self.qid, json.dumps(answers), now.isoformat()))
        self.conn.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 100)
        results = {uid: v async for uid, v in risk_summary.summaries(ids+[None,1001], now=now, unique_cases=True)}
        self.assertEqual(set(results), set(ids)-{1002})
        self.assertEqual(results[1102], await risk_summary.summary(1102, now=now))
        self.assertEqual(results[1102]["safety"]["status"], "needs_review")
        self.assertEqual(results[1001]["safety"]["status"], "not_identified")
        db.execute("DELETE FROM screenings WHERE user_id=1102")
        self.assertEqual((await risk_summary.summary(1102, now=now))["level"], "unknown")


class IndexContracts(unittest.TestCase):
    def test_window_membership_and_visibility_after_replace_delete_and_clear(self):
        idx = MultiTableHashIndex(10, band_bits=8, probe_bits=2)
        code = [1]*10
        idx.insert("a", code, {}, window=1)
        idx.insert("hidden", code, {}, window=1)
        idx.evaluate_tables()
        idx.insert("b", code, {}, window=2)
        self.assertEqual({r["window"] for r in idx.table_stats_list()}, {1,2})
        self.assertEqual(len(idx._probe_keys(code, 0)), 37)
        self.assertEqual(len(idx._probe_keys(code, 1)), 4)
        idx.insert("a", [0]*10, {}, window=2)
        self.assertEqual(idx.search(code, windows=[1], allowed_ids={"a","b"})[0], [])
        self.assertEqual(idx.search(code, windows=[2], exclude_ids={"b"})[0], ["a"])
        idx.remove("a")
        self.assertEqual(idx.search(code, windows=[2])[0], ["b"])
        idx.clear()
        self.assertEqual(idx.search(code, windows=[1,2])[0], [])

    def test_projection_refresh_and_no_numpy_fallback(self):
        model = OnlineSupervisedCMFH(2)
        model.trained = True
        model.W = {"text": [[1.,0.],[0.,1.]]}
        self.assertEqual(model.encode({"text":[1.,-1.]}), [1,0])
        model.W["text"] = [[-1.,0.],[0.,-1.]]
        self.assertEqual(model.encode({"text":[1.,-1.]}), [0,1])
        with patch.object(linalg, "_NP", False):
            self.assertEqual(model.encode({"text":[1.,-1.]}), [0,1])

    def test_supplemental_dataset_respects_scope_and_skips_unneeded_inference(self):
        engine = DynamicCrossModalHashingEngine()
        engine.units = {"private": {"dataset":"AVDD-TCMI", "modality":"image", "feature":[1.],
                                    "scope":"reviewing", "user_id":88}}
        engine._extract_query_features = Mock(return_value={"text":[1.]})
        engine.dataset_hits = Mock(return_value=[])
        for uid in [11,88]:
            engine.supplemental_hits("AVDD-TCMI", "fixture", "text", "image", None, {"user_id":uid})
        engine._extract_query_features.assert_called_once()
        self.assertEqual(engine.dataset_hits.call_args.kwargs["allowed_ids"], {"private"})
        engine._remember_feature(("image", "temp"), [0.1])
        engine.forget_query_media("image", "temp")
        self.assertEqual(engine._feat_cache, {})

    def test_initialization_is_serialized_across_request_threads(self):
        with (patch.object(text_encoder, "_TRIED", False), patch.object(text_encoder, "_ENCODER", None),
              patch.object(text_encoder, "TextEncoder") as constructor):
            started, finish = threading.Event(), threading.Event()
            def load():
                started.set()
                finish.wait(timeout=2)
                return Mock(available=True)
            constructor.side_effect = load
            with ThreadPoolExecutor(4) as pool:
                first = pool.submit(text_encoder.get_text_encoder)
                self.assertTrue(started.wait(timeout=2))
                other = pool.submit(text_encoder.get_text_encoder)
                finish.set()
                self.assertIsNotNone(first.result())
                self.assertIs(first.result(), other.result())
            constructor.assert_called_once()

    def test_mock_startup_uses_public_initializer_without_loading_bge(self):
        from app.config import settings
        from app.engines.hashing.mock_engine import MockHashingEngine
        from app.server import _warmup_search

        engine = MockHashingEngine()
        with (patch("app.engines.get_hashing_engine", return_value=engine),
              patch.object(settings, "HASHING_USE_MOCK", True),
              patch.object(text_encoder, "get_text_encoder") as load, patch("builtins.print") as warning):
            _warmup_search()
            self.assertTrue(asyncio.run(engine.health_check()))
            load.assert_not_called()
            warning.assert_not_called()

    def test_document_index_refresh_and_no_query_or_result_cache(self):
        docs = [{"title":"A", "content":"学习"}]
        with patch.object(rag, "KNOWLEDGE_BASE", docs):
            a = rag.DeepSeekRAGEngine()
            b = rag.DeepSeekRAGEngine()
            result = asyncio.run(a.retrieve("学习"))
            result[0]["title"] = "modified"
            self.assertEqual(asyncio.run(b.retrieve("学习"))[0]["title"], "A")
            self.assertIs(a._retriever, b._retriever)
            asyncio.run(b.add_to_knowledge_base([{"title":"B", "content":"运动"}]))
            self.assertEqual(asyncio.run(a.retrieve("运动"))[0]["title"], "B")

    def test_asserted_literal_context_keeps_negation_quotes_and_boundaries(self):
        for prefix, expected in [("朋友说",False), ("我没有",False), ("“",False), ("我没有，",True), ("我最近",True)]:
            self.assertEqual(screening_assessment._asserted("记录"*200+prefix+"失眠", "失眠"), expected)

    def test_file_transfer_without_sendfile_and_zero_length_files(self):
        with TemporaryDirectory() as root, patch("app.server.UPLOAD_ROOT", root):
            for payload in (b"", bytes(range(256))*4097):
                Path(root, "sample.bin").write_bytes(payload)
                handler = SimpleNamespace(connection=object(), wfile=BytesIO(), send_header=Mock(),
                                          send_response=Mock(), end_headers=Mock())
                self.assertTrue(ApiHandler._serve_upload(handler, "/uploads/sample.bin"))
                handler.send_response.assert_called_once_with(200)
                handler.send_header.assert_any_call("Content-Length", str(len(payload)))
                self.assertEqual(handler.wfile.getvalue(), payload)

    def test_http_rejects_invalid_lengths_and_keeps_serving(self):
        with ThreadingHTTPServer(("127.0.0.1", 0), ApiHandler) as server:
            thread = threading.Thread(target=server.serve_forever, args=(.02,), daemon=True)
            thread.start()
            try:
                for value, status in [("-1",400), ("oops",400), (str(ApiHandler.max_body+1),413), ("0",200)]:
                    with closing(HTTPConnection("127.0.0.1",server.server_port,timeout=3)) as client:
                        client.request("GET", "/health", headers={"Content-Length":value})
                        self.assertEqual(client.getresponse().status, status)
            finally:
                server.shutdown()
                thread.join()

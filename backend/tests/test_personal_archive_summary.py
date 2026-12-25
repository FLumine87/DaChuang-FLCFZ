import asyncio
import json
import os
import sqlite3
import tempfile
import threading
import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

from app.config import settings
from app.db import database as db
from app.services import agent_model, personal_archive_summary as service, screening_assessment

ROOT = Path(__file__).resolve().parents[1]


def valid_output():
    return {
        "overview": "近期量表与文字材料共同提示睡眠困扰，仍需要结合后续记录持续观察。",
        "highlights": ["量表结果提示需要关注。", "文字材料提到近期睡眠困扰。"],
        "suggestion": "保持规律作息，并按需联系学校心理中心。",
    }


class PersonalArchiveSummaryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.previous = db._local_conn
        self.temp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.temp.name, "summary.db")
        db._local_conn = sqlite3.connect(self.path, check_same_thread=False)
        db._local_conn.row_factory = sqlite3.Row
        db.init_db_sync()
        self.uid = db.execute(
            "INSERT INTO users(username,password_hash,name,role,phone) VALUES('summary-user','x','测试学生','user','13800000000')")
        self.q = db.query_one("SELECT id FROM questionnaires WHERE code='PHQ-9'")["id"]
        self.now = datetime.now(timezone.utc)

    def tearDown(self):
        if db._local_conn is not None:
            db._local_conn.close()
        db._local_conn = self.previous
        self.temp.cleanup()

    def scale(self):
        raw = dict(zip([str(i) for i in range(1, 10)], [2, 2, 2, 1, 1, 1, 2, 2, 0]))
        answers = {**raw, "_meta": {"questionnaireVersion": screening_assessment.QUESTIONNAIRE_VERSION,
                                    "answerEncoding": "option-index"}}
        return db.execute(
            "INSERT INTO screenings(screening_id,user_id,name,questionnaire_id,score,max_score,answers,status,screening_date) "
            "VALUES(?,?,?, ?,13,27,?,'completed',?)",
            (f"SCR-{self.now.timestamp()}", self.uid, "测试学生", self.q,
             json.dumps(answers), self.now.isoformat()))

    def media(self, text="测试学生最近睡眠不好，联系电话13800000000"):
        return db.execute(
            "INSERT INTO screening_supplements(user_id,kind,text,analysis,created_at) VALUES(?,'text',?,?,?)",
            (self.uid, text, json.dumps({"level": "yellow", "conclusion": "近期睡眠困扰"}, ensure_ascii=False),
             self.now.isoformat()))

    @contextmanager
    def model(self, output=None, enabled=True):
        with patch.object(settings, "PERSONAL_ARCHIVE_SUMMARY_ENABLED", enabled), \
             patch.object(agent_model, "configured", return_value=True), \
             patch.object(agent_model, "enabled", AsyncMock(return_value=True)), \
             patch.object(agent_model, "chat_json", AsyncMock(return_value=output or valid_output())) as chat:
            yield chat

    async def test_multisource_prompt_cache_and_forced_refresh(self):
        self.scale()
        self.media()
        db.execute(
            "INSERT INTO alerts(alert_id,user_id,name,level,status,trigger,description) "
            "VALUES('ALT-SUMMARY',?,'测试学生','orange','pending','文字线索','需要复核')", (self.uid,))
        with self.model() as chat:
            first = await service.generate(self.uid)
            self.assertEqual(first["status"], "ready")
            self.assertEqual(first["coverage"]["scaleRecords"], 1)
            self.assertEqual(first["coverage"]["multimodalRecords"], 1)
            self.assertEqual(first["coverage"]["warnings"], 1)
            messages = chat.call_args.args[0]
            payload = json.loads(messages[1]["content"])
            self.assertEqual(len(payload["scaleRecords"]), 1)
            self.assertEqual(len(payload["multimodalRecords"]), 1)
            self.assertEqual(len(payload["warnings"]), 1)
            self.assertIn("level", payload["currentRisk"])
            serialized = json.dumps(payload, ensure_ascii=False)
            self.assertNotIn("测试学生", serialized)
            self.assertNotIn("13800000000", serialized)
            cached = await service.generate(self.uid)
            self.assertTrue(cached["cached"])
            self.assertEqual(chat.call_count, 1)
            refreshed = await service.generate(self.uid, refresh=True)
            self.assertFalse(refreshed["cached"])
            self.assertEqual(chat.call_count, 2)

    async def test_media_only_account_can_generate(self):
        self.media("只有语音转写和近期压力描述，没有量表记录。")
        with self.model():
            result = await service.generate(self.uid)
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["coverage"]["scaleRecords"], 0)
        self.assertEqual(result["coverage"]["multimodalRecords"], 1)

    async def test_invalid_model_output_is_not_cached_as_success(self):
        self.media()
        invalid = {**valid_output(), "overview": "太短"}
        with self.model(invalid) as chat:
            result = await service.generate(self.uid)
            self.assertEqual(result["status"], "unavailable")
            self.assertEqual(chat.call_count, 1)
        row = db.query_one("SELECT * FROM personal_archive_summaries WHERE user_id=?", (self.uid,))
        self.assertIsNone(row)

    async def test_empty_and_independently_disabled_feature(self):
        with self.model(enabled=False) as chat:
            empty = await service.generate(self.uid)
            self.assertEqual(empty["status"], "empty")
            self.media()
            disabled = await service.generate(self.uid)
            self.assertEqual(disabled["status"], "disabled")
            self.assertEqual(chat.call_count, 0)

    async def test_validator_rejects_structural_and_boundary_errors(self):
        self.assertEqual(service._valid_output(valid_output())["overview"], valid_output()["overview"])
        another = {
            "overview": "这是一段长度足够但内容不同的摘要，用于避免只验证作者预设的唯一示例。",
            "highlights": ["另一条有效重点。"], "suggestion": "另一条有效建议。",
        }
        self.assertEqual(service._valid_output(another)["highlights"], ["另一条有效重点。"])
        invalid = [
            {key: value for key, value in valid_output().items() if key != "overview"},
            {**valid_output(), "highlights": []},
            {**valid_output(), "highlights": ["重点"] * 5},
            {**valid_output(), "highlights": [1]},
            {**valid_output(), "suggestion": ""},
            {**valid_output(), "overview": "x" * 401},
        ]
        for value in invalid:
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    service._valid_output(value)

    async def test_lock_works_across_separate_event_loops(self):
        self.media("用于不同事件循环的文字记录。")
        with self.model() as chat:
            first = await asyncio.to_thread(lambda: asyncio.run(service.generate(self.uid)))
            second = await asyncio.to_thread(lambda: asyncio.run(service.generate(self.uid)))
        self.assertEqual(first["status"], "ready")
        self.assertTrue(second["cached"])
        self.assertEqual(chat.call_count, 1)

    async def test_busy_generation_returns_pending_without_second_model_call(self):
        self.media("用于并发占用测试的另一份记录。")
        lock = service._locks.setdefault(self.uid, threading.Lock())
        lock.acquire()
        try:
            with self.model() as chat:
                result = await service.generate(self.uid)
                self.assertEqual(result["status"], "pending")
                self.assertEqual(chat.call_count, 0)
        finally:
            lock.release()

    async def test_spark_json_disables_reasoning(self):
        response = {"choices": [{"finish_reason": "stop", "message": {"content": "{}"}}]}
        with patch.object(settings, "DEEPSEEK_BASE_URL", "https://maas-api.cn-huabei-1.xf-yun.com/v1"), \
             patch.object(agent_model, "_complete", AsyncMock(return_value=response)) as complete:
            await agent_model.chat_json([{"role": "user", "content": "test"}], max_tokens=1600)
        request = complete.call_args.args[0]
        self.assertEqual(request["thinking"], {"type": "disabled"})
        self.assertEqual(request["max_tokens"], 2048)


if __name__ == "__main__":
    unittest.main()
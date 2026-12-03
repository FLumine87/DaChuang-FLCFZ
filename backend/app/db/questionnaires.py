# -*- coding: utf-8 -*-
"""量表模板与播种。

背景（2026-12-03 用户报告）：个人端提交量表时 `submit_personal_screening`
会按 `questionnaires.code` 查表，表为空就报「问卷不存在」。main 只在启动时
补齐账号（`database._seed_demo_accounts`），从不播种量表 —— 这个模块把
四份量表模板抽出来，供启动时（`database.init_db_sync`）与演示播种脚本
（`scripts/seed_xiaoyu_demo.py`）共用，保证量表始终存在且口径一致。

分级阈值与 `services/screening_assessment.py` 的 SPECS / classify_scale_score
保持一致。
"""
from __future__ import annotations

import json

FREQ4 = [
    {"value": 0, "label": "完全不会"},
    {"value": 1, "label": "好几天"},
    {"value": 2, "label": "一半以上的天数"},
    {"value": 3, "label": "几乎每天"},
]
ISI5 = [
    {"value": 0, "label": "无"},
    {"value": 1, "label": "轻度"},
    {"value": 2, "label": "中度"},
    {"value": 3, "label": "重度"},
    {"value": 4, "label": "极重度"},
]
FREQ5 = [
    {"value": 0, "label": "从不"},
    {"value": 1, "label": "偶尔"},
    {"value": 2, "label": "有时"},
    {"value": 3, "label": "经常"},
    {"value": 4, "label": "总是"},
]


def _q(items, options):
    return [{"id": i + 1, "text": text, "options": options} for i, text in enumerate(items)]


QUESTIONNAIRES = [
    {
        "code": "PHQ-9",
        "name": "PHQ-9 抑郁筛查",
        "description": "评估过去两周抑郁症状程度",
        "max_score": 27,
        "questions": _q([
            "做事时提不起劲或没有兴趣",
            "感到心情低落、沮丧或绝望",
            "入睡困难、睡不安稳或睡眠过多",
            "感觉疲倦或没有精力",
            "食欲不振或吃太多",
            "觉得自己很糟或很失败，或让自己或家人失望",
            "对事物专注困难，例如看报纸或看电视时",
            "行动或说话速度慢到让人注意到，或坐立不安、动来动去",
            "有不如死掉或用某种方式伤害自己的念头",
        ], FREQ4),
        "scoring_rules": {"type": "phq9", "bands": [
            {"min": 0, "max": 4, "level": "green", "label": "无或极轻"},
            {"min": 5, "max": 9, "level": "yellow", "label": "轻度抑郁"},
            {"min": 10, "max": 14, "level": "orange", "label": "中度抑郁"},
            {"min": 15, "max": 27, "level": "red", "label": "中重度及以上"},
        ]},
    },
    {
        "code": "GAD-7",
        "name": "GAD-7 焦虑筛查",
        "description": "评估过去两周焦虑症状程度",
        "max_score": 21,
        "questions": _q([
            "感到紧张、焦虑或急切",
            "不能停止或控制担忧",
            "对各种各样的事情担忧过多",
            "很难放松下来",
            "由于不安而无法静坐",
            "变得容易烦恼或急躁",
            "感到似乎将有可怕的事情发生而害怕",
        ], FREQ4),
        "scoring_rules": {"type": "gad7", "bands": [
            {"min": 0, "max": 4, "level": "green", "label": "无或极轻"},
            {"min": 5, "max": 9, "level": "yellow", "label": "轻度焦虑"},
            {"min": 10, "max": 14, "level": "orange", "label": "中度焦虑"},
            {"min": 15, "max": 21, "level": "red", "label": "重度焦虑"},
        ]},
    },
    {
        "code": "ISI",
        "name": "ISI 失眠严重程度指数",
        "description": "评估入睡、维持睡眠与早醒问题的严重程度",
        "max_score": 28,
        "questions": _q([
            "入睡困难（躺下后超过 30 分钟才能入睡）",
            "夜间容易醒来，难以再次入睡",
            "比期望时间过早醒来",
            "对当前睡眠模式的满意度",
            "睡眠问题对白天状态的影响",
            "睡眠问题被别人注意到的程度",
            "对当前睡眠问题的担心程度",
        ], ISI5),
        "scoring_rules": {"type": "isi", "bands": [
            {"min": 0, "max": 7, "level": "green", "label": "无临床意义失眠"},
            {"min": 8, "max": 14, "level": "yellow", "label": "轻度失眠"},
            {"min": 15, "max": 21, "level": "orange", "label": "中度失眠"},
            {"min": 22, "max": 28, "level": "red", "label": "重度失眠"},
        ]},
    },
    {
        "code": "PSS-10",
        "name": "PSS-10 压力知觉量表",
        "description": "评估近一个月的主观压力感受",
        "max_score": 40,
        "questions": _q([
            "因为某些意外发生而感到心烦意乱",
            "感到无法控制生活中重要的事情",
            "感到紧张和压力",
            "感到有信心处理自己的问题",
            "感到事情正按自己的意愿发展",
            "发现自己无法应付所有必须做的事情",
            "能够控制生活中令自己恼火的事情",
            "感到自己掌握了一切",
            "因为一些无法控制的事情而生气",
            "感到困难堆积太多而无法克服",
        ], FREQ5),
        "scoring_rules": {"type": "pss10", "bands": [
            {"min": 0, "max": 13, "level": "green", "label": "压力较低"},
            {"min": 14, "max": 26, "level": "yellow", "label": "压力中等"},
            {"min": 27, "max": 33, "level": "orange", "label": "压力较高"},
            {"min": 34, "max": 40, "level": "red", "label": "压力很高"},
        ]},
    },
]
QUESTIONNAIRES_BY_CODE = {q["code"]: q["max_score"] for q in QUESTIONNAIRES}


def seed_questionnaires(conn) -> int:
    """幂等播种四份量表模板，返回本次新增条数。"""
    inserted = 0
    for q in QUESTIONNAIRES:
        exists = conn.execute(
            "SELECT id FROM questionnaires WHERE code = ?", (q["code"],)
        ).fetchone()
        if exists:
            continue
        conn.execute(
            "INSERT INTO questionnaires (code, name, description, max_score, questions, "
            "scoring_rules, is_active) VALUES (?, ?, ?, ?, ?, ?, 1)",
            (q["code"], q["name"], q["description"], q["max_score"],
             json.dumps(q["questions"], ensure_ascii=False),
             json.dumps(q["scoring_rules"], ensure_ascii=False)),
        )
        inserted += 1
    return inserted

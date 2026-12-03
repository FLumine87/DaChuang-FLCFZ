# -*- coding: utf-8 -*-
"""量表模板与播种。

背景（2026-12-03 用户报告）：个人端提交量表时 `submit_personal_screening`
会按 `questionnaires.code` 查表，表为空就报「问卷不存在」。main 只在启动时
补齐账号（`database._seed_demo_accounts`），从不播种量表 —— 这个模块把
量表模板抽出来，供本地启动补齐。部署在 D1 时，个人端提交也可补齐缺失模板。
个人端计分由 services/screening_assessment.py 负责。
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
UCLA3 = [
    {"value": 1, "label": "很少"},
    {"value": 2, "label": "有时"},
    {"value": 3, "label": "经常"},
]
SAS4 = [
    {"value": 1, "label": "没有或很少时间"},
    {"value": 2, "label": "小部分时间"},
    {"value": 3, "label": "相当多时间"},
    {"value": 4, "label": "绝大部分或全部时间"},
]
PSQI4 = [
    {"value": 0, "label": "没有"},
    {"value": 1, "label": "每周不到 1 次"},
    {"value": 2, "label": "每周 1~2 次"},
    {"value": 3, "label": "每周 3 次以上"},
]
PSQI_QUALITY = [
    {"value": 0, "label": "很好"},
    {"value": 1, "label": "较好"},
    {"value": 2, "label": "较差"},
    {"value": 3, "label": "很差"},
]
PSQI_ENERGY = [
    {"value": 0, "label": "没有"},
    {"value": 1, "label": "偶尔有"},
    {"value": 2, "label": "有时有"},
    {"value": 3, "label": "经常有"},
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
    {
        "code": "UCLA-3",
        "name": "UCLA-3 孤独感量表",
        "description": "三项量表，快速了解近期的孤独感",
        "max_score": 9,
        "questions": _q([
            "你多久感到缺少陪伴？",
            "你多久感到被冷落？",
            "你多久感到与他人隔绝？",
        ], UCLA3),
        "scoring_rules": {"type": "ucla3", "bands": [
            {"min": 3, "max": 5, "level": "green", "label": "孤独感低"},
            {"min": 6, "max": 7, "level": "yellow", "label": "孤独感需要关注"},
            {"min": 8, "max": 9, "level": "orange", "label": "孤独感偏高"},
        ]},
    },
    {
        "code": "SAS",
        "name": "SAS 焦虑自评量表",
        "description": "20 题自评，评估近一周的焦虑症状",
        "max_score": 80,
        "questions": _q([
            "我觉得比平常容易紧张和着急",
            "我无缘无故地感到害怕",
            "我容易心里烦乱或觉得惊恐",
            "我觉得我可能将要发疯",
            "我觉得一切都很好，也不会发生什么不幸",
            "我手脚发抖打颤",
            "我因为头痛、颈痛和背痛而苦恼",
            "我感觉容易衰弱和疲乏",
            "我觉得心平气和，并且容易安静坐着",
            "我觉得心跳得很快",
            "我因为一阵阵头晕而苦恼",
            "我有过晕倒发作，或觉得要晕倒似的",
            "我呼气吸气都感到很容易",
            "我手脚麻木和刺痛",
            "我因为胃痛和消化不良而苦恼",
            "我常常要小便",
            "我的手常常是干燥温暖的",
            "我脸红发热",
            "我容易入睡并且一夜睡得很好",
            "我做恶梦",
        ], SAS4),
        "scoring_rules": {"type": "sas", "bands": [
            {"min": 20, "max": 39, "level": "green", "label": "无焦虑症状"},
            {"min": 40, "max": 47, "level": "yellow", "label": "轻度焦虑"},
            {"min": 48, "max": 55, "level": "orange", "label": "中度焦虑"},
            {"min": 56, "max": 80, "level": "red", "label": "重度焦虑"},
        ]},
    },
    {
        "code": "PSQI",
        "name": "PSQI 匹兹堡睡眠质量指数",
        "description": "评估近一个月的整体睡眠质量",
        "max_score": 21,
        "questions": [
            {"id": 1, "text": "最近一个月，您通常几点上床睡觉？", "kind": "time", "options": []},
            {"id": 2, "text": "上床后通常需要多久才能入睡？", "kind": "number", "options": [],
             "min": 0, "max": 240, "unit": "分钟"},
            {"id": 3, "text": "最近一个月，您通常几点起床？", "kind": "time", "options": []},
            {"id": 4, "text": "最近一个月，您每晚实际睡了多少小时？", "kind": "number", "options": [],
             "min": 0, "max": 720, "unit": "分钟"},
            {"id": 5, "text": "不能在 30 分钟内入睡", "options": PSQI4},
            {"id": 6, "text": "夜间或凌晨醒来", "options": PSQI4},
            {"id": 7, "text": "需要起床上厕所", "options": PSQI4},
            {"id": 8, "text": "呼吸不畅", "options": PSQI4},
            {"id": 9, "text": "咳嗽或打鼾", "options": PSQI4},
            {"id": 10, "text": "感觉冷", "options": PSQI4},
            {"id": 11, "text": "感觉热", "options": PSQI4},
            {"id": 12, "text": "做恶梦", "options": PSQI4},
            {"id": 13, "text": "疼痛不适", "options": PSQI4},
            {"id": 14, "text": "其他影响睡眠的事情", "options": PSQI4},
            {"id": 15, "text": "总体来说，您觉得自己的睡眠质量", "options": PSQI_QUALITY},
            {"id": 16, "text": "最近一个月，您用药物催眠的情况", "options": PSQI4},
            {"id": 17, "text": "最近一个月，您常感到困倦吗", "options": PSQI4},
            {"id": 18, "text": "最近一个月，您做事情的精力不足吗", "options": PSQI_ENERGY},
        ],
        "scoring_rules": {"type": "psqi", "bands": [
            {"min": 0, "max": 4, "level": "green", "label": "睡眠质量良好"},
            {"min": 5, "max": 7, "level": "yellow", "label": "睡眠质量一般"},
            {"min": 8, "max": 14, "level": "orange", "label": "睡眠质量差"},
            {"min": 15, "max": 21, "level": "red", "label": "睡眠质量很差"},
        ]},
    },
]
QUESTIONNAIRES_BY_CODE = {q["code"]: q for q in QUESTIONNAIRES}
_INSERT = ("INSERT INTO questionnaires (code, name, description, max_score, questions, "
           "scoring_rules, is_active) VALUES (?, ?, ?, ?, ?, ?, 1) ON CONFLICT(code) DO NOTHING")


def _values(q):
    return (q["code"], q["name"], q["description"], q["max_score"],
            json.dumps(q["questions"], ensure_ascii=False),
            json.dumps(q["scoring_rules"], ensure_ascii=False))


def seed_questionnaires(conn) -> int:
    """补齐缺失模板，保留已有编号、题目与启用状态。"""
    return sum(conn.execute(_INSERT, _values(q)).rowcount for q in QUESTIONNAIRES)


async def get_or_seed_questionnaire(code):
    """Read a template or seed the missing built-in template by code on first use."""
    from app.db import database as db

    if not isinstance(code, str):
        return None
    sql = "SELECT * FROM questionnaires WHERE code = ?"
    row = await db.query_one_a(sql, (code,))
    template = QUESTIONNAIRES_BY_CODE.get(code)
    if row is not None or template is None:
        return row
    await db.execute_a(_INSERT, _values(template))
    return await db.query_one_a(sql, (code,))

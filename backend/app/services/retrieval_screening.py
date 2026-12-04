"""Experimental retrieval-evidence screening; no questionnaire inputs or scores.

Similarity weights describe support among retrieved references, not disease
probability. Units from one record contribute at most one record's weight.
"""
from collections import defaultdict
import base64
import hashlib
import hmac
import json
import math
import time

from app.config import settings
from app.core.exceptions import HttpError
from app.engines.hashing.label_provenance import reference_labels
from app.services.agent_ai import scrub_pii
from app.services import risk_policy
from app.services.screening_assessment import build_assessment, extract_signals, merge_followups

VERSION = "retrieval-evidence-v2"
MIN_SIMILARITY = .60  # engineering relevance gate, not a clinical threshold
MAX_REFERENCE_TEXTS = 3
REFERENCE_TEXT_LIMIT = 240
POLARITY = {
    "happy": "positive", "positive": "positive", "高兴": "positive", "开心": "positive", "积极": "positive",
    "sad": "negative", "negative": "negative", "angry": "negative", "fear": "negative", "fearful": "negative",
    "disgust": "negative", "悲伤": "negative", "愤怒": "negative", "恐惧": "negative", "消极": "negative",
    "neutral": "neutral", "中性": "neutral", "surprise": "neutral", "playfulness": "positive",
}
FIELDS = ("id", "record_id", "recordId", "modality", "similarity", "summary", "tags", "emotion_label",
          "emotionLabel", "pairing_type", "pairingType", "label_source", "labelSource", "media_meta", "mediaMeta",
          "dataset", "label_validity", "labelValidity")


def snapshot(query, hits, modality):
    return {"query": str(query or "")[:6000], "modality": modality,
            "hits": [{key: value for key, value in hit.items() if key in FIELDS} for hit in hits[:50]]}


def seal_snapshot(user_id, data):
    payload = {"owner": str(user_id), "expires": int(time.time()) + 86400, "data": data}
    body = base64.urlsafe_b64encode(json.dumps(payload, ensure_ascii=False).encode()).decode()
    signature = hmac.new(settings.SECRET_KEY.encode(), ("retrieval-screening." + body).encode(), hashlib.sha256).hexdigest()
    return body + "." + signature  # deliberately not an authentication JWT


def open_snapshot(token, user_id):
    try:
        body, signature = str(token).split(".")
        expected = hmac.new(settings.SECRET_KEY.encode(), ("retrieval-screening." + body).encode(), hashlib.sha256).hexdigest()
        payload = json.loads(base64.urlsafe_b64decode(body))
        if not hmac.compare_digest(signature, expected) or payload["owner"] != str(user_id) or payload["expires"] < time.time():
            raise ValueError()
        return payload["data"]
    except (ValueError, KeyError, TypeError):
        raise HttpError(400, "本次检索依据已失效，请重新检索")


def _public_dataset_unit(unit, record_id):
    return (unit and unit.get("record_id") == record_id and unit.get("scope") == "public"
            and unit.get("user_id") is None and unit.get("dataset"))


def reference_texts(assessment, units):
    """Resolve adopted references to short public text excerpts in the current index."""
    refs = sorted(assessment["references"], key=lambda ref: (ref.get("referenceWeight", 0), ref["similarity"]), reverse=True)
    excerpts, seen = [], set()
    for ref in refs:
        record_id = ref["recordId"]
        if ref["usage"] != "screening" or record_id in seen:
            continue
        unit = units.get(ref["id"])
        if not _public_dataset_unit(unit, record_id) or unit.get("modality") != ref["modality"]:
            continue
        text_id = ref["id"]
        if unit["modality"] == "audio" and reference_labels(unit)["pairing_type"] == "same_source_text_audio":
            # Real corpus builders store the original transcript in the text view.
            text_id = f"{record_id}-txt"
        text_unit = units.get(text_id)
        if (not _public_dataset_unit(text_unit, record_id) or text_unit.get("modality") != "text"
                or text_unit["dataset"] != unit["dataset"]):
            continue
        text = scrub_pii(text_unit.get("content"), names=text_unit.get("deid_terms")).strip()[:REFERENCE_TEXT_LIMIT]
        if not text:
            continue
        excerpts.append({"id": ref["id"], "textUnitId": text_id, "modality": ref["modality"],
                         "dataset": unit["dataset"], "similarity": ref["similarity"], "text": text})
        seen.add(record_id)
        if len(excerpts) == MAX_REFERENCE_TEXTS:
            break
    return excerpts


REFERENCE_QUESTIONS = {
    'sleep': ('sleepPattern', 'Q-SLEEP-PATTERN', '近期是否反复入睡困难、夜间醒来或早醒，是否影响日常生活？'),
    'interest': ('interestChange', 'Q-INTEREST-CHANGE', '近期是否对平时喜欢的活动失去兴趣，持续了多久？'),
    'low_mood': ('symptomStatus', 'Q-LOW-MOOD', '这是您最近反复出现的情绪低落吗？'),
    'anxiety': ('symptomStatus', 'Q-ANXIETY', '您近期是否反复感到紧张，或难以控制担忧？'),
}


def build_retrieval_screening(query, hits, *, modality='text', supplement_id=None, observations=None,
                              previous=None, followup_answers=None):
    answers = merge_followups((previous or {}).get('followupAnswers'), followup_answers)
    own_text = query if modality == 'text' else answers.get('confirmedTranscript', '') if modality == 'audio' else ''
    own_text = '。'.join((own_text, answers.get('sleepPattern', ''), answers.get('interestChange', '')))
    personal, _ = risk_policy.personal_observations(own_text, answers)
    result = build_assessment('', observations=observations, supplement_id=supplement_id)
    candidates, refs = {}, []
    for hit in hits:
        unit = str(hit.get('id') or '')
        rid = str(hit.get('record_id') or hit.get('recordId') or unit)
        if not unit or not rid or rid.startswith(('sup-', 'scr-', 'alt-', 'case-')):
            continue
        try:
            similarity = float(hit.get('similarity') or 0)
        except (ValueError, TypeError):
            similarity = 0
        similarity = max(0., min(1., similarity)) if math.isfinite(similarity) else 0.
        tags = [str(tag) for tag in hit.get('tags', []) if not str(tag).startswith('SDS-')]
        emotion = str(hit.get('emotion_label') or hit.get('emotionLabel') or '').lower()
        if not emotion:
            emotion = next((tag.removeprefix('情绪-') for tag in tags if tag.startswith('情绪-')), '')
        polarity = POLARITY.get(emotion)
        summary = str(hit.get('summary') or '')
        text_topics = extract_signals(summary)['dimensions']
        dimensions = extract_signals(summary + '；' + '；'.join(tags))['dimensions']
        mode = str(hit.get('modality') or 'text')
        pairing = str(hit.get('pairing_type') or hit.get('pairingType') or '')
        metadata = hit.get('media_meta') or hit.get('mediaMeta') or {}
        dataset = hit.get('dataset') or (metadata.get('dataset') if isinstance(metadata, dict) else None)
        labelled_source = hit.get('label_source') or hit.get('labelSource') or ''
        traceable = dataset or str(labelled_source).startswith(('EATD-Corpus/', 'AVDD-TCMI/', 'CSEMOTIONS/'))
        has_original = mode == 'text' or (mode == 'audio' and pairing == 'same_source_text_audio')
        direct = traceable and has_original and not pairing.startswith('weak') and text_topics
        weight = (2 if direct else 1) if similarity >= MIN_SIMILARITY and (polarity or dimensions) else 0
        ref = {'id': unit, 'recordId': rid, 'modality': mode, 'similarity': similarity, 'usage': 'candidate',
               'referenceWeight': weight, 'matchedDimensions': dimensions, 'questionIds': [],
               'reason': '低相关或缺少可解释标签' if not weight else '候选参考'}
        refs.append(ref)
        if not weight:
            continue
        entry = (ref, polarity, text_topics)
        old = candidates.get(rid)
        if old is None or (weight, similarity) > (old[0]['referenceWeight'], old[0]['similarity']):
            if old:
                old[0].update(referenceWeight=0, reason='同源重复，已采用该来源的较强证据')
            candidates[rid] = entry
        else:
            ref.update(referenceWeight=0, reason='同源重复，已采用该来源的较强证据')

    totals = defaultdict(float)
    topics, modalities, question_refs = set(), set(), defaultdict(list)
    for ref, polarity, text_topics in candidates.values():
        ref['usage'] = 'screening'
        ref['reason'] = '可追溯的主题原文，可优先用于选追问' if ref['referenceWeight'] == 2 else '情绪标签或弱配对，仅作参考'
        if polarity:
            totals[polarity] += ref['similarity'] * ref['referenceWeight']
        topics.update(ref['matchedDimensions'])
        modalities.add(ref['modality'])
        if ref['referenceWeight'] == 2:
            for topic in text_topics:
                if topic in REFERENCE_QUESTIONS:
                    ref['questionIds'].append(REFERENCE_QUESTIONS[topic][1])
                    question_refs[topic].append(ref['id'])
    questions = []
    for topic, ref_ids in question_refs.items():
        field, key, prompt = REFERENCE_QUESTIONS[topic]
        if not answers.get(field):
            questions.append({'id': key, 'field': field, 'domain': risk_policy.DOMAIN_FOR_SIGNAL[topic],
                              'prompt': prompt, 'referenceIds': ref_ids, 'triggerRule': 'traceable-reference'})

    total = sum(totals.values())
    shares = {key: totals[key] / total if total else 0 for key in ('positive', 'negative', 'neutral')}
    names = {'sleep': '睡眠困扰', 'interest': '兴趣下降', 'low_mood': '低落情绪', 'anger': '愤怒烦躁',
             'anxiety': '紧张担忧', 'energy': '精力不足', 'stress': '压力困扰'}
    matched_topics = [names[key] for key in sorted(topics)]
    count = len(candidates)
    if shares['positive'] >= .6 and not matched_topics:
        label, conclusion = '积极情绪匹配', '本次检索以积极情绪参考模式为主。'
    elif shares['positive'] >= .25 and shares['negative'] >= .25:
        label, conclusion = '匹配结果存在分歧', '本次同时匹配到积极和负性情绪参考。'
    elif matched_topics:
        label, conclusion = '相关主题参考', '本次检索匹配到' + '、'.join(matched_topics) + '相关参考。'
    elif shares['negative'] >= .6:
        label, conclusion = '负性情绪匹配', '本次检索以负性情绪参考为主，可以结合本人近况进一步核实。'
    else:
        label, conclusion = '资料不足', '本次匹配仅提供有限的情绪或主题参考。'
    level, status = None, 'ready'
    if personal:
        level, label, status = 'yellow', '本人线索 · 建议关注', 'needs_followup' if questions else 'ready'
        conclusion += ' 本人已报告近期困扰，可按需补充持续时间、频率和生活影响。'
    else:
        conclusion += ' 本次个人证据不足，您可以按需补充近况。'
    safety = risk_policy.safety_observation(own_text)
    if safety:
        urgent = safety == 'current'
        label, status = ('安全线索待及时核实' if urgent else '安全线索待核实'), 'needs_human_review'
        result['safetyStatus'] = 'needs_review'
        result['safetyUrgent'] = urgent
        conclusion = ('本次表达涉及当下的安全线索，请现在联系可信任的人或专业人员获得支持。' if urgent
                      else '本次表达中有需要澄清的安全线索，建议尽快联系专业人员进一步核实。')

    reference_ids = [entry[0]['id'] for entry in candidates.values()]
    result.update({
        'analysisMode': 'retrieval', 'queryModality': modality, 'level': level, 'levelLabel': label,
        'status': status, 'conclusion': conclusion, 'screeningId': None, 'scaleResult': None, 'ruleVersion': VERSION,
        'questions': questions, 'missingFields': list(dict.fromkeys(item['field'] for item in questions)),
        'followupAnswers': answers, 'references': refs, 'referencesUsed': reference_ids,
        'retrievalContribution': f'采用 {count} 条同源去重参考用于说明匹配主题或选择追问。',
        'nextAction': {'type': 'review' if status == 'needs_human_review' else 'finish',
                       'label': '查看安全复核提示' if status == 'needs_human_review' else '可自愿补充本人近况'},
        'evidence': [
            {'id': 'references', 'label': '采用的检索来源', 'value': f'{count} 条', 'source': '本次真实命中，按来源去重'},
            {'id': 'coverage', 'label': '检索模态', 'value': '、'.join(sorted(modalities)) or '暂无参考', 'source': '检索样本的模态'},
            {'id': 'topics', 'label': '参考主题', 'value': '、'.join(matched_topics) or '暂无明确主题', 'source': '样本原文或标签'},
            {'id': 'patterns', 'label': '参考情绪分布', 'value': (f'积极 {shares["positive"]:.0%}、负性 {shares["negative"]:.0%}、中性 {shares["neutral"]:.0%}'
             if total else '暂无可比较的情绪标签'), 'source': '仅统计采用的样本参考'},
        ],
        'trace': [
            {'step': '本次参考', 'detail': f'按原输入模态检索，同源只采用一条，相关性门槛 {MIN_SIMILARITY}。', 'referenceIds': reference_ids},
            {'step': '参考权重', 'detail': '有主题原文的参考优先用于追问，情绪标签用于匹配说明。两者的综合升档权重均为 0。'},
            {'step': '本人证据', 'detail': '本人输入及自愿补充的回答用于记录个人线索。系统在档案中按同一维度核对近期证据。'},
        ],
    })
    return result

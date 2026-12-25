"""Provisional campus follow-up rules. Weights represent evidence bands, not probabilities."""
from datetime import date, timedelta
import re
import unicodedata

from app.services.screening_assessment import _asserted, extract_signals


WINDOW_DAYS = 30
MIN_ASSESSMENT_RECORDS = 3
CORE = {
    'PHQ-9': ('抑郁相关症状', (5, 10, 15), ('low_mood', 'interest')),
    'GAD-7': ('焦虑症状', (5, 10, 15), ('anxiety',)),
    'ISI': ('失眠症状', (8, 15, 22), ('sleep',)),
}
DOMAIN_FOR_SIGNAL = {signal: code for code, (_, _, signals) in CORE.items() for signal in signals}
DIRECT_SYMPTOMS = {
    'GAD-7': ('紧张', '焦虑', '担忧', '担心'),
    'ISI': ('失眠', '睡不着', '入睡困难', '夜间醒来', '夜醒', '半夜醒', '早醒'),
}
OTHER_PERSON = re.compile(r'(?:^|[，,\s])(?:我(?:的)?(?:朋友|同学|室友|家人)|朋友|同学|室友|家人|患者|别人|他|她|他们|她们)(?=说|想|感到|觉得|最近|这|已|每|有|很|睡|害怕|焦虑|担心|担忧|难过|没|不|连续|持续|：|:)')
SEARCH_OR_QUOTE = re.compile(r'搜(?:索|一下|到)|查(?:找|一下|询)|检索|例子|举例|示例|引用|新闻|电影|小说|电视剧|是什么|怎么判断|什么是')
FIRST_PERSON = re.compile(r'本人|(?<!别)我(?!的?(?:朋友|同学|室友|家人)|国|校)|(?<!他|她)自己')
SAFETY_CURRENT = re.compile(r'现在|此刻|今天|目前|眼下|当下|正在')
QUOTED = re.compile(r'“[^”]*”|「[^」]*」|『[^』]*』|"[^"\n]*"')
SENTENCE = re.compile(r'[。！？!?；;\r\n]+')
DIRECT_CONTEXT = re.compile(r'^(?:最近|这几天|这两天|这段时间|近两周|今天|这周|这两周|近来)')
DURATION = re.compile(r'(?<![\d.．\-–])(?:持续|连续|已经|已有|反复了|整整|最近|近|这)?\s*([一二两三四五六七八九十\d]{1,4})\s*(天|周|星期|个月|月)(?!后|前|以前|以后|以[来]才|内要|内将)')
FREQUENT = re.compile(r'几乎每天|大多数日子|大部分时间|大多数天|(?<!不)(?<!非)每天')
IMPACT = re.compile(r'(?:明显|严重)影响(?:上课|学习|工作|日常|生活|生活自理)|(?:无法|没法|不能)(?:正常)?(?:上课|学习|工作|自理)|(?:因此|以致|导致).{0,8}(?:缺课|停工|无法出门)')
ABSENCE = {
    'PHQ-9': re.compile(r'(?:没有|没感到|不再)(?:明显)?(?:情绪低落|心情低落|持续低落|闷闷不乐|低落或兴趣下降)|(?:兴趣如常|对平时喜欢的事还有兴趣)'),
    'GAD-7': re.compile(r'(?:没有|并不|不再|不觉得)(?:明显|持续|感到)?(?:紧张|焦虑|担忧)|(?:无明显焦虑|很少感到担忧)'),
    'ISI': re.compile(r'(?:没有|无)(?:明显)?(?:失眠|睡眠困难|入睡困难|早醒|睡眠困扰)|(?:睡得很好|睡眠如常|睡眠正常)'),
}


def _number(value):
    if value.isdecimal():
        return int(value)
    digits = {char: index for index, char in enumerate('零一二三四五六七八九')}
    value = value.replace('两', '二')
    if '十' in value:
        tens, _, units = value.partition('十')
        return digits.get(tens, 1) * 10 + digits.get(units, 0)
    return digits.get(value, 0)


def _duration(text):
    if re.search(r'偶尔|有时|时不时|个别几天|一两次', text) and not re.search(r'持续|连续|已有|反复了', text):
        return 0
    days = []
    for match in DURATION.finditer(text):
        prefix = text[max(0, match.start() - 10):match.start()]
        if re.search(r'将|计划|假设|如果|再过|还有|还剩|只剩|约|不到|不足|差不多|至多|不满|未满|\d\s*(?:到|至|[.．\-–])\s*$', prefix):
            continue
        unit = match.group(2)
        days.append(_number(match.group(1)) * {'天': 1, '周': 7, '星期': 7, '个月': 28, '月': 28}[unit])
    return max(days, default=0)


def normalize_statement(text):
    return re.sub(r'[\W_]+', '', unicodedata.normalize('NFKC', text).casefold())


def safety_observation(text):
    """Return when a safety-related statement needs staff clarification."""
    kind = None
    for part in SENTENCE.split(QUOTED.sub('', text)):
        if OTHER_PERSON.search(part) or SEARCH_OR_QUOTE.search(part):
            continue
        signal = extract_signals(part)
        if signal['safetySignal']:
            if FIRST_PERSON.search(part) and SAFETY_CURRENT.search(part):
                return 'current'
            kind = 'unclear'
        elif signal['historicalSafety'] and kind is None:
            kind = 'historical'
    return kind


def personal_observations(text, answers):
    """Return evidence by domain from explicit self-report and owned follow-up answers."""
    evidence = {}
    clear = set()
    for sentence in SENTENCE.split(QUOTED.sub('', text)):
        sentence = sentence.strip()
        if not sentence or OTHER_PERSON.search(sentence) or SEARCH_OR_QUOTE.search(sentence):
            continue
        if not (FIRST_PERSON.search(sentence) or DIRECT_CONTEXT.search(sentence)):
            continue
        if re.search(r'去年|前年|从前|以前|几年前|半年前|小时候|曾经', sentence):
            continue
        parts = re.split(r'[，,、]+', sentence)
        detected = [extract_signals(part)['dimensions'] for part in parts]
        for index, (part, signals) in enumerate(zip(parts, detected)):
            scopes = {code for code, pattern in ABSENCE.items() if pattern.search(part)}
            clear.update(scopes)
            details = [part]
            # A preceding time phrase or following explicit elaboration belongs to the symptom.
            if index and not detected[index - 1]:
                preceding = parts[index - 1].strip()
                if re.fullmatch(r'(?:我)?(?:最近|这|已经|持续|连续|近)?[一二两三四五六七八九十\d]{1,4}(?:天|周|星期|个月|月)', preceding):
                    details.insert(0, preceding)
            for later, other_signals in zip(parts[index + 1:], detected[index + 1:]):
                extra = later.strip()
                if other_signals or not re.match(r'^(?:已经|已持续|持续|连续|几乎每天|大多数日子|严重影响|明显影响|不能|没法|无法|这使|这让我|因此|以致|影响)', extra):
                    break
                details.append(extra)
            context = '，'.join(details)
            domains = {DOMAIN_FOR_SIGNAL.get(signal, 'other') for signal in signals} - scopes
            for code in domains.intersection(DIRECT_SYMPTOMS):
                if not any(_asserted(part, term) for term in DIRECT_SYMPTOMS[code]):
                    domains.remove(code)
                    domains.add('other')
            for code in domains:
                duration = _duration(context)
                impact = IMPACT.search(context)
                significant = bool(impact and _asserted(context, impact.group()))
                frequent = bool(FREQUENT.search(context)) and not re.search(r'并非每天|没有每天|不是每天', context)
                weight = 3 if significant else 2 if duration >= 7 or frequent else 1
                previous = evidence.get(code, (0, 0))
                evidence[code] = max(previous, (weight, duration))
    confirmed = answers.get('symptomDomain')
    status = answers.get('symptomStatus')
    if confirmed in CORE and status == 'absent':
        clear.add(confirmed)
        evidence.pop(confirmed, None)
    elif confirmed in CORE and status == 'present':
        evidence.setdefault(confirmed, (1, 0))
    elif confirmed not in CORE:
        known = set(evidence).intersection(CORE)
        confirmed = next(iter(known)) if len(known) == 1 and len(evidence) == 1 else None
    if confirmed in evidence and status != 'unsure':
        duration = {'one_to_two_weeks': 7, 'two_weeks_or_more': 14}.get(answers.get('duration'), 0)
        weight = 3 if answers.get('functionalImpact') == 'significant' else 2 if (
            duration >= 7 or answers.get('frequency') == 'most_days') else 1
        evidence[confirmed] = max(evidence[confirmed], (weight, duration))
    return evidence, clear - evidence.keys()


def scale_weight(code, score):
    return sum(score >= lower for lower in CORE[code][1]) if code in CORE else 0


def _independent_days(records):
    # Keep the earliest observation of repeated content so reposting cannot extend its lifetime.
    independent = {}
    for row in sorted(records, key=lambda item: (item['date'], -item['weight'], -item['duration_days'], item['source_id'])):
        independent.setdefault(row['identity'], row)
    daily = {}
    for row in independent.values():
        day = row['date']
        rank = (row['weight'], row['duration_days'], row['at'], row['source_id'])
        previous = daily.get(day)
        if previous is None or rank > (previous['weight'], previous['duration_days'], previous['at'], previous['source_id']):
            daily[day] = row
    return sorted(daily.values(), key=lambda row: row['date'], reverse=True)


def evaluate(scales, records, *, has_scale, multimodal_count, has_safety):
    decisions = []
    for code, (label, _, _) in CORE.items():
        scale = scales.get(code)
        weight = scale_weight(code, scale['score']) if scale else None
        days = _independent_days(records.get(code, []))
        qualifying = [row for row in days if row['weight'] >= 2]
        impact = any(row['weight'] == 3 for row in qualifying)
        prolonged = any(row['duration_days'] >= 14 for row in qualifying)
        missing = []
        if scale is None:
            missing.append(f'缺少近期可复算的 {code} 作答')
        elif weight < 2:
            missing.append(f'{code} 未达到该维度的联合复核分界')
        if len(qualifying) < 2:
            missing.append('需要至少两天有持续性或明显生活影响的本人记录')
        level = 'unknown'
        if not missing:
            level = 'red' if weight == 3 and len(qualifying) >= 3 and impact and prolonged else 'orange'
        elif days or (weight or 0) > 0:
            level = 'yellow'
        elif weight == 0:
            level = 'green'
        reasons = []
        if scale:
            reasons.append(f'{code} {scale["score"]}/{scale["max_score"]} 分，{scale["severity"]}')
        if qualifying:
            reasons.append(f'近{WINDOW_DAYS}天有 {len(qualifying)} 天的本人记录支持{label}复核')
        elif days:
            reasons.append(f'本人描述了{label}方面的困扰')
        if impact:
            reasons.append('本人报告明显生活影响')
        if prolonged:
            reasons.append('本人确认困扰持续至少两周')
        if level == 'unknown':
            missing = [missing[0]]
        if level == 'orange':
            if weight != 3:
                missing.append('量表尚未达到优先复核分段')
            if len(qualifying) < 3:
                missing.append('优先复核需要至少三天有效记录')
            if not impact or not prolonged:
                missing.append('优先复核还需确认至少两周的持续时间和明显生活影响')
        valid_until = priority_until = None
        if level in ('orange', 'red'):
            date_limit = min(date.fromisoformat(scale['at'][:10]), date.fromisoformat(qualifying[1]['date']))
            valid_until = (date_limit + timedelta(days=WINDOW_DAYS)).isoformat()
        if level == 'red':
            priority_boundary = min(scale['at'][:10], qualifying[2]['date'],
                                    next(row['date'] for row in qualifying if row['weight'] == 3),
                                    next(row['date'] for row in qualifying if row['duration_days'] >= 14))
            priority_until = (date.fromisoformat(priority_boundary) + timedelta(days=WINDOW_DAYS)).isoformat()
        decisions.append({
            'code': code, 'label': label, 'level': level, 'scale': {**scale, 'weight': weight} if scale else None,
            'record_days': [{key: row[key] for key in ('date', 'source_id', 'weight', 'duration_days')} for row in days],
            'qualifying_days': len(qualifying), 'reasons': reasons, 'missing': missing if level != 'green' else [],
            'valid_until': valid_until, 'priority_until': priority_until,
        })
    order = ('unknown', 'green', 'yellow', 'orange', 'red')
    level = max((item['level'] for item in decisions), key=order.index)
    if level in ('unknown', 'green') and records.get('other'):
        level = 'yellow'
    if level == 'unknown' and (has_scale or multimodal_count >= MIN_ASSESSMENT_RECORDS):
        level = 'green'
    if level == 'green' and has_safety:
        level = 'yellow'
    return level, decisions

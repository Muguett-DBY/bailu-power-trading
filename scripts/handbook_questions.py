"""Rank Chinese questions against the handbook. Never infer a legal citation."""
import re
from collections import defaultdict
from math import log1p

if __package__:
    from .policy_text import ANNUAL_MARKET, MARKET_PARENT, PLACES, REGIONS, SPLIT_MARKETS, annual_topic_matches, canonical_area, fold, in_region
else:
    from policy_text import ANNUAL_MARKET, MARKET_PARENT, PLACES, REGIONS, SPLIT_MARKETS, annual_topic_matches, canonical_area, fold, in_region

# As in the desktop index, use adjacent Han characters, and score each term once per topic.
PLACES_RE = re.compile("|".join(sorted(set(PLACES.values()).union(REGIONS, ("长三角", "京津冀", "深圳")), key=len, reverse=True)))
REFERENCES = re.compile(r"[《》\[\]#]|附件|附表|附录|文号|原件|原文|号令|第[^，。！？]{1,10}[章节条页款项]|\d+号|[a-z]+-[a-z]+-|\d+\.\d+\.")
DEFINE = re.compile("什么是|是什么|意思|定义|含义")
DEFINITION = re.compile("定义|含义|概念|是什么")
CLASSIFY = re.compile("分类|哪几类|分几类|分为哪|有几种")
GENERIC_ACTIONS = {"核定", "核算", "计算", "确定", "办理", "执行", "处理", "确认", "判断", "估算", "测算"}
STOP = re.compile("什么时候|有没有|为什么|怎么回事|怎么|怎样|什么|如何|哪些|哪个|多少|多久|哪里|何时|是否|几个|几点|一下|意思"
                  "|请问|告诉我|帮我|给我|看看|了解|应该|应当|可以|一般|通常|主要|具体|相关|有关|关于|对于|之后|之前|以后|以前|时候"
                  "|都适用|帮忙|都是什么|什么情况|我们|你们|他们|它们|这个|那个|这些|那些|一样|内容|还是|或者|以及|就是|属于|需要|要求|解释|介绍|说明|查询|查看|一个")
DROP = str.maketrans("", "", "的是了吗呢吧呀么们就也又才而且或很把被给让从我你您它他")
YEAR_OR_VALUE = re.compile(r"(?<![0-9.])\d+(?:\.\d+)?(?:年|%|倍|天|小时|分钟|兆瓦时|千瓦时)?")
YEAR_PREFIX = re.compile(r"20\d\d年(?!度)")
SHORT_YEAR = re.compile(r"^(20\d{2})(?![年天日时分秒元倍万千亿兆度个户台号吨人])(?=[\u4e00-\u9fff])")
WORD = re.compile(r"[\u4e00-\u9fff]+|[a-z]+[0-9]*")


def terms_of(text):
    for word in WORD.findall(text):
        if word.isascii():
            yield word
        else:
            for i in range(len(word)-1):
                yield word[i:i+2]


def question_scope(text, region):
    text = canonical_area(text)
    places = set(PLACES_RE.findall(text))
    if region:
        places.add(region)
    # A province and one of its markets name one scope. A pair of sibling
    # markets can be compared, but unrelated provinces must stay separate.
    for market in tuple(places):
        if parent := MARKET_PARENT.get(market):
            places.discard(parent)
    if len(places) > 1:
        parent = MARKET_PARENT.get(next(iter(places)))
        if not parent or places != set(SPLIT_MARKETS[parent]) or region and region != parent:
            return None
        place = parent
    else:
        place = next(iter(places), "")
    subject = PLACES_RE.sub("", text)
    subject = re.sub(r"^(?:自治区|省|地区|区域)", "", subject)
    # 冀北2026用户侧偏差, but not 2026千瓦 or 2026号.
    if place:
        subject = SHORT_YEAR.sub(r"\1年", subject)
    return place, subject


def suggest(sections, requests, region, limit, day=""):
    """Supply related topics only for a single unanswered phrase, never for a list of required words."""
    questions, needed = [], set()
    for q, text in requests:
        if len(text) < 4 or REFERENCES.search(text):
            continue
        scope = question_scope(text, region)
        if scope is None:
            continue
        place, subject = scope
        subject = re.sub(r"(?<=\d)kv(?![a-z])", "千伏", subject)
        subject = re.sub("能报(?=多少|几|多大|多高)", "申报", subject)
        subject = re.sub(r"(?:要|能|得|需)?签(?:约)?(?=多少|几成|多大)|(?:怎么|怎样|如何)签(?=年度|月度|中长期)|签约率", "签约比例", subject)
        # Match years separately. Otherwise “2027年售电” produces the spurious bigram “年售”.
        content = YEAR_PREFIX.sub(" ", subject) if "年" in subject else subject
        cleaned = STOP.sub(" ", content.replace("包括", "包含")).translate(DROP)
        terms = set(terms_of(cleaned))
        if not terms or terms <= {"单位", "规则", "情况", "问题", "时间", "市场", "用户", "公司", "资料", "适用"}:
            continue
        numbers = set(YEAR_OR_VALUE.findall(subject))
        amounts = {n for n in numbers if not re.fullmatch(r"20\d\d年", n)}
        questions.append((q, terms, place, numbers, amounts, subject))
        needed.update(terms)
    if not questions:
        return

    topics, index = [], defaultdict(list)
    narrow = len(needed) < 50 and all(len(t) == 2 and not t.isascii() for t in needed)
    for path, line, title, body in sections:
        name = fold(title)
        keys, _, content = body.partition("\n")
        if not keys.startswith("关键词："):
            keys, content = "", body
        lead = name + " " + fold(keys)
        text = lead + " " + fold(content.partition("依据：")[0])
        local = PLACES_RE.match(name)
        area = PLACES.get(path.stem.removeprefix("province-"), local[0] if local else "")
        num = len(topics)
        topics.append((path, line, title, body, name, lead, text, area))
        matched = (t for t in needed if t in text) if narrow else needed.intersection(terms_of(text))
        for term in matched:
            index[term].append((num, 6 if term in name else 3 if term in lead else 1))

    weight = {t: log1p(len(topics)/len(entries)) for t, entries in index.items()}
    for q, terms, place, numbers, amounts, subject in questions:
        scores = defaultdict(float)
        hits = defaultdict(list)
        for term in sorted(terms):
            for i, factor in index.get(term, ()):
                scores[i] += weight[term] * factor
                hits[i].append(term)
        ranked = []
        defining, classifying = DEFINE.search(subject), CLASSIFY.search(subject)
        for i, score in scores.items():
            path, line, title, body, name, lead, text, area = topics[i]
            if place and not in_region(place, area or lead):
                continue
            if (numbers or day) and not annual_topic_matches(name, (subject,), day):
                continue
            if numbers:
                # A later trading year need not appear verbatim in a rule marked “2027年起”.
                period = ANNUAL_MARKET.match(name)
                required = amounts if period and period[2] else numbers
                if required and not required.issubset(YEAR_OR_VALUE.findall(text)):
                    continue
            if len(hits[i]) * 3 < len(terms) or not any(t in lead for t in hits[i]):
                continue
            # A shared verb alone cannot identify the subject of the rule.
            if all(t in GENERIC_ACTIONS for t in hits[i]):
                continue
            in_title = sum(t in name for t in hits[i])
            if place:
                score *= 1 + 2*in_title/len(terms)
            elif area:
                score *= .45 if in_title >= max(4, .7*len(terms)) else .24
            if "签约比例" in subject and ("签约比例" in lead or "签约率" in lead):
                score *= 1.6
            if defining and DEFINITION.search(name):
                score *= 1.55
            if classifying and ("分类" in lead or "划分" in name):
                score *= 1.4
            if subject in name or name in subject:
                score *= 1.5
            score /= .84 + .16 * len(text) / 260
            ranked.append((score, i))
        ranked.sort(key=lambda x: -x[0])
        if ranked and place in SPLIT_MARKETS and limit > 1:
            # Keep the strongest relevant match for each grid on the first screen.
            area = topics[ranked[0][1]][-1]
            peer = next((k for k, (_, i) in enumerate(ranked)
                         if topics[i][-1] in SPLIT_MARKETS[place] and topics[i][-1] != area), None)
            if peer is not None and peer >= 2:
                ranked.insert(1, ranked.pop(peer))
        for rank, (_, i) in enumerate(ranked[:limit]):
            yield q, -rank, topics[i][:4], topics[i][-1], hits[i]

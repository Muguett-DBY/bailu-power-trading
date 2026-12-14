"""Match policy numbers and clause ordinals consistently in public and user-imported text."""

import re
from unicodedata import normalize

PLACES = {
    "beijing": "北京", "tianjin": "天津", "hebei": "河北", "hebeinan": "河北南网", "jibei": "冀北", "shanxi": "山西",
    "neimenggu": "内蒙古", "mengxi": "蒙西", "mengdong": "蒙东", "liaoning": "辽宁", "jilin": "吉林",
    "heilongjiang": "黑龙江", "shanghai": "上海", "jiangsu": "江苏", "zhejiang": "浙江", "anhui": "安徽",
    "fujian": "福建", "jiangxi": "江西", "shandong": "山东", "henan": "河南", "hubei": "湖北", "hunan": "湖南",
    "guangdong": "广东", "guangxi": "广西", "hainan": "海南", "chongqing": "重庆", "sichuan": "四川",
    "guizhou": "贵州", "yunnan": "云南", "xizang": "西藏", "shaanxi": "陕西", "gansu": "甘肃", "qinghai": "青海",
    "ningxia": "宁夏", "xinjiang": "新疆", "nanfang": "南方区域",
}
REGIONS = ("华北", "华中", "华东", "东北", "西北", "南方")


EQUIVALENTS = tuple(zip("〇〔〕【】()（）［］﹝﹞０１２３４５６７８９％．，：／－", "零" + "[]" * 6 + "0123456789%.,:/-"))
HAS_EQUIVALENT = re.compile("[" + re.escape("".join(char for char, _ in EQUIVALENTS)) + "]")
# Some printed rules spell 103 as 一○三, not 一百零三. Preserve the heading in quotations.
DIGIT_LABELS = str.maketrans("零〇○一二三四五六七八九", "000123456789")
ARTICLE = re.compile(r"第([1-9][0-9]{0,3}|[一二三四五六七八九][零〇○一二三四五六七八九]{1,3})条")
ORDINAL = r"第[零〇○一二三四五六七八九十百千0-9]{1,10}条"
ITEM = r"第[零〇一二三四五六七八九十百千0-9]{1,10}项"
CITATION = "(?:" + ORDINAL + "|" + ITEM + ")"
SECTION = r"[1-9]\d?(?:\.[1-9]\d?){1,5}"
# A wrapped reference like “第 4.7.2 节一致。” belongs to the preceding text.
# A plain section number can also be followed by a title beginning with 节点.
SECTION_HEADING = re.compile(
    r"^(?:第[ \t]*(?=[0-9.]+[ \t]*[条节][ \t]))?(" + SECTION +
    r")(?:[ \t]*[条节])?[ \t]+(?:[\u4e00-\u9fff【“《（]|\d+[ \t]*[\u4e00-\u9fff])"
    r"(?!.*[.·]{3}(?:[ \t]*\d|$))", re.MULTILINE)
SHORT_NUMBER = re.compile(r"[0-9]{1,6}号令?")
# Optional locator from an archive page. Do not accept accounts, arbitrary query
# strings, private hosts or fragments, and never fetch a link during lookup.
PORTAL_URL = re.compile(
    r"https://(?:[a-z0-9-]+\.)+(?:sgcc\.com\.cn|gov\.cn|jspec\.com\.cn)"
    r"(?::\d{2,5})?/[a-z0-9._~%/-]+(?:\?fileId=[a-z0-9._%+=-]+)?", re.I | re.ASCII)
PLAIN_HAN = re.compile(r"(?!.*[零一二三四五六七八九十百千])[\u4e00-\u9fff]+")


def article(match):
    """Normalize user shorthand such as 第98条 to the printed legal ordinal."""
    number = match[1]
    if not number.isascii():
        number = number.translate(DIGIT_LABELS)
    label = ""
    for position, digit in enumerate(number):
        if digit != "0":
            if position and number[position - 1] == "0":
                label += "零"
            label += "零一二三四五六七八九"[int(digit)] + ("", "十", "百", "千")[len(number) - position - 1]
    return "第" + (label[1:] if label.startswith("一十") else label) + "条"


def fold(value):
    return fold_symbols("".join(value.split()))


def fold_symbols(value):
    text = value.casefold()
    # Short catalogue fields are usually clean. For long Chinese texts, replace
    # known variants directly rather than normalizing every Unicode code point.
    if len(text) >= 512 or HAS_EQUIVALENT.search(text):
        for char, replacement in EQUIVALENTS:
            text = text.replace(char, replacement)
    if "第" in text and "条" in text:
        text = ARTICLE.sub(article, text)
    return text


# A prior year's credit score may appear inside an annual trading rule.
ANNUAL_MARKET = re.compile(r"^[\u4e00-\u9fff]{2,4}(20\d{2})年(?!版|\d)(起?)")
ASKED_YEAR = re.compile(r"(?<!\d)(20\d{2})年")


def annual_topic_matches(name, terms, day):
    scope = ANNUAL_MARKET.match(name)
    if not scope:
        return True
    asked = ASKED_YEAR.findall("".join(terms))
    if scope[2] == "起":
        return (not day or day[:4] >= scope[1]) and (not asked or max(asked) >= scope[1])
    return (not day or day[:4] == scope[1]) and (not asked or scope[1] in asked)


SUPERSCRIPTS = re.compile(r"([⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁽⁾]+)")


def query_terms(words):
    phrase = " ".join(words)
    # NFKC unifies full-width references but would also turn Xi² into Xi2.
    if SUPERSCRIPTS.search(phrase):
        parts = SUPERSCRIPTS.split(phrase)
        parts[::2] = [normalize("NFKC", part) for part in parts[::2]]
        phrase = "".join(parts)
    else:
        phrase = normalize("NFKC", phrase)
    if "." in phrase:
        # Keep decimals in prices and dates intact. Only split attached references.
        phrase = re.sub(r"(?:(?<=号)的?\s*|第\s*)(" + SECTION + r")(?![\d.])(?:\s*[节条])?", r" \1 ", phrase)
        phrase = re.sub(r"(?<![\d.])(" + SECTION + r")\s*[节条]", r" \1 ", phrase)
        phrase = re.sub(r"(?<![\d.])(" + SECTION + r")\s+(?:的?原文|的?内容|怎么规定的?|是什么)[?？。!！]*\s*$", r"\1", phrase)
    phrase = re.sub(r"第\s*(\d{1,4})\s*条", r"第\1条", phrase)
    phrase = re.sub(r"第\s*\(([零〇一二三四五六七八九十百千0-9]+)\)\s*项", r"第\1项", phrase)
    phrase = re.sub(r"第\s*([1-9][0-9]{0,3})\s*项", lambda m: article(m)[:-1] + "项", phrase)
    phrase = re.sub(r"(?<=\d)\s+号", "号", phrase)
    # Strip only boilerplate immediately around a legal citation. Preserve
    # arbitrary qualifiers, names and dates as independent constraints.
    phrase = re.sub(r"(" + CITATION + r")(?:怎么规定的?|是怎么规定的|的?原文|的?内容|是什么)?[?？。!！]*\s*$", r"\1", phrase)
    phrase = re.sub(r"^(?:请问|请帮我查一下|查一下|请查阅|请查|查找|查询)\s*(?=.*(?:" + CITATION + r"|\d号))", "", phrase)
    # Publications with several annexes restart article numbers for each one.
    def annex(match):
        token = match[1]
        number = token if token.isdigit() else str("零一二三四五六七八九十".index(token))
        return " 附件" + number + " "
    phrase = re.sub(r"附件\s*([1-9]\d{0,2}|[一二三四五六七八九十])(?![\d一二三四五六七八九十百])(?:的)?", annex, phrase)
    if "号" in phrase:
        phrase = re.sub(r"(?<=\d号)(?!令)\s*的?(?=[\u4e00-\u9fff])", " ", phrase)
        phrase = re.sub(r"[?？。!！]+$", "", phrase)
    phrase = re.sub(r"(" + CITATION + r")(?:里的|中的|的)?(?=[^之\s])", r"\1 ", phrase)
    phrase = re.sub(r"(?<=\S)(?=" + CITATION + r"(?:\s|$))", " ", phrase)
    words = (fold(word.strip("《》")) for word in phrase.split())
    return list(dict.fromkeys(term for term in words if term))


# The two markets in each province have different issuers and settlement rules.
SPLIT_MARKETS = {"内蒙古": ("蒙东", "蒙西"), "河北": ("河北南网", "冀北")}
MARKET_PARENT = {market: p for p, markets in SPLIT_MARKETS.items() for market in markets}
AREA_VARIANTS = re.compile(r"内蒙(?:古(?:自治区)?)?([东西])部(?:地区)?|河北(?:省)?南部(?:电网|地区)?|河北省南网|内蒙(?![古东西])")


def canonical_area(text):
    def replace(m):
        if m[1]:
            return "蒙" + m[1]
        return "河北南网" if m[0].startswith("河") else "内蒙古"
    return AREA_VARIANTS.sub(replace, text)


def in_region(region, area):
    """An explicit market narrows a query. A parent may cover both member grids."""
    if not region or region in area:
        return True
    if region in SPLIT_MARKETS:
        left, right = SPLIT_MARKETS[region]
        return left in area or right in area
    return region in MARKET_PARENT and region in canonical_area(area)


def region_name(region):
    region = canonical_area(region.strip())
    detail = re.fullmatch(r"(?:(内蒙古)(?:自治区)?|(河北)省?)?(蒙[东西]|冀北|河北南网)(?:电网|地区|市场)?", region)
    if detail and (detail[1] or detail[2] or MARKET_PARENT[detail[3]]) == MARKET_PARENT[detail[3]]:
        return detail[3]
    if region.endswith("区域") and region[:-2] in REGIONS:
        return region[:-2]
    if region in ("新疆维吾尔自治区", "宁夏回族自治区", "广西壮族自治区"):
        return region[:2]
    return re.sub(r"(?<=..)(?:省|市|自治区)$", "", region)


def term_offset(text, term, start=0):
    at = text.find(term, start)
    if at > 0 and SHORT_NUMBER.fullmatch(term):
        while at > 0 and text[at - 1].isdigit():
            at = text.find(term, at + 1)
    return at


def same_line_offset(text, terms):
    """Advance only terms behind the latest matching paragraph."""
    positions = [term_offset(text, term) for term in terms]
    while (first := min(positions)) >= 0:
        last = max(positions)
        start = text.rfind("\n", first, last) + 1
        if not start:
            return first
        for i, at in enumerate(positions):
            if at < start:
                positions[i] = term_offset(text, terms[i], start)
    return -1


def match_offsets(text, groups, *, prefer=None):
    """Keep literal matches fast. Only format once for all the remaining groups."""
    groups = list(groups)
    plain = all(PLAIN_HAN.fullmatch(t) for group in groups for t in group)
    raw = text if plain else text.casefold()
    compact = lines = None
    for i, terms in enumerate(groups):
        # A participant may also appear in the filename. Prefer an explicit
        # reference in the paragraph over a hit inferred from that filename.
        if prefer and len(prefer[i]) > len(terms):
            joint = same_line_offset(raw, prefer[i])
            if joint >= 0:
                yield joint
                continue
        at = term_offset(raw, terms[0]) if len(terms) == 1 else same_line_offset(raw, terms)
        if at >= 0:
            yield at
            continue
        if len(terms) > 1:
            if lines is None:
                lines = "\n".join("".join(line.split()) for line in text.split("\n"))
                if not plain:
                    lines = fold_symbols(lines)
            joint = same_line_offset(lines, terms)
            if joint >= 0:
                yield original_offset(text, joint - lines.count("\n", 0, joint))
                continue
        if compact is None:
            if lines is not None:
                compact = lines.replace("\n", "")
            else:
                compact = "".join(text.split()) if plain else fold(text)
        at = term_offset(compact, terms[0])
        if at < 0 or any(term_offset(compact, term) < 0 for term in terms[1:]):
            yield -1
        else:
            yield original_offset(text, at)


def original_offset(text, offset):
    """Map a formatted match back to the original line."""
    start = 0
    for line in text.splitlines(keepends=True):
        width = len(fold(line))
        if offset < width:
            return start + next((m.start() for n, m in enumerate(re.finditer(r"\S", line)) if n == offset), 0)
        offset -= width
        start += len(line)
    return 0

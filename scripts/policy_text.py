"""Match policy numbers and clause ordinals consistently in public and user-imported text."""

import re
from unicodedata import normalize


EQUIVALENTS = tuple(zip("〇〔〕【】()（）［］﹝﹞０１２３４５６７８９％．，：／－", "零" + "[]" * 6 + "0123456789%.,:/-"))
HAS_EQUIVALENT = re.compile("[" + re.escape("".join(char for char, _ in EQUIVALENTS)) + "]")
ARTICLE = re.compile(r"第([1-9][0-9]{0,3})条")
ORDINAL = r"第[零〇一二三四五六七八九十百千0-9]{1,10}条"


def article(match):
    """Normalize user shorthand such as 第98条 to the printed legal ordinal."""
    number = match[1]
    label = ""
    for position, digit in enumerate(number):
        if digit != "0":
            if position and number[position - 1] == "0":
                label += "零"
            label += "零一二三四五六七八九"[int(digit)] + ("", "十", "百", "千")[len(number) - position - 1]
    return "第" + (label[1:] if label.startswith("一十") else label) + "条"


def fold(value):
    text = "".join(value.split()).casefold()
    # Short catalogue fields are usually clean. For long Chinese texts, replace
    # known variants directly rather than normalizing every Unicode code point.
    if len(text) >= 512 or HAS_EQUIVALENT.search(text):
        for char, replacement in EQUIVALENTS:
            text = text.replace(char, replacement)
    if "第" in text and "条" in text:
        text = ARTICLE.sub(article, text)
    return text


def query_terms(words):
    phrase = normalize("NFKC", " ".join(words))
    phrase = re.sub(r"第\s*(\d{1,4})\s*条", r"第\1条", phrase)
    phrase = re.sub(r"(?<=\d)\s+号", "号", phrase)
    phrase = re.sub(r"(?<=\S)(?=" + ORDINAL + r"(?:\s|$))", " ", phrase)
    words = (fold(word.strip("《》")) for word in phrase.split())
    return list(dict.fromkeys(term for term in words if term))


def region_name(region):
    region = region.strip()
    if region in ("新疆维吾尔自治区", "宁夏回族自治区", "广西壮族自治区"):
        return region[:2]
    return re.sub(r"(?<=..)(?:省|市|自治区)$", "", region)


def match_offset(text, terms):
    """Keep direct hits fast and map a formatted match back to its line in the original."""
    raw = text.casefold()
    if all(term in raw for term in terms):
        return raw.find(terms[0])
    compact = fold(text)
    if not all(term in compact for term in terms):
        return -1
    offset = compact.find(terms[0])
    start = 0
    for line in text.splitlines(keepends=True):
        width = len(fold(line))
        if offset < width:
            return start + next((m.start() for n, m in enumerate(re.finditer(r"\S", line)) if n == offset), 0)
        offset -= width
        start += len(line)
    return 0

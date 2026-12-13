"""Render common Word/WPS list labels while walking a document in reading order.

Uses python-docx parts already in memory. Chinese counters and level tracking
adapted from HKUDS/LightRAG (MIT). See NOTICE.md and licenses/LightRAG.txt.
"""
import re


W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
SLOT = re.compile(r"%([1-9])")
DIGITS = "零一二三四五六七八九"


def value(node, tag, default=None):
    el = node.find(W + tag)
    return el.get(W + "val") if el is not None else default


def counting(n):
    label = ""
    for position, char in enumerate(str(n)[::-1]):
        if char != "0":
            label = DIGITS[int(char)] + ("", "十", "百", "千")[position] + label
        elif label and not label.startswith("零"):
            label = "零" + label
    return label[1:] if label.startswith("一十") else label


def numeral(n, kind):
    if kind == "decimal":
        return str(n)
    if kind == "decimalZero":
        return f"{n:02}"
    if kind == "ideographTraditional" and 1 <= n <= 10:
        return "甲乙丙丁戊己庚辛壬癸"[n - 1]
    if kind in ("upperLetter", "lowerLetter") and 1 <= n <= 78:
        first = "A" if kind == "upperLetter" else "a"
        return chr(ord(first) + (n - 1) % 26) * ((n - 1) // 26 + 1)
    if kind in ("chineseCountingThousand", "japaneseCounting") and 1 <= n <= 9999:
        return counting(n)
    if kind in ("chineseCounting", "taiwaneseCounting") and 1 <= n <= 99:
        return counting(n)
    if kind == "ideographDigital" or kind in ("chineseCounting", "taiwaneseCounting") and n >= 100:
        return "".join("〇一二三四五六七八九"[int(d)] for d in str(n))
    return "〔编号见原件〕"


def props(p):
    num = p.find(f"{W}pPr/{W}numPr")
    return (value(num, "numId"), value(num, "ilvl")) if num is not None else (None, None)


def level(node, depth, default=None):
    base = default or ("decimal", f"%{depth+1}.", 1, depth, "tab", False)
    legal = node.find(W + "isLgl")
    return (value(node, "numFmt", base[0]), value(node, "lvlText", base[1]),
            int(value(node, "start", base[2])), int(value(node, "lvlRestart", base[3])),
            value(node, "suff", base[4]),
            legal.get(W + "val", "1") not in ("false", "0", "off") if legal is not None else base[5])


class WordLabels:
    """State belongs to one read, keyed by list instance and paragraph level."""

    def __init__(self, doc):
        from docx.opc.constants import RELATIONSHIP_TYPE as RT

        self.lists = {}
        self.counters = {}
        self.styles = {}
        root = next((rel.target_part.element for rel in doc.part.rels.values()
                     if rel.reltype == RT.NUMBERING and not rel.is_external), None)
        if root is None:
            return
        definitions = {}
        style_levels = {}
        for abstract in root.findall(W + "abstractNum"):
            key = abstract.get(W + "abstractNumId")
            levels = {}
            for node in abstract.findall(W + "lvl"):
                depth = int(node.get(W + "ilvl"))
                levels[depth] = level(node, depth)
                if style := value(node, "pStyle"):
                    style_levels[key, style] = depth
            definitions[key] = levels
        for num in root.findall(W + "num"):
            key = value(num, "abstractNumId")
            levels = definitions.get(key, {}).copy()
            for override in num.findall(W + "lvlOverride"):
                depth = int(override.get(W + "ilvl"))
                node = override.find(W + "lvl")
                if node is not None:
                    levels[depth] = level(node, depth, levels.get(depth))
                if depth in levels and (start := value(override, "startOverride")) is not None:
                    spec = levels[depth]
                    levels[depth] = (*spec[:2], int(start), *spec[3:])
            self.lists[num.get(W + "numId")] = (key, levels)
        self.style_levels = style_levels
        for style in doc.styles.element.findall(W + "style"):
            if style.get(W + "type") == "paragraph":
                self.styles[style.get(W + "styleId")] = (*props(style), value(style, "basedOn"))

    def label(self, p):
        if not self.lists:
            return ""
        ident, lvl = props(p)
        style = p.find(f"{W}pPr/{W}pStyle")
        name = base = style.get(W + "val") if style is not None else None
        seen = set()
        while base in self.styles and base not in seen and (ident is None or lvl is None):
            seen.add(base)
            inherited, depth, base = self.styles[base]
            ident, lvl = ident or inherited, lvl or depth
        if ident in (None, "0") or ident not in self.lists:
            return ""
        key, levels = self.lists[ident]
        depth = int(lvl) if lvl is not None else self.style_levels.get((key, name), 0)
        if depth not in levels:
            return ""
        kind, template, start, _, suffix, legal = levels[depth]
        seq = self.counters.setdefault(ident, {})
        # A one-based lvlRestart names the ancestor that resets this level.
        for child in list(seq):
            if child > depth and depth < levels[child][3]:
                del seq[child]
        seq[depth] = seq.get(depth, start - 1) + 1
        if kind == "none":
            return ""
        if kind == "bullet":
            return "• "

        def expand(match):
            slot = int(match[1]) - 1
            if slot > depth or slot not in levels:
                return ""
            fmt, _, initial, *_ = levels[slot]
            return numeral(seq.get(slot, initial), "decimal" if legal else fmt)

        return SLOT.sub(expand, template) + ("" if suffix == "nothing" else " ")

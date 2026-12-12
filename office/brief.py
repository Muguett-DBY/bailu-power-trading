"""Editable PowerPoint brief. Detailed evidence stays with the relevant slide."""

from decimal import Decimal
from pathlib import PureWindowsPath

from unicodedata import east_asian_width

INK = "0C403E"
FONT = "Microsoft YaHei"
HIGHLIGHTS = {"超差": ("A6361B", "FCE8DC"), "缺项": ("864800", "FFF0CC")}
CREAM, GREEN, MUTED, ORANGE = "FFFCF3", "BFE7CE", "496761", "FF986D"


def width(text):
    return sum(2 if east_asian_width(char) in "WF" else 1 for char in text)


def paint(fill, hex_color):
    from pptx.dml.color import RGBColor

    fill.solid()
    fill.fore_color.rgb = RGBColor.from_string(hex_color)


def line(slide, text, x, y, w, h, size, color=INK, *, bold=False, right=False, bg=None):
    from pptx.dml.color import RGBColor
    from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
    from pptx.util import Inches, Pt

    box = slide.shapes.add_textbox(*map(Inches, (x, y, w, h)))
    if bg:
        paint(box.fill, bg)
    frame = box.text_frame
    frame.vertical_anchor = MSO_ANCHOR.MIDDLE
    frame.margin_top = frame.margin_bottom = frame.margin_left = frame.margin_right = 0
    frame.word_wrap = False
    frame.auto_size = None
    paragraph = frame.paragraphs[0]
    paragraph.alignment = PP_ALIGN.RIGHT if right else PP_ALIGN.LEFT
    run = paragraph.add_run()
    text = " ".join(text.split())
    # Conservative width for mixed CJK, numbers and Latin. The original is in notes.
    extent = width(text)
    size = min(size, max(11, int(w * 116 / max(1, extent))))
    if extent * size > w * 116:
        text = text[:max(1, int(w * 56 / size) - 1)] + "…"
    run.text = text
    run.font.name, run.font.size, run.font.bold = FONT, Pt(size), bold
    run.font.color.rgb = RGBColor.from_string(color)


def page(deck, title, caption, notes, *, cover=False):
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    paint(slide.background.fill, INK if cover else CREAM)
    slide.notes_slide.notes_text_frame.text = notes
    accent = GREEN if cover else MUTED
    line(slide, title, .68, .38, 10.8, .62, 28, CREAM if cover else INK, bold=True)
    line(slide, f"{len(deck.slides):02}", 11.5, .38, 1.1, .62, 17, accent, bold=True, right=True)
    line(slide, "", .7, 1.18, 11.9, .02, 1, bg=accent)
    line(slide, caption, .7, 6.85, 11.9, .32, 12, accent)
    return slide


def amount(number, unit=""):
    number = Decimal(number)
    if unit == "元" and number.as_tuple().exponent > -2:
        return f"{number:,.2f}"
    return f"{number:,f}"


def source(item, key):
    value = item.get(key)
    ref = value or item.get(key + "_evidence")
    if not ref:
        return "—", "缺少记录"
    place = PureWindowsPath(ref["source"]).name
    if "cell" in ref:
        place += f"   /   {ref['sheet']}!{ref['cell']}"
    if "page" in ref:
        place += f"   /   第 {ref['page']} 页"
    return (amount(value["normalized"], item["unit"]) if value else "—"), place


def monthly_brief(deck, report):
    findings = report["_findings"]
    rows = report["tables"][0]["rows"]
    periods = sorted({item["period"] for item in findings if item["period"] != "月份待核"})
    period = "月份待核"
    if periods:
        period = periods[0] if len(periods) == 1 else f"{periods[0]}   至   {periods[-1]}"
    slide = page(deck, "白露    /    月度结算", "差额按账单减总表计算。原值、公式与来源见明细及各页备注。",
                 "\n".join([report["title"], period, *report["summary"], *report["notes"]]), cover=True)
    line(slide, report["title"], .65, 1.74, 11.9, 1.03, 53, CREAM, bold=True)
    line(slide, period, .7, 2.97, 11.9, .48, 19, GREEN)
    for i, (summary, color) in enumerate(zip(report["summary"], (GREEN, ORANGE, CREAM))):
        x = .7 + 4.06 * i
        label, number, unit = summary.split()
        line(slide, "", x, 4.12, 3.74, .045, 1, bg=color)
        line(slide, f"{label}    /    {unit}", x, 4.34, 3.7, .36, 16, color)
        line(slide, number, x - .06, 4.77, 3.78, 1.3, 73, color, bold=True)

    exceptions = [(item, row) for item, row in zip(findings, rows) if item["status"] != "match"]
    for start in range(0, len(exceptions), 2):
        batch = exceptions[start:start + 2]
        notes = "\n\n".join("\n".join(row) for _, row in batch)
        slide = page(deck, "待复核", "差额为正，表示账单高于总表。缺项用长横线表示，未按零计算。", notes)
        single = len(batch) == 1
        for i, (item, row) in enumerate(batch):
            top = 1.56 + i * 2.55
            color = HIGHLIGHTS[row[2]][0]
            line(slide, row[0] + "     /     " + row[1], .7, top, 6.15, .46, 20, bold=True)
            if single:
                if row[6]:
                    line(slide, f"容差   {row[6]} {item['unit']}", 7, top, 5.6, .46, 17, MUTED, right=True)
                if row[5]:
                    direction = "高" if Decimal(row[5]) > 0 else "低"
                    label = f"账单比总表{direction}   {amount(row[5].lstrip('-'), item['unit'])} {item['unit']}"
                else:
                    label = "缺项    /    " + row[7]
                line(slide, label, .65, 2.4, 12, 1.05, 43, color, bold=True)
                top = 3.68
            else:
                value = amount(row[5]) if row[5] else row[7]
                line(slide, f"{row[2]}    {value}", 6.95, top, 5.64, .46, 21, color, bold=True, right=True)
            for j, (key, label) in enumerate((("workbook", "总表"), ("pdf", "账单"))):
                number, ref = source(item, key)
                x = .7 + j * 6.2
                line(slide, label, x, top + .74, .8, .6, 16, MUTED)
                line(slide, number, x + .84, top + .68, 4.9, .7, 32, bold=True)
                line(slide, ref, x, top + 1.5, 5.75, .35, 14, MUTED)
            line(slide, "", .7, top + 2.17, 11.9, .015, 1, bg="BBD0C8")

    # Group by month and by field; do not merge rows whose month could not be read.
    monthly = {p: {} for p in periods}
    fields = {}
    for item, row in zip(findings, rows):
        if row[0] in monthly:
            monthly[row[0]][row[1]] = row
            fields[row[1]] = item["tolerance"]
    for col in range(0, len(fields), 3):
        names = list(fields)[col:col + 3]
        step = 10.05 / len(names)
        for start in range(0, len(periods), 12):
            months = periods[start:start + 12]
            batch = [monthly[m].get(name) for m in months for name in names]
            notes = "\n\n".join("\n".join(row) for row in batch if row)
            slide = page(deck, "逐月差额", "账单减总表    /    超差和缺项已标明，同一列按表头单位核对。", notes)
            line(slide, "结算月份", .7, 1.4, 1.82, .53, 15, MUTED, bold=True)
            for j, name in enumerate(names):
                line(slide, f"{name}   /   容差 {fields[name]}", 2.5 + j * step, 1.4, step - .12, .53, 15, MUTED, right=True)
            for i, m in enumerate(months):
                y = 2.0 + i * .385
                if not i % 2:
                    line(slide, "", .62, y, 12.05, .385, 1, bg="E9F1EA")
                line(slide, m, .7, y, 1.82, .38, 14)
                for j, name in enumerate(names):
                    row = monthly[m].get(name)
                    status = row[2] if row else "缺项"
                    text = "" if status == "一致" else status + "    "
                    if row and row[5]:
                        text += amount(row[5])
                    color = HIGHLIGHTS[status][0] if status in HIGHLIGHTS else INK
                    line(slide, text, 2.5 + j * step, y, step - .12, .38, 14, color, bold=status != "一致", right=True)


def slides(report, target):
    from pptx import Presentation
    from pptx.util import Inches

    deck = Presentation()
    deck.core_properties.title = report["title"]
    deck.slide_width, deck.slide_height = Inches(13 + 1/3), Inches(7.5)
    if "_findings" in report:
        monthly_brief(deck, report)
    else:
        title = report["title"]
        slide = page(deck, "白露    /    工作简报", "", title, cover=True)
        line(slide, title, .65, 2.63, 11.9, 1.45, 48, CREAM, bold=True)
        tables = [f"明细 {i} · {t['title']}" for i, t in enumerate(report["tables"], 1)]
        for heading, entries in (("摘要", report["summary"]), ("复核事项", report["notes"]),
                                 ("明细索引", tables), ("来源", report["sources"])):
            for first in range(0, len(entries), 4):
                items = entries[first:first + 4]
                slide = page(deck, heading, title, "\n\n".join(items))
                for i, item in enumerate(items):
                    y = 1.64 + 1.25 * i
                    line(slide, f"{first+i+1:02}", .7, y, 1, .62, 16, MUTED)
                    line(slide, item, 1.68, y, 10.9, .62, 22)
    deck.save(target)

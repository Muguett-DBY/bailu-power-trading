"""Build the official documents library used to verify the handbook.

    uv run --project office --locked --extra pdf-tools python -m scripts.build_documents

The sources are what scripts/fetch_cited_sources.py kept under
docs/research/sources while the handbook's quotes were checked: the page of
each address a topic cites and what it links to. Each becomes a document under
knowledge/documents/<省或区域>/ — a page with the text it shows, an attachment
with the text read from it — with its title, date and address at the top, and
knowledge/documents/catalogue.csv lists them. The place is read from the
handbook file that cites the address, else from the title, else from the site
it is on. A partial cache only appends new files. Re-read neither known
originals nor scans as source text. Compare the extracted body separately
from its source digest, then review new headings and dates against the original.
"""

import collections
import csv
import hashlib
import json
import re
import sys
import urllib.parse
from datetime import date
from pathlib import Path

from office.read_file import word
from scripts.fetch_cited_sources import ATTACHMENT, Text

ROOT = Path(__file__).resolve().parent.parent
SOURCES = ROOT / "docs" / "research" / "sources"
HANDBOOK_RESEARCH = ROOT / "docs" / "research" / "handbook"
LIBRARY = ROOT / "knowledge" / "documents"
LEAST = 400  # characters a document needs to be worth searching
FIELDS = ("文件", "标题", "省份或区域", "类型", "日期", "站点", "来源", "字数",
          "文号", "PDF页数", "原件SHA256", "附件地址", "转录提示", "正文SHA256", "OFD页数")
PAGE = re.compile(r"^## PDF 第 (\d+) 页$", re.M)
SCAN = "> 此页无可提取文字，请核对 PDF 原页。"
UNMAPPED = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ue000-\uf8ff\ufffd]+")

PLACES = {
    "beijing": "北京", "tianjin": "天津", "hebei": "河北", "hebeinan": "河北南网", "jibei": "冀北", "shanxi": "山西",
    "neimenggu": "内蒙古", "mengxi": "蒙西", "mengdong": "蒙东", "liaoning": "辽宁", "jilin": "吉林",
    "heilongjiang": "黑龙江", "shanghai": "上海", "jiangsu": "江苏", "zhejiang": "浙江", "anhui": "安徽",
    "fujian": "福建", "jiangxi": "江西", "shandong": "山东", "henan": "河南", "hubei": "湖北", "hunan": "湖南",
    "guangdong": "广东", "guangxi": "广西", "hainan": "海南", "chongqing": "重庆", "sichuan": "四川",
    "guizhou": "贵州", "yunnan": "云南", "xizang": "西藏", "shaanxi": "陕西", "gansu": "甘肃", "qinghai": "青海",
    "ningxia": "宁夏", "xinjiang": "新疆", "nanfang": "南方区域",
}
SITES = {
    "www.nea.gov.cn": "国家", "www.ndrc.gov.cn": "国家", "www.gov.cn": "国家", "www.miit.gov.cn": "国家",
    "hzj.nea.gov.cn": "华中区域", "henb.nea.gov.cn": "华北区域", "hbj.nea.gov.cn": "华北区域", "hdj.nea.gov.cn": "华东区域",
    "xbj.nea.gov.cn": "西北区域", "xjb.nea.gov.cn": "东北区域", "nfj.nea.gov.cn": "南方区域", "fjb.nea.gov.cn": "福建",
    "gsb.nea.gov.cn": "甘肃", "sdb.nea.gov.cn": "山东", "sxb.nea.gov.cn": "山西", "fgw.sh.gov.cn": "上海",
    "drc.gd.gov.cn": "广东", "fgw.fujian.gov.cn": "福建", "xjdrc.xinjiang.gov.cn": "新疆", "nyj.jl.gov.cn": "吉林",
    "drc.hlj.gov.cn": "黑龙江", "gxt.ln.gov.cn": "辽宁", "fgw.ln.gov.cn": "辽宁", "www.ln.gov.cn": "辽宁",
}
PROVINCES = sorted(set(PLACES.values()), key=len, reverse=True)
REGIONS = ("华北", "华中", "华东", "东北", "西北", "南方")
ADDRESS = re.compile(r"https?://[^\s\"'()<>（），。；、]+")
SITE_PREFIX = re.compile(r"^[^ _|-]{2,30}(?:发展和改革委员会|发展和改革委员|能源局|办公室|监管办|人民政府) - ")
TITLE_END = re.compile(r"\s*(?:[_＿]|\||---|——|—\s*—|<br\s*/?>|\]\s*[-—])\s*.*$")
NAMED = re.compile(r"细则|规则|通知|方案|办法|规定|机制|公告|指引|解读|结果|计划|函$")
HEADING = re.compile(r"^\d*\s*第[一二三四五六七八九十]+[章条节]")
# A line of the body that happens to end like a name: it begins mid-sentence or carries a comma.
NOT_A_TITLE = re.compile(r"^[，。、；：则的和及为按照各（(]|.*(，|。|；).*|.*[：:]$")
# A name that the text runs on from, into the first chapter or article.
RUNS_ON = re.compile(r"第[一二三四五六七八九十百]+[章条]")
# A table of contents opens with the name of what it lists.
CONTENTS = re.compile(r"^(.{4,40}?)目录")
# What a notice prints on one line that holds its whole text: the documents it
# prints right after its issuer and number, or the name an authority gives its
# own reading of a policy.
PRINTED = re.compile(r"^.{0,60}?关于印发《[^》]{4,70}》(?:《[^》]{4,70}》)*(?:（[^）]{1,20}）)?的通知")
CALLED = re.compile(r"^[^，。；：]{2,14}(?:委员会|能源局|监管办|监管局|人民政府)[^，。；：]{0,30}?(?:细则|规则|通知|方案|办法|规定|机制|公告|指引|解读)")
DATE_IN_ADDRESS = re.compile(r"/(?:t|P0)?(20\d{2})(?:[-/]?)(\d{2})(?:[-/]?)(\d{2})(?:_|\.)")
DATE_IN_TEXT = re.compile(r"(20\d{2})[-年](\d{1,2})[-月](\d{1,2})(?:日|\b)")
CRUMB = re.compile(r"^(当前位置|所在位置|现在位置|您的位置|首页|首页 /|/ |政务公开$)")
STAMPED = re.compile(r"^20\d{2}-\d{2}-\d{2}(?: \d{2}:\d{2})?(?:\s*来源[：:].*)?$|^(?:发布时间|发布日期|时间|日期)[：:]")
FONT_CONTROL = re.compile(r"^(?:Aa|字体[：:].*|[|｜]|[大中小] |大 中 小)$")
# What sites put under an article: ways to share or print it, and their own address.
FOOTER = re.compile(r"^(?:分享|打印|关闭|扫一扫|返回顶部|上一篇|下一篇|相关政策|相关解读|政策解读|留言|【打印】|【关闭】|字体[：:]"
                    r"|[|｜]$|[大中小]$|网站地图|办公地址|地址[：:]|主办单位|承办单位|技术支持|.*版权所有|.*ICP|.*邮编"
                    r"|.*网站标识码|.*公网安备)")


def cited_places() -> dict:
    """For each address, the places named by the province files whose topics cite it."""
    found = collections.defaultdict(set)
    for path in sorted(HANDBOOK_RESEARCH.glob("province-*.md")):
        place = PLACES.get(path.stem.removeprefix("province-"), "")
        text = path.read_text(encoding="utf-8")
        if "\n# 核验" not in text or not place:
            continue
        for line in text.partition("\n# 核验")[2].splitlines():
            if line.startswith("- 依据："):
                for one in ADDRESS.findall(line):
                    found[one].add(place)
    return found


def file_links(html: Path, address: str) -> dict[str, str]:
    """Use the same order as fetch_cited_sources.keep, including skipped files."""
    if not html.is_file():
        return {}
    page = Text()
    page.feed(html.read_text(encoding="utf-8", errors="replace"))
    links = {}
    for link in dict.fromkeys(page.links):
        url = urllib.parse.urljoin(address, link.strip())
        if ATTACHMENT.search(url) and url.rstrip("/") != address.rstrip("/"):
            suffix = Path(urllib.parse.urlsplit(url).path).suffix.lower()
            links[f"attachment-{len(links) + 1}{suffix}"] = url
    return links


def readable(line: str) -> bool:
    """Whether a line is words: at least half of it is Chinese, not symbols of a broken font."""
    letters = [one for one in line if one.strip()]
    chinese = sum(1 for one in letters if "\u4e00" <= one <= "\u9fff")
    return chinese * 2 >= len(letters)


def title_of(text: str) -> str:
    """The document's own name: the first of its first lines that reads as one,
    cut where its first chapter starts; a table of contents is named by what it
    lists. A text whose first line runs on from the name into the body is read
    for the name it prints."""
    lines = text.splitlines()
    for number, line in enumerate(lines[:14]):
        line = SITE_PREFIX.sub("", TITLE_END.sub("", line)).strip()
        if len(RUNS_ON.findall(line)) >= 2:
            if contents := CONTENTS.match(line):
                return contents.group(1)
            continue
        line = RUNS_ON.split(line, maxsplit=1)[0].strip()
        # A name printed over two lines: the first does not end like one, nor
        # like the letterhead of an authority.
        following = lines[number + 1].strip() if number + 1 < len(lines) else ""
        if line and len(line) < 20 and not line.endswith("文件") and not NAMED.search(line) and following \
                and len(line) + len(following) <= 90 and not NOT_A_TITLE.match(following) and NAMED.search(line + following):
            line += following
        if 5 <= len(line) <= 90 and readable(line) and not HEADING.match(line) and not CRUMB.match(line) \
                and not STAMPED.match(line) and not NOT_A_TITLE.match(line):
            return line
    opening = lines[0][:600] if lines else ""
    printed = PRINTED.match(opening)
    if printed:
        return printed.group(0)[printed.group(0).index("关于印发"):]
    called = CALLED.match(opening)
    return re.sub(r"^附件\s*\d*\s*[:：]?\s*", "", called.group(0)) if called else ""


def trimmed(text: str) -> str:
    """A page's text without the site's own lines around it."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    start = 0
    for number, line in enumerate(lines[:40]):
        if CRUMB.match(line) or line.startswith("/") or STAMPED.match(line):
            start = max(start, number + 1)
    while start < len(lines) and (FONT_CONTROL.match(lines[start]) or CRUMB.match(lines[start]) or not readable(lines[start])):
        start += 1
    end = len(lines)
    while end > start and FOOTER.match(lines[end - 1]):
        end -= 1
    return "\n".join(lines[start:end])


ARTICLE_IDS = {"detailContent", "content1", "ivs_content", "ContTextSize", "zoom", "Zoom", "zoomcon", "mainText"}
ARTICLE_CLASSES = {"TRS_Editor", "TRS_UEDITOR", "article_content", "article_con", "detaildata",
                   "show-detail", "bt-content", "wrapper_detail_text", "xl_content", "pages_content"}


def article_text(path: Path) -> str:
    """Parse the article container before resorting to plain-text extraction."""
    from lxml import html

    root = html.fromstring(path.read_text(encoding="utf-8"))
    for el in root.xpath("//script|//style|//noscript|//iframe|//nav|//header|//footer"):
        el.drop_tree()
    candidates = []
    for node in root.iter("div", "span", "article", "section"):
        if (node.tag == "article" or node.get("id") in ARTICLE_IDS
                or ARTICLE_CLASSES.intersection(node.get("class", "").split())):
            candidates.append(node)
    if not candidates:
        return ""
    article = max(candidates, key=lambda el: len(el.text_content().strip()))
    for tr in article.xpath(".//tr[not(.//tr)]"):
        cells = tr.xpath("./td|./th")
        if len(cells) > 1:
            for cell in cells[:-1]:
                cell.tail = " | "
            for cell in cells:
                cell.tag = "span"
    parser = Text()
    parser.feed(html.tostring(article, encoding="unicode", with_tail=False))
    parser.close()
    lines = [s for raw in (*parser.lines, "".join(parser.current)) if (s := " ".join(raw.split()))]
    if lines and lines[0].startswith("首页 /"):
        lines = trimmed("\n".join(lines)).splitlines()
    return "\n".join(lines)


def when(address: str, text: str) -> str:
    match = DATE_IN_ADDRESS.search(address) or DATE_IN_TEXT.search("\n".join(text.splitlines()[:25]))
    if match:
        try:
            return date(*map(int, match.groups())).isoformat()
        except ValueError:
            return ""
    return ""


def place_in(title: str) -> str:
    for name in PROVINCES:
        if name in title:
            return name
    for name in REGIONS:
        if name in title:
            return name + "区域"
    return ""


def layout_pdf(pages, start=1):
    """Keep physical page numbers, even for covers and scans without text."""
    blocks = []
    for n, value in enumerate(pages, start):
        lines = [UNMAPPED.sub("〔图符〕", line.strip()) for line in value.splitlines() if line.strip()]
        text = "\n".join(lines) if lines else SCAN
        blocks.append(f"## PDF 第 {n} 页\n\n{text}")
    return "\n\n".join(blocks)


def extract_pdf(path):
    from pypdfium2 import PdfDocument

    with PdfDocument(path) as book:
        for i in range(len(book)):
            page = book[i]
            layer = page.get_textpage()
            yield layer.get_text_bounded()
            layer.close()
            page.close()


def extracted(path: Path) -> str:
    if path.suffix.lower() == ".pdf":
        return layout_pdf(extract_pdf(path))
    paragraphs = []
    for block in word(path, 1, sys.maxsize, None)["blocks"]:
        if "text" in block:
            paragraphs.append(block["text"])
        else:
            paragraphs.extend("\t".join(row["cells"]) for row in block["rows"])
    return "\n".join(paragraphs).strip()


def safe(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", name).strip()[:60].rstrip(" .") or "未命名"


def describe(record, text):
    """Keep the original file digest separate from the searchable transcription."""
    record.update(字数=str(len(text)), 正文SHA256=hashlib.sha256(text.encode()).hexdigest(),
                  PDF页数=str(len(PAGE.findall(text)) or ""),
                  OFD页数=str(len(re.findall(r"^## OFD 第 \d+ 页$", text, re.M)) or ""))
    return record


def render_document(record, text):
    details = [record["省份或区域"], record["类型"], "来源：" + record["来源"],
               "日期：" + record["日期"] if record["日期"] else "日期未标注"]
    for key, label in (("文号", "文号"), ("附件地址", "附件"), ("原件SHA256", "原始文件 SHA-256"),
                       ("转录提示", "转录提示")):
        if record.get(key):
            details.append(f"{label}：{record[key]}")
    return "# " + record["标题"] + "\n\n" + " · ".join(details) + "\n\n" + text + "\n"


def write_catalogue(path, records):
    with path.open("w", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)


def main() -> None:
    """Append new originals only. A partial local source cache cannot replace the reviewed library."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    index = json.loads((SOURCES / "index.json").read_text(encoding="utf-8"))
    catalogue = LIBRARY / "catalogue.csv"
    records = []
    if catalogue.exists():
        with catalogue.open(encoding="utf-8", newline="") as stream:
            records.extend(csv.DictReader(stream))
    known = {r.get("原件SHA256") for r in records}
    known_text = {r.get("正文SHA256") for r in records}
    cited = cited_places()
    additions = []
    left = collections.Counter()
    for address, folder in sorted(index.items(), key=lambda item: int(item[1].split("-")[0])):
        source = SOURCES / folder
        if not source.is_dir():
            left["缺少本地资料"] += 1
            continue
        host = urllib.parse.urlsplit(address).hostname or ""
        attachments = sorted(p for p in source.iterdir() if p.suffix.lower() in (".pdf", ".docx"))
        page = source / "page.html"
        links = file_links(page, address) if attachments else {}
        if page.is_file():
            attachments.insert(0, page)
        for original in attachments:
            digest = hashlib.sha256(original.read_bytes()).hexdigest()
            if digest in known:
                continue
            if original == page:
                plain = source / "page.txt"
                text = article_text(page)
                raw = plain.read_text(encoding="utf-8") if plain.exists() else text
                text, name = text or trimmed(raw), title_of(raw)
                content = text
            else:
                text = extracted(original)
                raw = content = PAGE.sub("", text).replace(SCAN, "").strip()
                # Never use another attachment's name or a title quoted by a handbook topic.
                name = title_of(raw)
            if len(content) < LEAST or not readable(content[:3000]) or not name:
                left["需核对原件或标题"] += 1
                continue
            places = cited.get(address, set())
            place = "、".join(sorted(places)) if places else place_in(name) or SITES.get(host, "其他")
            body = "\n".join(line.rstrip() for line in text.splitlines()).strip()
            file = f"{place}/{safe(name)}-{digest[:10]}.md"
            row = describe(dict(文件=file, 标题=name, 省份或区域=place, 类型="网页" if original == page else "附件",
                                日期=when(address, raw), 站点=host, 来源=address, 原件SHA256=digest,
                                附件地址=links.get(original.name, "")), body)
            if row["正文SHA256"] in known_text:
                continue
            if "〔图符〕" in body:
                row["转录提示"] = "含未映射的图符，公式与参数须核对 PDF。"
            known.add(digest)
            known_text.add(row["正文SHA256"])
            additions.append((row, body))
    for row, body in additions:
        target = LIBRARY / row["文件"]
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(render_document(row, body))
        records.append(row)
    if additions:
        write_catalogue(catalogue, records)
    print(f"文库 {len(records)} 份，新增 {len(additions)} 份。", dict(left))


if __name__ == "__main__":
    main()

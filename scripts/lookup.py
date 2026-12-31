"""Find short, traceable leads across the installed policy and project libraries."""

import argparse
import json
import re
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from functools import cached_property, lru_cache
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urlsplit

if __package__:
    from . import knowledge_coverage as coverage
    from .policy_text import (
        CITATION,
        ORDINAL,
        PLACES,
        PLAIN_HAN,
        SECTION,
        SECTION_HEADING,
        SPLIT_MARKETS,
        annual_topic_matches,
        canonical_area,
        fold,
        in_region,
        query_terms,
        region_name,
        term_offset,
    )
    from .project_paths import deployment_project, user_store
else:
    import knowledge_coverage as coverage
    from policy_text import (
        CITATION,
        ORDINAL,
        PLACES,
        PLAIN_HAN,
        SECTION,
        SECTION_HEADING,
        SPLIT_MARKETS,
        annual_topic_matches,
        canonical_area,
        fold,
        in_region,
        query_terms,
        region_name,
        term_offset,
    )
    from project_paths import deployment_project, user_store

FRAMEWORK = Path(__file__).resolve().parents[1]
LABELS = {"registry": "版本登记", "official": "官方文库", "project": "项目资料", "handbook": "手册", "ecnote": "ECNote"}
HEADING = re.compile(r"^## (.+)$", re.MULTILINE)
NUMBER = re.compile(r"(?:[^\s\[\]]*\[(?:19|20)\d\d\]|[^\d\s]*(?:(?:19|20)\d\d年)?第?)?\d{1,6}号令?")
ANNEX = re.compile(r"附件\d+")
EDITION = re.compile(r"v[0-9]+(?:\.[0-9]+)+")
EDITION_SUFFIX = re.compile(r"》?\[?(?:试行)?(v\d+(?:\.\d+)+版?|\d+(?:\.\d+)+(?:修订)?版)\]?$")
CLAUSE = re.compile(ORDINAL)
LEGAL_REFERENCE = re.compile(CITATION)
SECTION_NUMBER = re.compile(SECTION)
REFERENCE = re.compile(CITATION + "|" + SECTION)
CHAPTER = re.compile(r"^[1-9]\d?\.?[ \t]+[\u4e00-\u9fff]")
NUMBERED_ITEM = re.compile(r"\[([零一二三四五六七八九十百千]+)\]")
SECTION_START = re.compile(r"^(?:第[零一二三四五六七八九十百千0-9]+[章节]|附件(?:$|[:：一二三四五六七八九十0-9])|附录)")


QUESTION = re.compile("怎么|什么|如何|怎样|为何|为什么|多少|多长|多久|多大|几[年月日天时成点个]|何时|哪|能否|可否|是否|请问|[?？吗呢]$")
VALIDITY = re.compile(
    r"(?:[，,]?)(?:的|现在|目前|是否|是不是|仍然|仍|还|已经|已|被|何时|什么时候|哪天|从哪天)*"
    r"(?:(?:生效|施行|废止|失效|有效|适用)(?:了?吗|了没|时间|日期|期(?:是多久|到哪天)?)?|"
    r"(?:到期|过期)了?(?:吗|还能用吗))$"
)
BUSINESS_DAY = re.compile(r"(?:在|截至|截止|到)?(20\d{2})[-年](\d{1,2})[-月](\d{1,2})日?(?:当日|当天|时|的)?")
SHORT_CITATION = re.compile(r"([一-龥]{2,24})(\d{1,6}号)")
DIRECT_FILE = re.compile(r"(?:\.(?:pdf|ofd|docx?|xlsx?|wps|zip|png|jpe?g)|/download)$", re.I)
TITLE_NUMBER = re.compile(r"\[([一-龥]+\[20\d{2}\]\d+号)(?:附件(\d+))?")


@dataclass(eq=False)
class Query:
    """One set of terms and its own ranking, shared only for the duration of this call."""

    terms: list[str]
    cited: dict
    numbers: tuple = ()
    unmapped_reference: bool = False
    unbound_clause: bool = False
    official_clause: bool = False
    results: list = field(default_factory=list)
    issues: list = field(default_factory=list)
    related: list = field(default_factory=list)
    scanned: bool = False
    missing_article: str = ""
    status_day: str | None = None

    @cached_property
    def plain(self):
        return all(PLAIN_HAN.fullmatch(term) for term in self.terms)


class Entry(NamedTuple):
    source: str
    title: str
    region: str
    issued: str
    key: str
    root: Path
    url: str
    chars: int = 0

    @property
    def path(self):
        return self.root / self.key if self.source == "official" else self.root / "docs" / f"{self.key}.md"


PRINT_HEADING = re.compile(r"^(?:第[零〇○一二三四五六七八九十百千0-9]+[章节条]|[（(][一二三四五六七八九十0-9]+[）)]|[①-⑳])")
IMPRINT = re.compile(r"^(?:(?:信息属性|信息公开选项|抄送)[：:]|[\u4e00-\u9fff]{2,40}(?:办公室|综合处|监管局)20\d\d年\d{1,2}月\d{1,2}日印发)")
PAGE_FOLIO = re.compile(r"^[-—–]\s*\d+\s*[-—–]$")
SECTION_TITLE = re.compile(r"^[一二三四五六七八九十百]+、[^。；：，]{1,32}$")
PRINT_FORMULA = re.compile(r"^(?:[a-zA-ZΔΣ][^。；：，]{0,42}(?: = | ≤ )|其中[：:])")
PRINTED_PAGE = re.compile(r"^## (PDF|OFD|原图) 第 (\d+) 页$", re.MULTILINE)
SENTENCE_END = ("。", "！", "？", "；")


class Passage(NamedTuple):
    text: str
    lower: str
    heading: str
    page: str
    unit: str
    number: int
    continuation: tuple = ()
    page_format: str = ""
    page_size: int = 0


def passages(text, first=1, sections=False):
    """Keep the start line of each passage. A PDF line break can split a word in two."""
    page, unit, heading = "", "", ""
    page_format = ""
    page_size = 0
    lines = text.splitlines()
    end = 0
    for i, value in enumerate(lines):
        if i < end:
            continue
        if value.startswith("## ") and (match := PRINTED_PAGE.match(value)):
            page_format, page = match.groups()
            continue
        if value.startswith("## [第 ") and (match := re.match(r"## \[第 (\d+) 页\]", value)):
            page, unit, heading = match[1], "", ""
            page_size = 50 if value.endswith("&size=50)") else 0
            continue
        if value.startswith("### [#U") and (match := re.match(r"### \[#(U\d+)\](.*)", value)):
            unit, heading = match[1], fold(match[2])
            continue
        if not value.strip() or value.startswith(("关键词：", "依据：", "# ", "> ")):
            continue
        value = value.strip()
        if page_format:
            if PAGE_FOLIO.match(value):
                continue
            end = i + 1
            while end < len(lines) and not value.endswith(SENTENCE_END):
                extra = lines[end].strip()
                if not extra or extra.startswith("#") or PRINT_HEADING.match(extra) or PAGE_FOLIO.match(extra):
                    break
                if PRINT_FORMULA.match(extra) or " = " in value or value == "附件":
                    break
                if sections and (SECTION_HEADING.match(extra) or CHAPTER.match(extra)):
                    break
                value += " " + extra if sections and end == i + 1 and SECTION_HEADING.match(value) else extra
                end += 1
        yield Passage(value, fold(value), heading, page, unit, i + first,
                      page_format=page_format, page_size=page_size)


def official_passages(path, sections=False):
    text = path.read_text(encoding="utf-8")
    payload = text.split("\n\n", 2)[-1]
    offset = text.count("\n", 0, len(text) - len(payload))
    parts = list(passages(payload, offset + 1, sections))
    for i, current in enumerate(parts[1:]):
        before = parts[i]
        if sections and (SECTION_HEADING.match(current.text) or CHAPTER.match(current.text)):
            continue
        if (current.page == before.page and SECTION_TITLE.fullmatch(before.text)
                and not PRINT_HEADING.match(current.text) and not SECTION_TITLE.fullmatch(current.text)):
            # Preserve the body's own starting line for a hit in the body alone.
            parts[i] = before._replace(text=before.text + " " + current.text)
        elif (current.page and current.page != before.page and not before.text.endswith(SENTENCE_END)
                and not PRINT_HEADING.match(current.text)):
            # Keep the next page as a separate hit. A phrase entirely on it must link there.
            parts[i] = before._replace(text=before.text + current.text, lower=before.lower + current.lower,
                                       continuation=(len(before.text), len(before.lower), current.page))
    return parts


def article_blocks(parts, *, items=False, sections=False):
    """Index whole articles once, stopping at the next heading even across printed pages."""
    groups = {}
    block = None
    for part in parts:
        if "条文锚点 #" in part.text or block and IMPRINT.match(part.lower):
            block = None
            continue
        if sections:
            if label := SECTION_HEADING.match(part.text):
                block = []
                groups.setdefault(label[1], []).append(block)
            elif CHAPTER.match(part.text) or SECTION_START.match(part.lower):
                block = None
        elif items and (label := NUMBERED_ITEM.match(part.lower)):
            block = []
            groups.setdefault("第" + label[1] + "项", block)
        elif label := CLAUSE.match(part.lower):
            block = []
            groups.setdefault(label[0], block)
        elif SECTION_START.match(part.lower) or block and part.unit != block[0].unit or items and SECTION_TITLE.match(part.text):
            block = None
        if block is not None:
            block.append(part)
    return groups


ARTICLE_WIDTH = 250


def article_excerpt(block):
    """Quote the beginning of one article, carrying the physical page break with it."""
    first = block[0]
    if len(first.text) >= 100:
        return (first,)
    if not first.page_format:
        if len(block) > 1 and first.text.endswith(("：", ":")) and block[1].page == first.page:
            first = first._replace(text=first.text + " " + block[1].text)
        return (first,)
    # A short lead-in may straddle two pages (e.g. “应申报：”). Its
    # continuation is already present, but the following subitems are not.
    text, boundary = first.text, first.continuation
    for part in block[2 if boundary else 1:]:
        if len(text) >= ARTICLE_WIDTH or "〔图符〕" in part.text or PRINT_FORMULA.match(part.text):
            text += "…"
            break
        if part.page != first.page:
            if boundary and part.page != boundary[2]:
                break
            boundary = boundary or (len(text) + 1, len(first.lower), part.page)
        if part.continuation:
            # The next page is already present in this passage and also indexed independently.
            if boundary:
                text += " " + part.text[:part.continuation[0]]
            else:
                boundary = (len(text) + 1 + part.continuation[0], len(first.lower), part.continuation[2])
                text += " " + part.text
            break
        text += " " + part.text
    return (first._replace(text=text, continuation=boundary),)


def excerpt(text, terms, aliases=(), *, item=None):
    best, line, where = None, "", None
    for part in (passages(text) if isinstance(text, str) else text):
        lower, heading = part.lower, part.heading
        if part.continuation and not any(0 <= lower.find(t) < part.continuation[1] for t in terms):
            continue
        score = (sum(t in lower or t in heading for t in terms),
                 sum(heading.startswith(t) or (t.startswith("第") and lower.startswith(t)) for t in terms),
                 "pageref" not in lower and "_toc" not in lower,
                 sum(alias in lower for alias in aliases))
        if best is None or score > best:
            best, line, where = score, part.text, part
            if score[1] == len(terms) and not heading and not aliases:
                break
    if not line or (item is not None and best[0] == 0):
        return ""
    page, unit, number = where.page, where.unit, where.number
    if item is not None and page and unit:
        item["location"] = f"第 {page} 页 · {unit}"
        size = f"&size={where.page_size}" if where.page_size else ""
        item["url"] += f"?page={page}{size}#{unit}"
    if item is not None and item.get("source") == "official":
        item["line"] = number
        if page:
            item["location"] = f"{where.page_format} 第 {page} 页"
    lower = line.lower()
    at = min((i for term in terms if (i := lower.find(term)) >= 0), default=-1)
    if at < 0:
        compact = fold(line)
        pos = min((i for term in terms if (i := compact.find(term)) >= 0), default=0)
        at = next((m.start() for i, m in enumerate(re.finditer(r"\S", line)) if i == pos), 0)
    width = 160 if page and not unit else 140
    if item is not None and item.get("source") == "official" and any(REFERENCE.fullmatch(t) for t in terms):
        width = ARTICLE_WIDTH
    start = max(0, min(at - 34, len(line) - width))
    if item is not None and where.continuation and start + width > where.continuation[0]:
        item["through_page"] = where.continuation[2]
    return ("…" if start else "") + line[start:start + width] + ("…" if len(line) > start + width else "")


def version_status(record, day):
    if record.get("kind") == "征求意见稿":
        return "征求意见稿，不能作为生效依据"
    as_of = day or record["checked_on"]
    if record.get("repealed_on") and as_of >= record["repealed_on"]:
        return "已到登记废止日"
    if record.get("review_on") and as_of >= record["review_on"]:
        return record["review_note"]
    if record.get("effective_on", "") > as_of:
        return "尚未施行" if day else "截至核验日尚未施行"
    if record.get("original_end_on") and as_of >= record["original_end_on"]:
        return "原定有效期最后一日" if as_of == record["original_end_on"] else "已过原定届满日，续行依据待核"
    if not record.get("effective_on") and (record.get("issued_on") or record.get("published_on", "")) > as_of:
        return "早于已登记的发文日期，需复核"
    if day and day > record["checked_on"]:
        return "晚于核验日，需复核"
    return "适用范围及后续修订待核"


def number_aliases(value):
    """Match a complete document number, including the two common positions of 令."""
    number = fold(value)
    if not number:
        return ()
    aliases = [number]
    if tail := re.search(r"(\d+)号令?$", number):
        seq = tail[1] + "号"
        aliases.append(seq)
        if "令" in number:
            prefix = number[:tail.start()].removesuffix("第").replace("令", "")
            issuer = re.sub(r"\d{4}年$", "", prefix)
            date_part = prefix[len(issuer):]
            aliases.extend((seq + "令", "第" + seq + "令", "令第" + seq, "第" + seq,
                            date_part + "第" + seq + "令", date_part + "第" + seq,
                            prefix + "第" + seq + "令", issuer + "令" + date_part + "第" + seq,
                            issuer + "令第" + seq))
    return aliases


def citation_index(records, official):
    """Map exact titles, numbers and archive IDs to their sources once for the query batch."""
    index = defaultdict(dict)

    def add(key, identifiers):
        aliases = tuple(filter(None, identifiers))
        label = "\n".join(aliases)
        for name in aliases:
            index[name][key] = label

    for row in records:
        title = fold(row["title"])
        short = re.sub(r"\[20\d\d年?(?:\d{1,2}月)?(?:修订)?版\]$", "", title)
        annex = f"附件{row['attachment_no']}" if row.get("attachment_no") else ""
        aliases = tuple(map(fold, row.get("aliases", ())))
        # A revision mentioned in a source note or a repeal clause does not
        # identify this file. Use its own title, aliases and registered path.
        editions = dict.fromkeys(EDITION.findall("\n".join((title, *aliases, row.get("local_document", "").lower()))))
        add(row["id"], (fold(row["id"]), title, short if short != title else "", annex, *editions,
                        short.removesuffix("[试行]") if short.endswith("[试行]") else "",
                        *number_aliases(row.get("number", "")), *aliases,
                        *map(fold, row.get("citation_aliases", ())), *map(fold, row.get("archive_ids", ()))))
    registered = {row["local_document"] for row in records if row.get("local_document")}
    registered_numbers = {fold(row["number"]) for row in records if row.get("local_document") and row.get("number")}
    for key, row in official.items():
        if key not in registered:
            # An announcement may carry the same number as a registered attachment, but has no articles.
            number = fold(row.get("文号", ""))
            aliases = () if number in registered_numbers else number_aliases(number)
            add(key, (fold(row["标题"]), *aliases))
    return index


def edition_key(row):
    # A regulator can rename the rule when a new edition takes effect.
    return row["province"], row.get("edition_family", row["title"])


def date_preferences(records, day):
    """A date can select one edition. Without one, the check date is only a ranking hint."""
    editions = defaultdict(list)
    for row in records:
        editions[edition_key(row)].append(row)
    changes = {}
    for group in editions.values():
        if len(group) == 1:
            continue
        as_of = day or max(row["checked_on"] for row in group)
        for row in group:
            after = row.get("effective_on") or row.get("issued_on") or row.get("published_on", "")
            if (after <= as_of <= row.get("original_end_on", as_of)
                    and not any(row.get(key) and as_of >= row[key] for key in ("repealed_on", "review_on"))):
                for key in (row["id"], row.get("local_document"), *row.get("archive_ids", ())):
                    if key:
                        changes[key] = 40
    return changes


def versions(records, terms, region, day, cited):
    by_id = {r["id"]: r for r in records}
    for row in records:
        area = row["province"] + "\n" + row.get("market_region", "")
        if not in_region(region, area) or (cited and row["id"] not in cited):
            continue
        extra = (row["id"], row.get("number", ""), row["category"], row["issuer"], area,
                 *row.get("aliases", ()), *row.get("archive_ids", ()))
        text = "\n".join(map(fold, (row["title"], *extra)))
        if row["id"] in cited:
            text += "\n" + cited[row["id"]] + "\n" + fold(row["basis"])
        if not all(term in text for term in terms):
            continue
        result = {"source": "registry", "id": row["id"], "title": row["title"], "region": row["province"],
                  "url": row["source_url"], "status": version_status(row, day), "excerpt": row["basis"]}
        for key in ("number", "attachment_no", "effective_on", "repealed_on", "original_end_on", "checked_on", "evidence_url"):
            if row.get(key):
                result[key] = row[key]
        if row.get("source_note"):
            result["warnings"] = [row["source_note"]]
        if local := row.get("local_document"):
            result["path"] = f"knowledge/documents/{local}"
        if row.get("related"):
            result["related"] = [target["title"] if target.get("number") == row.get("number")
                                 else target.get("number") or target["title"]
                                 for target in (by_id[key] for key in row["related"])]
        exact = any(term == fold(item) for term in terms
                    for item in (row["id"], row["title"], row.get("number", ""), *row.get("aliases", ())))
        score = 140 if exact or row["id"] in cited else 98
        if row["id"] in cited and any(REFERENCE.fullmatch(t) for t in terms):
            # A version note may cite the requested clause. Keep the actual article first.
            score = 100
        yield score, row.get("effective_on", row.get("issued_on", "")), result


@lru_cache(maxsize=64)
def _handbook_text(path, modified, size):
    return path.read_text(encoding="utf-8")


def sections(folder, region, terms=()):
    """Read and normalize one file at a time, sharing its sections across requests."""
    for path in sorted(folder.glob("*.md")):
        province = PLACES.get(path.stem.removeprefix("province-"))
        if region and province and not in_region(region, province):
            continue
        stat = path.stat()
        text = _handbook_text(path, stat.st_mtime_ns, stat.st_size)
        if region and not province and not in_region(region, text):
            continue
        if terms and not body_matches(text, terms):
            continue
        headings = list(HEADING.finditer(text))
        file_scope = in_region(region, province or text.partition("\n")[0])
        previous, line = 0, 1
        for i, heading in enumerate(headings):
            start = heading.start()
            line += text.count("\n", previous, start)
            previous = start
            body = text[heading.end():headings[i + 1].start() if i + 1 < len(headings) else None].strip()
            title = heading[1].strip()
            if not file_scope and not in_region(region, title) and not in_region(region, body):
                continue
            yield path, line, title, body


def topic(path, line, title, body):
    keywords = body.partition("\n")[0]
    aliases = [fold(s) for s in keywords[4:].split("、")] if keywords.startswith("关键词：") else []
    item = {"source": "handbook", "title": title, "path": f"knowledge/handbook/{path.name}",
            "line": line, "_section": (body, aliases)}
    basis = " ".join(s[3:].strip() for s in body.splitlines() if s.startswith("依据："))
    if basis:
        item["basis"] = basis
        if "1217号" in basis and title != "规则的时效":
            item["original_end_on"] = "2026-10-15"
            item["status"] = "试行版口径，需核对该账期执行依据"
    return item


def handbook(folder, queries, region, *, literal=False, day=""):
    if not queries:
        return
    for path, line, title, body in sections(folder, region, queries[0].terms if len(queries) == 1 else ()):
        normal_title = fold(title)
        section = normal_title + " " + fold(body)
        matches = [q for q in queries if all(t in section for t in q.terms)
                   and all(term_offset(section, t) >= 0 for t in q.numbers)]
        if not matches:
            continue
        item = topic(path, line, title, body)
        aliases = item["_section"][1]
        lead = normal_title + " " + " ".join(aliases)
        for q in matches:
            terms = q.terms
            if not literal and not annual_topic_matches(normal_title, terms, day):
                continue
            score = 48 + 22 * sum(t in lead for t in terms) / len(terms)
            if all(t in normal_title for t in terms):
                score += 15
            if title and normal_title in terms:
                score += 15
            if path.stem == "glossary" and all(t in aliases for t in terms):
                score += 25
            if not region and path.stem.startswith("province-"):
                score -= 8
            q.results.append((score, "", item.copy()))


def project_documents(project, queries, region, limit, day):
    store = user_store(project, ".bailu-knowledge", "项目知识库")
    if not store.is_dir():
        return
    if __package__:
        from .project_knowledge import find_sources_many
    else:
        from project_knowledge import find_sources_many
    groups = find_sources_many(store, [q.terms for q in queries], region=region, limit=limit, day=day)
    for q, (records, problems) in zip(queries, groups):
        q.issues.extend(problems)
        for record in records:
            item = {key: record[key] for key in ("title", "path", "region", "effective_date", "indexing", "location", "excerpt")
                    if record.get(key)}
            item["source"] = "project"
            if day and not record["effective_date"]:
                item["status"] = "项目未标注施行日期，适用性待核"
            order = (record["effective_date"] or "0000-00-00") + "/" if day else ""
            q.results.append((88 if "excerpt" in item else 96, order + record["imported_at"], item))


def _archive_row(row, root):
    key = row["id"]
    meta = "\n".join((key.lower(), fold(row["doc_no"]), row["category"], row["publisher"].lower()))
    entry = Entry("ecnote", row["title"], row["province"], row["date"], key, root,
                  coverage.ARCHIVE_URL + key, row.get("chars", 0))
    return entry, meta, fold(row["title"])


@lru_cache(maxsize=1)
def _bundled_catalogue(path, modified, size):
    """Reuse public metadata across bot requests. Never cache a project's overlay."""
    entries, verified = {}, set()
    for row in json.loads(path.read_text(encoding="utf-8")):
        key = row["id"]
        if not coverage.ARCHIVE_ID.fullmatch(key) or key in entries:
            raise ValueError(f"ECNote 文档 ID 无效或重复：{key}")
        entries[key] = _archive_row(row, path.parent)
        if row.get("pages"):
            verified.add(key)
    return entries, verified


def catalogues(knowledge, snapshot, sources, issues, only=None, official=None):
    if "official" in sources:
        for row in official.values():
            if only is not None and row["文件"] not in only:
                continue
            entry = Entry("official", row["标题"], row["省份或区域"], row["日期"], row["文件"],
                          knowledge / "documents", row["来源"])
            yield entry, row["站点"] + "\n" + row.get("文号", ""), fold(row["标题"])
    if "ecnote" in sources and (only is None or any(coverage.ARCHIVE_ID.fullmatch(k) for k in only)):
        bundled = knowledge / "ecnote"
        path = bundled / "index.json"
        stat = path.stat()
        base, verified = _bundled_catalogue(path, stat.st_mtime_ns, stat.st_size)
        seen = set()
        if snapshot != bundled and (snapshot / ".sync-change/.ready").exists():
            issues.append("项目快照更新中断，暂用内置快照。请运行 ecnote_sync.py --update。")
        elif snapshot != bundled and (snapshot / "index.json").is_file():
            available = coverage.archive_ids(snapshot)
            incomplete = invalid = 0
            try:
                rows = json.loads((snapshot / "index.json").read_text(encoding="utf-8"))
                if not isinstance(rows, list):
                    raise ValueError("索引应为数组")
            except (OSError, ValueError) as exc:
                issues.append(f"项目 ECNote 索引无法读取，已使用内置快照。{exc}")
                rows = []
            for row in rows:
                key = row.get("id") if isinstance(row, dict) else None
                if not isinstance(key, str) or not coverage.ARCHIVE_ID.fullmatch(key):
                    invalid += 1
                    continue
                if key in seen or (only is not None and key not in only):
                    continue
                if key not in available:
                    incomplete += 1
                    continue
                if key in verified and not row.get("pages"):
                    continue
                if (not isinstance(row.get("chars", 0), int) or
                        not all(isinstance(row.get(k), str) for k in ("title", "province", "date", "doc_no", "category", "publisher"))):
                    invalid += 1
                    continue
                seen.add(key)
                yield _archive_row(row, snapshot)
            if incomplete:
                issues.append(f"项目快照缺少 {incomplete} 份正文，已查内置副本。请运行 ecnote_sync.py --update。")
            if invalid:
                issues.append(f"项目 ECNote 索引有 {invalid} 条记录字段不全或 ID 无效，已跳过并查内置副本。")
        if not seen and only is None:
            yield from base.values()
        else:
            for key, entry in base.items():
                if key not in seen and (only is None or key in only):
                    yield entry


def body_text(path, source):
    text = path.read_text(encoding="utf-8")
    if source == "ecnote":
        return coverage.archive_payload(text)
    payload = text.split("\n\n", 2)[-1]
    return PRINTED_PAGE.sub("", payload) if "## " in payload else payload


class Library:
    """A short-lived view of the selected sources. No data survives the query batch."""

    def __init__(self, knowledge, sources, day):
        self.knowledge = knowledge
        self.sources = sources
        self.day = day
        registry = {}
        if sources.intersection(("registry", "ecnote", "official")):
            registry = json.loads((knowledge / "policy_registry.json").read_text(encoding="utf-8"))
        records = registry.get("documents", [])
        self.originals = registry.get("originals", {})
        self.records = records
        self.by_id = {r["id"]: r for r in records}
        self.volumes = [r for r in records if r.get("kind") == "合订目录"]
        self.regions = {r["province"] for r in records}
        self.regions.update(r["market_region"] for r in records if r.get("market_region"))
        self.by_path = {r["local_document"]: r for r in records if r.get("local_document")}
        self.archive_refs = {r["id"] for r in records if r.get("archive_ids")}
        self.registered = {key: r["id"] for r in records for key in r.get("archive_ids", ())}
        self.official_refs = {r["id"] for r in self.by_path.values()}
        self.registered.update({key: r["id"] for key, r in self.by_path.items()})
        self.preferences = date_preferences(records, day)
        self.official = {}
        if "official" in sources:
            rows = coverage.catalogue(knowledge / "documents" / "catalogue.csv")
            self.official = {row["文件"]: row for row in rows}
            self.regions.update(row["省份或区域"] for row in rows)
        self.printed = lru_cache(maxsize=8)(official_passages)

        @lru_cache(maxsize=8)
        def read_archive(path):
            return path.read_text(encoding="utf-8")

        evidence = None

        @lru_cache(maxsize=8)
        def verified(root, key, chars):
            nonlocal evidence
            if evidence is None:
                evidence = json.loads((knowledge / "ecnote/evidence.json").read_text(encoding="utf-8"))
            return coverage.archive_evidence(knowledge, key, root, records=records, evidence=evidence, chars=chars,
                                             text=read_archive(root / "docs" / (key + ".md")))

        self.read_archive = read_archive
        self.verified = verified

    @cached_property
    def citation_catalogue(self):
        # A registry-only hit can still have an attachment in the official
        # catalogue. Do not add extra hits or change the search scope.
        if "official" in self.sources:
            return self.official
        path = self.knowledge / "documents" / "catalogue.csv"
        return {row["文件"]: row for row in coverage.catalogue(path)} if path.is_file() else {}

    def citation(self, row, item=None):
        """One publishable reference. evidence_url may concern a different rule."""
        item = item or {}
        original = self.citation_catalogue.get(row.get("local_document"), {})
        source = original.get("来源", "")
        page = row["source_url"]
        attachment = item.get("attachment_url") or original.get("附件地址")
        if DIRECT_FILE.search(urlsplit(page).path):
            # The catalogue may pair the official download with a public
            # mirror used for transcription. Cite the official download.
            attachment = page
            page = source if not DIRECT_FILE.search(urlsplit(source).path) else ""
        elif DIRECT_FILE.search(urlsplit(source).path):
            attachment = source
        if (item.get("source") == "official" and attachment and
                item["url"].partition("#")[0] == attachment.partition("#")[0]):
            attachment = item["url"]
        title = row["title"]
        if not title.startswith("《"):
            title = f"《{title}》"
        if row.get("number"):
            title += f"（{row['number']}）"
        links = [f"[官方发布页]({page})" if page else "官方发布页待核"]
        if attachment:
            links.append(f"[附件{row.get('attachment_no', '')}]({attachment})")
        elif row.get("attachment_no"):
            links.append(f"附件{row['attachment_no']}直链待核")
        if item.get("continuation_url"):
            links.append(f"[接页]({item['continuation_url']})")
        return title + " " + " · ".join(links)

    @cached_property
    def handbook_references(self):
        records = self.records
        path = self.knowledge / "policy_registry.json"
        if not records and path.is_file():
            records = json.loads(path.read_text(encoding="utf-8"))["documents"]
        # The catalogue also contains original notices not yet in the register.
        known = {r.get("local_document") for r in records}
        extra = ({"id": path, "local_document": path, "title": r["标题"],
                  "source_url": r["来源"], "number": r["文号"]}
                 for path, r in self.citation_catalogue.items() if path not in known)
        names = defaultdict(list)
        for row in (*records, *extra):
            title = fold(row["title"])
            names[title if title.startswith("《") else f"《{title}》"].append(row)
            number = fold(row.get("number", ""))
            if re.search(r"\[20\d{2}\]\d+号$", number):
                if row.get("attachment_no"):
                    number += f"附件{row['attachment_no']}"
                names[number].append(row)
        return names

    def citations_for(self, item):
        source = item["source"]
        if source == "handbook" and item.get("basis"):
            basis = fold(item["basis"])
            matches = []
            for name, rows in self.handbook_references.items():
                i = basis.find(name)
                if i < 0:
                    continue
                tail = basis[i + len(name):]
                if name.startswith("《"):
                    if explicit := TITLE_NUMBER.match(tail):
                        rows = [r for r in rows if (not r.get("number") or fold(r["number"]) == explicit[1])
                                and (not explicit[2] or str(r.get("attachment_no")) == explicit[2])]
                elif tail[:1].isdigit() or tail.startswith("附件"):
                    continue
                elif title := re.search(r"(《([^《》]+)》)\[$", basis[:i]):
                    # An exact title above already checked its number and annex.
                    # A shorter title may identify one rule in a shared notice.
                    if title[1] in self.handbook_references:
                        continue
                    rows = [r for r in rows if title[2] in fold(r["title"])]
                if len(rows) == 1:
                    matches.append((i, rows[0]))
            found = {}
            for _, row in sorted(matches, key=lambda pair: pair[0]):
                found[row["id"]] = row
            if keys := [key for key, row in found.items() if "checked_on" in row]:
                item["citation_ids"] = keys
            return [self.citation(row) for row in found.values()]
        if source in {"registry", "official", "ecnote"}:
            key = item["id"] if source == "registry" else item.get("registry_id")
            if key in self.by_id:
                return [self.citation(self.by_id[key], item)]
            if source == "official":
                return [self.citation({**item, "source_url": item["url"]}, item)]
        return []

    @cached_property
    def revisions(self):
        """Resolve each amended article independently. Never renumber untouched articles."""
        result = {}
        for row in sorted((r for r in self.records if r.get("amends")), key=lambda r: r["effective_on"]):
            for number, change in row["article_changes"].items():
                ordinal = fold(f"第{number}条")
                result[row["id"], ordinal] = row, change
                if row["effective_on"] <= (self.day or row["checked_on"]):
                    result[row["amends"], ordinal] = row, change
        return result

    def revised_article(self, revision, ordinal, filters):
        """Use the reviewed lines in the notice, which also quotes the superseded text."""
        row, change = revision
        key = row["local_document"]
        start = change["line"]
        end = change.get("through", start)
        block = [p for p in self.printed(self.knowledge / "documents" / key) if start <= p.number <= end]
        if not block or not all(any(t in part.lower for part in block) for t in filters):
            return None
        item = document("official", row["title"], row["province"], row["published_on"], key, None, row["source_url"])
        item.update(article=ordinal, action=change["action"], amends=row["amends"], _article=(block, filters or [ordinal]))
        return item

    @cached_property
    def citations(self):
        return citation_index(self.records, self.official)

    def citation_terms(self, words):
        terms = query_terms(words)
        if any("v" in t or "版" in t for t in terms):
            # Keep the version token as a separate, exact constraint. In
            # particular, V4.1 must not match V4.10 and vice versa.
            parts = []
            for term in terms:
                if term == "版" and parts and EDITION.fullmatch(parts[-1]):
                    continue
                suffix = EDITION_SUFFIX.search(term)
                # Keep an exact registered title intact. An issuing notice can quote
                # the entire edition name but is not the attachment itself.
                if suffix and (not suffix.start() or term not in self.citations and term[:suffix.start()] in self.citations):
                    if suffix.start():
                        parts.append(term[:suffix.start()])
                    parts.append("v" + suffix[1].removeprefix("v").removesuffix("版").removesuffix("修订"))
                else:
                    parts.append(term)
            terms = parts
        for i, term in enumerate(terms[1:]):
            if REFERENCE.fullmatch(term) and terms[i] not in self.citations:
                name = canonical_area(re.sub(r"(?:里|中)?的$", "", terms[i]).strip("《》"))
                if name in self.citations:
                    terms[i] = name
        # A volume may contain a rule with its own numbered annexes.
        # Keep a registered full title ahead of standalone annex syntax.
        for i in range(1, len(terms) - 1):
            if ANNEX.fullmatch(terms[i]):
                title = "".join(terms[i-1:i+2])
                if title in self.citations:
                    return terms[:i-1] + [title] + terms[i+2:]
        return terms

    def status_query(self, words, region):
        """Answer a bounded validity question directly from the verified register."""
        text = fold("".join(words)).rstrip("?？!！。")
        match = VALIDITY.search(text)
        if not match:
            return
        subject = re.sub(r"^(?:请问|查一下|查询|核对|核实)", "", text[:match.start()]).strip(",")
        day = self.day
        if when := BUSINESS_DAY.search(subject):
            asked = date(*map(int, when.groups())).isoformat()
            if day and asked != day:
                raise ValueError("问题中的日期与 --date 不一致，请确认交易日。")
            day = asked
            subject = (subject[:when.start()] + subject[when.end():]).strip(",")
        terms = self.citation_terms([subject])
        if not terms or all(ANNEX.fullmatch(t) for t in terms):
            return
        cited = {}
        for row in self.records:
            key = row["id"]
            # An explicit validity check applies to that jurisdiction alone.
            # A provincial search can surface submarkets, but it cannot declare
            # a submarket's regulation valid throughout the province.
            if region and region not in (row["province"], row.get("market_region")):
                continue
            for term in terms:
                if key in self.citations.get(term, {}):
                    continue
                # A shortened regional title must match both the place and
                # the remaining subject. Never discard a wrong issuing year.
                short = SHORT_CITATION.fullmatch(term)
                if not short or key not in self.citations.get(short[2], {}):
                    break
                topic = short[1].removeprefix(row["province"])
                if topic and (len(topic) < 2 or topic not in row["title"]):
                    break
            else:
                cited[key] = subject
        if not cited:
            return
        q = Query(terms, cited, status_day=day)
        if len(cited) > 1:
            q.issues.append("同一检索条件对应多个版本或附件，请核对交易日、文号和附件标题。")
        q.results.extend(versions(self.records, (), region, day, cited))
        return q

    def volume_query(self, terms):
        # In a single PDF each rule starts again at article one. Bind a
        # shortened inner title only within the named volume and its number.
        other = [t for t in terms if NUMBER.fullmatch(t) or REFERENCE.fullmatch(t)]
        subject = "".join(t for t in terms if t not in other).replace("《", "").replace("》", "")
        for volume in self.volumes:
            for name in (volume["title"], *volume.get("aliases", ())):
                label = fold(name).replace("《", "").replace("》", "")
                if not subject.startswith(label):
                    continue
                part = subject[len(label):].strip("的")
                titles = []
                for row in self.records:
                    if (row["id"] not in volume["related"] or row.get("number") != volume["number"]
                            or not (row.get("article_count") or row.get("section_count"))):
                        continue
                    titles.append(row["category"])
                    names = (row["title"], row["category"], *row.get("citation_aliases", ()))
                    if ((row.get("part_no") and part == f'第{row["part_no"]}部分')
                            or part in map(fold, names)
                            or volume["province"] + part in row.get("citation_aliases", ())):
                        return [row["id"], *other], ""
                heading = volume["title"] if "《" in volume["title"] else f'《{volume["title"]}》'
                return terms, f'{heading}各细则独立编号，请明确要查哪份细则（{"、".join(titles)}）。'
        return terms, ""

    def query(self, words, region):
        terms = self.citation_terms(words)
        if not terms:
            raise ValueError("请给出检索词和正整数 --limit")
        for i, term in enumerate(terms):
            # Split a region immediately preceding a short number, never an issuing authority.
            if term.endswith("号") and (m := re.fullmatch(r"([^\d\[\]]{2,8})(\d{1,6}号)", term)):
                place = region_name(m[1])
                if place in self.regions and term not in self.citations:
                    terms[i:i+1] = [place, m[2]]
                    break
        numbers = tuple(t for t in terms if NUMBER.fullmatch(t))
        annexes = [t for t in terms if ANNEX.fullmatch(t)]
        cited = {}
        requested_editions = {t for t in terms if EDITION.fullmatch(t)}
        reference = any(REFERENCE.fullmatch(t) for t in terms)
        if reference and self.volumes and any("规则" in term for term in terms):
            terms, issue = self.volume_query(terms)
            if issue:
                return Query(terms, {}, unmapped_reference=True, issues=[issue])
        named_edition = requested_editions and any(
            term in self.citations and term not in requested_editions for term in terms)
        if numbers or annexes or reference or named_edition:
            index = self.citations
            targets = [index.get(t, {}) for t in terms
                       if t in index or t in annexes or t in numbers or t in requested_editions]
            if targets:
                cited = {key: value for key, value in min(targets, key=len).items()
                         if all(key in group for group in targets)}
        # Article numbers can disappear or change meaning. For a dated title
        # lookup never fill a gap from a different edition of the same rule.
        if self.day and len(cited) > 1 and not numbers and reference:
            editions = [r for r in self.records if r["id"] in cited]
            preferred = [r["id"] for r in editions if r["id"] in self.preferences]
            if len(editions) == len(cited) and len({edition_key(r) for r in editions}) == 1:
                if not preferred:
                    q = Query(terms, {}, unmapped_reference=True)
                    q.issues.append(f"{self.day} 没有可确认适用的登记版本。请核对施行日、过渡安排或指定原件文号。")
                    return q
                if len(preferred) == 1:
                    key = preferred[0]
                    cited = {key: cited[key]}
        if len(cited) > 1 and reference:
            # One volume can contain rules numbered by article and annexes with
            # decimal sections. Narrow only after resolving an explicit edition.
            field = ("section_count" if any(SECTION_NUMBER.fullmatch(t) for t in terms) else
                     "article_count" if any(CLAUSE.fullmatch(t) for t in terms) else "item_count")
            compatible = {r["id"]: cited[r["id"]] for r in self.records if r["id"] in cited and r.get(field)}
            if compatible and len({r["number"] for r in self.records if r["id"] in cited and r.get("number")}) == 1:
                cited = compatible
        # A repost may list the number of a different rule cited in its body. Prefer verified mappings.
        if self.sources == {"ecnote"} and numbers and not annexes and (region or self.archive_refs.isdisjoint(cited)):
            cited = {}
        q = Query(terms, cited, numbers, bool(annexes and numbers and not cited))
        # A linked archive can span several rules with identical article
        # numbers. When the original is present, read only its own articles.
        q.official_clause = bool(cited and reference and self.official and
                                 cited.keys() <= self.official_refs and
                                 not any(coverage.ARCHIVE_ID.fullmatch(t.upper()) for t in terms))
        if (requested_editions and reference and not cited and self.sources.intersection(("registry", "official"))
                and (numbers or any(t in self.citations and t not in requested_editions for t in terms))):
            q.unmapped_reference = True
            q.issues.append("未找到同时符合指定文件和版本的原文，请核对版本号、文号和附件号。")
            return q
        if q.unmapped_reference and self.sources.intersection(("registry", "official", "ecnote")):
            q.issues.append("公开文库未登记该文号对应的附件，请核对附件号和标题。")
        if len(cited) > 1:
            q.issues.append("同一检索条件对应多个版本或附件，请核对交易日、文号和附件标题。")
        if not cited and len(terms) > 1 and any(LEGAL_REFERENCE.fullmatch(t) for t in terms):
            q.unbound_clause = True
            if self.sources.intersection(("registry", "official", "ecnote")):
                q.issues.append("尚未锁定条文所属的文件。请补充文号或完整标题，关键词命中仅供定位。")
        if "registry" in self.sources and (not (numbers or annexes) or cited):
            q.results.extend(versions(self.records, terms, region, self.day, cited))
        return q


def documents(library, snapshot, queries, region, full_text, cache, targeted_only=False):
    """Plan every query against one catalogue and read each candidate body once per pass."""
    knowledge, sources = library.knowledge, library.sources
    registered, official = library.registered, library.official
    targeted, bodies = defaultdict(list), defaultdict(list)
    only = None
    if all(q.cited for q in queries):
        cited = {ref for q in queries for ref in q.cited}
        only = {key for key, ref in registered.items() if ref in cited} | (cited & official.keys())
        if all(q.official_clause for q in queries):
            only.intersection_update(official)
    issues, eligible = [], defaultdict(dict)
    for entry, meta, heading in catalogues(knowledge, snapshot, sources, issues, only, official):
        source, area, issued, key = entry.source, entry.region, entry.issued, entry.key
        if cache and not region:
            eligible[source][key] = entry.root
        region_group = library.by_path.get(key, {}).get("market_region", "") if source == "official" else ""
        if not in_region(region, area) and region != region_group:
            continue
        ref = registered.get(key, key)
        number = meta.split("\n", 2)[1]
        if source == "official":
            number = fold(number)
            meta = meta.split("\n", 1)[0] + "\n" + number
        base = heading + "\n" + meta + "\n" + area
        aliases = library.by_path.get(key, {}).get("aliases") if source == "official" else None
        if aliases:
            base += "\n" + "\n".join(map(fold, aliases))
        if region_group:
            base += "\n" + region_group
        for q in queries:
            if q.official_clause and source != "official":
                continue
            pinned = ref in q.cited
            if q.cited and not pinned:
                continue
            if q.numbers and not pinned and not all(t in number_aliases(number) for t in q.numbers):
                continue
            haystack = base + "\n" + q.cited[ref] if pinned else base
            missing = [term for term in q.terms if term not in haystack and term not in q.numbers]
            if missing:
                specific = pinned or key.lower() in q.terms or heading in q.terms or q.numbers
                if q.unbound_clause and not full_text and not specific and any(not LEGAL_REFERENCE.fullmatch(t) for t in missing):
                    continue
                if targeted_only and not specific:
                    continue
                if specific or full_text or not q.related:
                    (targeted if specific else bodies)[entry].append((q, missing))
                continue
            exact = fold(key) in q.terms or heading in q.terms
            score = (81 if source == "official" else 62) + (35 if exact else 0)
            if source == "ecnote" and key in registered:
                score += 15
            if number not in ("", "无") and any(t in number and any(c.isdigit() for c in t) for t in q.terms):
                score += 8
            if source == "ecnote" and area == "国家" and not region:
                score += 2
            score += 9 * sum(t in heading or t in number for t in q.terms) / len(q.terms)
            q.results.append((score, issued, document(*entry)))

    before = {q: len(q.results) for q in queries}
    scan_bodies(targeted, library=library)
    active = set()
    for q in queries:
        q.issues.extend(issues)
        if q.cited and q.scanned and len(q.results) == before[q]:
            q.issues.append(q.missing_article or "指定文件的本地正文未命中该条，请核对发布机关原文。")
        if not q.cited and (full_text or not q.related and not any(
                not region or item["source"] in {"registry", "official", "ecnote"} for _, _, item in q.results)):
            active.add(q)
    if not active or not bodies:
        return
    if len(active) < len(queries):
        bodies = {entry: [(q, terms) for q, terms in batch if q in active] for entry, batch in bodies.items()}
    indexed = {}
    if eligible:
        if __package__:
            from .lookup_index import matching_queries
        else:
            from lookup_index import matching_queries
        for source, entries in eligible.items():
            searches = [(entry.key, batch) for entry, batch in bodies.items() if batch and entry.source == source]
            if searches:
                target = cache.with_name("official-search.tsv") if source == "official" else cache
                indexed[source] = matching_queries(target, entries, searches, lambda path, origin=source: fold(body_text(path, origin)),
                                                   official=source == "official")
    scan_bodies(bodies, indexed=indexed)


def scan_bodies(bodies, *, library=None, indexed=None):
    targeted = library is not None
    for entry, batch in bodies.items():
        if not batch:
            continue
        if targeted:
            articles, rest = None, []
            version = library.by_path.get(entry.key, {})
            sections, items = bool(version.get("section_count")), bool(version.get("item_count"))
            heading = SECTION_NUMBER if sections else LEGAL_REFERENCE if items else CLAUSE
            for q, terms in batch:
                ordinal = next((t for t in terms if heading.fullmatch(t)), None)
                if not ordinal:
                    # A superseding edition can replace articles with decimal sections.
                    # An in-text citation in the new rules is not the requested article.
                    if q.cited and ((sections and any(CLAUSE.fullmatch(t) for t in terms))
                                    or (version.get("article_count") and any(SECTION_NUMBER.fullmatch(t) for t in terms))):
                        q.scanned = True
                        if len(q.cited) == 1:
                            form = "分节编号" if sections else "条文编号"
                            q.missing_article = (f'{version.get("number", "")}《{version["title"]}》采用{form}，'
                                                 "请核对交易日期和版本，或指定原文文号。")
                        continue
                    rest.append((q, terms))
                    continue
                q.scanned = True
                filters = [t for t in terms if t != ordinal]
                if any(ordinal == fold(f"第{i}条") for i in version.get("skipped_articles", ())):
                    if len(q.cited) == 1:
                        q.missing_article = f'《{version["title"]}》{version["source_note"]} 原件 {version.get("evidence_url", version["source_url"])}'
                    continue
                if version and (revision := library.revisions.get((version["id"], ordinal))):
                    if item := library.revised_article(revision, ordinal, filters):
                        q.results.append((113, item["date"], item))
                    continue
                if articles is None:
                    parts = (library.printed(entry.path, sections) if entry.source == "official"
                             else passages(coverage.archive_payload(library.read_archive(entry.path))))
                    articles = article_blocks(parts, items=items, sections=sections)
                blocks = articles.get(ordinal, ()) if sections else (articles.get(ordinal),)
                if len(blocks) > 1:
                    pages = "、".join(str(block[0].page) for block in blocks)
                    q.issues.append(f'《{version["title"]}》原件第 {pages} 页均有 {ordinal} 节，核对页码和内容后引用。')
                for block in blocks:
                    if not block and not filters and len(q.cited) == 1 and version.get("article_count"):
                        q.missing_article = (f'未命中该条。{version.get("number", "")}《{version["title"]}》'
                                             f'共 {version["article_count"]} 条。如需查其他版本，请指定文号。')
                    if not block or not all(any(t in part.lower for part in block) for t in filters):
                        continue
                    item = document(*entry)
                    marker = "[" + ordinal[1:-1] + "]" if ordinal.endswith("项") else ordinal
                    item["_article"] = (block, filters) if filters else (article_excerpt(block), [marker])
                    if filters or items or sections:
                        item["article"] = ordinal
                    q.results.append((113 if entry.source == "official" else 95, entry.issued, item))
            batch = rest
            if not batch:
                continue
        cached = indexed.get(entry.source) if indexed else None
        if targeted and entry.source == "ecnote":
            text = coverage.archive_payload(library.read_archive(entry.path))
        else:
            text = "" if cached is not None else body_text(entry.path, entry.source)
        if len(batch) > 1 and cached is None:
            # Plain Chinese search terms need whitespace folding only. Decide
            # once per query group instead of case-folding every long policy.
            text = "".join(text.split()) if all(q.plain for q, _ in batch) else fold(text)
        for q, missing in batch:
            q.scanned = True
            if cached is not None:
                hit = (entry.key, q) in cached
            elif len(batch) > 1:
                hit = all(t in text for t in missing)
            else:
                hit = body_matches(text, missing)
            if hit:
                item = document(*entry)
                item["_body"] = entry.path, missing
                score = 57 if entry.source == "official" else 39
                q.results.append((score + (56 if targeted else 0), entry.issued, item))


def body_matches(text, missing):
    if all(t in text for t in missing):
        return True
    if any(t[0] not in text for t in missing if PLAIN_HAN.fullmatch(t[0])):
        return False
    plain = all(PLAIN_HAN.fullmatch(t) for t in missing)
    compact = "".join(text.split()) if plain else fold(text)
    return all(t in compact for t in missing)


def document(source, title, area, issued, key, root, url, chars=0):
    item = {"source": source, "region": area, "title": title, "date": issued, "url": url}
    if source == "official":
        item["path"] = "knowledge/documents/" + key
    else:
        item.update(id=key, _root=root, _chars=chars)
    return item


def lookup(knowledge, project, query, **options):
    return lookup_many(knowledge, project, [query], **options)[0]


def related_topics(folder, unanswered, region, limit, day):
    if not unanswered:
        return
    if __package__:
        from .handbook_questions import suggest
    else:
        from handbook_questions import suggest
    for q, score, args, area, terms in suggest(sections(folder, region), unanswered, region, limit, day):
        item = topic(*args)
        item.update(match="related", terms=terms)
        if area:
            item["region"] = area
        q.related.append((score, "", item))


def lookup_many(knowledge, project, requests, *, region="", day="", limit=5, sources=(), full_text=False, cache=None,
                literal=False, targeted_only=False):
    """targeted_only still checks the handbook, catalogues and explicitly identified documents."""
    if limit < 1:
        raise ValueError("请给出检索词和正整数 --limit")
    sources = set(sources or LABELS)
    region = region_name(region)
    batches = defaultdict(list)
    for position, words in enumerate(requests):
        requested = day
        # A leading trade date constrains the edition. Keep dates in a title
        # or a literal/project search untouched.
        if not literal and sources.intersection(("official", "registry")) and words:
            first = words[0].strip()
            if (when := BUSINESS_DAY.match(first)) and any(LEGAL_REFERENCE.search(w) or "节" in w for w in words):
                requested = date(*map(int, when.groups())).isoformat()
                if day and day != requested:
                    raise ValueError("问题中的日期与 --date 不一致，请确认交易日。")
                words = [first[when.end():].lstrip(" ，,"), *words[1:]]
        batches[requested].append((position, words))
    answers = [None] * len(requests)
    for requested, batch in batches.items():
        parts = [words for _, words in batch]
        replies = _lookup_day(knowledge, project, parts, region, requested, limit, sources, full_text, cache, literal,
                              targeted_only)
        for (position, _), reply in zip(batch, replies, strict=True):
            answers[position] = reply
    return answers


def _lookup_day(knowledge, project, requests, region, day, limit, sources, full_text, cache, literal, targeted_only):
    library = Library(knowledge, sources, day)
    check_status = not literal and "registry" in sources
    queries = [(check_status and library.status_query(words, region)) or library.query(words, region) for words in requests]
    if "project" in sources and project:
        # A status question already resolved to the issuer's register must not
        # pick up a user document from a different date in the same batch.
        local = [q for q in queries if q.status_day is None]
        if local:
            project_documents(project, local, region, limit, day)
    if "handbook" in sources:
        # A handbook paragraph can mention several instruments. Co-occurrence
        # of a title and an ordinal is never proof of that instrument's text.
        candidates = [q for q in queries if not q.cited and (not q.numbers or sources == {"handbook"})
                      and (literal or not any(LEGAL_REFERENCE.fullmatch(t) for t in q.terms))]
        handbook(knowledge / "handbook", candidates, region, literal=literal, day=day)
    # A spoken question is rarely a verbatim quotation. Resolve it against
    # the handbook first. Direct document hits and the user's files still win.
    phrases, questions = [], []
    public = sources.intersection(("official", "ecnote"))
    if not literal and "handbook" in sources:
        for q, words in zip(queries, requests):
            if q.results or q.cited or len(words) != 1 or re.search(r"[\u4e00-\u9fff]\s+[\u4e00-\u9fff]", words[0]):
                continue
            phrase = fold(words[0])
            group = questions if public and not full_text and len(q.terms) == 1 and QUESTION.search(phrase) else phrases
            group.append((q, phrase))
        related_topics(knowledge / "handbook", questions, region, limit, day)
    if public:
        eligible = [q for q in queries if not q.unmapped_reference and q.status_day is None]
        if eligible:
            snapshot = user_store(project, ".bailu/ecnote", "ECNote 快照") if project and "ecnote" in sources else knowledge / "ecnote"
            documents(library, snapshot, eligible, region, full_text, cache, targeted_only)
    remaining = [(q, text) for q, text in phrases if not q.results]
    related_topics(knowledge / "handbook", remaining, region, limit, day)
    for q in queries:
        if not q.results and q.related:
            q.results = q.related
            q.issues.append("列出相关手册主题。请回查适用地区、日期和原文。")
    replies = [finish(q, library, limit) for q in queries]
    for q, reply in zip(queries, replies):
        if not literal and q.status_day is None and (region in SPLIT_MARKETS or not (q.cited or q.numbers)):
            text = canonical_area(" ".join(q.terms))
            for province, grids in SPLIT_MARKETS.items():
                if province == region or province in text and not any(g in text for g in grids):
                    reply["issues"].append(f"{province}涉及{grids[0]}和{grids[1]}两个市场。请确认所属市场，分别查适用规则。")
    return replies


def finish(q, library, limit):
    day, preferences = library.day, library.preferences
    if q.status_day and q.status_day != day:
        preferences = date_preferences(library.records, q.status_day)
    results, terms, issues = q.results, q.terms, q.issues

    def rank(row):
        score, issued, item = row
        if preferences and (day or q.status_day or len(q.cited) > 1):
            key = item.get("id") or item.get("path", "").removeprefix("knowledge/documents/")
            score += preferences.get(key, 0)
        return score, issued

    results.sort(key=rank, reverse=True)
    selected = []
    for _, _, item in results[:limit]:
        if q.status_day and item["source"] == "registry":
            item["as_of"] = q.status_day
        if item["source"] == "official":
            path = item["path"].removeprefix("knowledge/documents/")
            row = library.official[path]
            if original := library.originals.get(row.get("原件SHA256")):
                item["original_path"] = "knowledge/originals/" + original
                item["original_sha256"] = row["原件SHA256"]
            if row.get("文号"):
                item["number"] = row["文号"]
            if row.get("附件地址"):
                if DIRECT_FILE.search(urlsplit(item["url"]).path):
                    item["transcription_url"] = row["附件地址"]
                else:
                    item["attachment_url"] = row["附件地址"]
            if row.get("转录提示"):
                item["warnings"] = [row["转录提示"]]
            version = library.by_path.get(path)
            if version:
                item["registry_id"] = version["id"]
                if "_article" in item:
                    item["id"] = version["id"]
                    item["checked_on"] = version["checked_on"]
                if version.get("number"):
                    item["number"] = version["number"]
                if version.get("attachment_no"):
                    item["attachment_no"] = version["attachment_no"]
                if note := version.get("source_note"):
                    remaining = row.get("转录提示", "").replace(note, "").strip()
                    item["warnings"] = [note, remaining] if remaining else [note]
                item["version_status"] = version_status(version, day)
                if "effective_on" in version:
                    item["effective_on"] = version["effective_on"]
                if version["source_url"] != item["url"]:
                    item["official_url"] = version["source_url"]
        if "_section" in item:
            body, aliases = item.pop("_section")
            item["excerpt"] = excerpt(body, item.get("terms", terms), aliases)
        if "_body" in item or "_article" in item:
            if "_article" in item:
                text, missing = item.pop("_article")
            else:
                path, missing = item.pop("_body")
                text = library.printed(path) if item["source"] == "official" else coverage.archive_payload(library.read_archive(path))
            item["excerpt"] = excerpt(text, missing, item=item)
            if item["source"] == "official":
                if "〔图符〕" in item["excerpt"]:
                    item.pop("excerpt")
                if match := re.fullmatch(r"PDF 第 (\d+) 页", item.get("location", "")):
                    key = "attachment_url" if item.get("attachment_url") else "url"
                    # Trading portals also serve PDFs through /download?fileId=...
                    url = urlsplit(item[key])
                    if url.path.lower().endswith((".pdf", "/download")):
                        item[key] = url._replace(fragment=f"page={match[1]}").geturl()
                elif version and (match := re.fullmatch(r"原图 第 (\d+) 页", item.get("location", ""))):
                    page = version["page_images"][int(match[1]) - 1]
                    item["attachment_url"] = page["url"]
                    item["image_sha256"] = page["sha256"]
                    if end := item.get("through_page"):
                        continuation = version["page_images"][int(end) - 1]
                        item["continuation_url"] = continuation["url"]
                        item["continuation_sha256"] = continuation["sha256"]
        if item["source"] == "ecnote":
            info = library.verified(item.pop("_root"), item["id"], item.pop("_chars"))
            item["path"] = info["path"]
            if "ecnote_consultation" in info["warnings"]:
                item["status"] = "征求意见材料，不能作为生效依据"
            elif info["archive_status"]:
                item["status"] = "收录标注 " + info["archive_status"]
            item["warnings"] = [coverage.WARNING_LABELS[k] for k in info["warnings"]]
            if info["warnings"]:
                item.pop("excerpt", None)
            if info["official_references"]:
                item["official_references"] = list(info["official_references"])
            if info.get("source_hint"):
                item["source_hint"] = info["source_hint"]
            if info["official_version"]:
                version = info["official_version"]
                item["registry_id"] = version["id"]
                item["official_url"] = version["source_url"]
                if version.get("evidence_url"):
                    item["evidence_url"] = version["evidence_url"]
                if day or version.get("kind") == "征求意见稿" or "ecnote_version_review" in info["warnings"]:
                    item["version_status"] = version_status(version, day)
        if citations := library.citations_for(item):
            item["citations"] = citations
        selected.append(item)
    if any(item["source"] == "ecnote" for item in selected):
        issues.append("ECNote 仅供定位，引用前检查快照并回查发布机关原文。")
    return {"results": selected, "scanned_bodies": q.scanned, "issues": issues}


def display_rows(results):
    """Show the version and its local text once. JSON keeps each independently ranked hit."""
    rules = {row["id"]: row for row in results if row["source"] == "registry"}
    pairs = {}
    for row in results:
        ref = row.get("registry_id")
        if row["source"] != "official" or ref not in rules or rules[ref].get("path") != row["path"]:
            continue
        rule = rules[ref]
        combined = {**rule, **row, "excerpt": row.get("excerpt"), "basis": rule["excerpt"]}
        combined.pop("version_status", None)
        combined["warnings"] = list(dict.fromkeys([*rule.get("warnings", ()), *row.get("warnings", ())]))
        pairs[ref] = combined
    seen = set()
    for row in results:
        if row["source"] in {"registry", "official"}:
            ref = row.get("registry_id") or row.get("id")
            if ref in seen:
                continue
            if ref in pairs:
                seen.add(ref)
                yield pairs[ref]
                continue
        yield row


def render_citations(data):
    refs = {}
    for item in display_rows(data["results"]):
        warning = item.get("version_status") or item.get("status", "")
        if item.get("match") == "related":
            warning = "候选依据，需核对问题范围和原文"
        for citation in item.get("citations", ()):
            refs.setdefault(citation, warning)
    if not refs:
        print("官方依据待核。请补充地区、文号或文件全名，勿将项目资料或快照链接当成发布页。")
    for citation, warning in refs.items():
        print(citation + (" · " + warning if warning else ""))
    for issue in data["issues"]:
        print(issue)


def render(data):
    printed = set()

    def cite(ref, url, label=""):
        if url and (ref, url) not in printed:
            print(label + url)
            printed.add((ref, url))

    for item in display_rows(data["results"]):
        label = "手册相关主题" if item.get("match") == "related" else LABELS[item["source"]]
        line = f"【{label}】{item['title']}"
        if item.get("number"):
            line += " · " + item["number"]
        if item.get("attachment_no"):
            line += " 附件" + str(item["attachment_no"])
        print(line)
        details = [item[key] for key in ("region", "date", "status", "version_status", "action", "article", "location") if item.get(key)]
        if item.get("through_page"):
            details[-1] += "至第 " + item["through_page"] + " 页"
        if item.get("indexing") in ("metadata", "truncated"):
            details.append("仅索引元数据" if item["indexing"] == "metadata" else "正文索引已截断")
        for key, name in (("as_of", "交易日"), ("effective_on", "施行"), ("repealed_on", "废止"), ("original_end_on", "原定届满"),
                          ("checked_on", "核验"), ("effective_date", "项目标注")):
            if key in item:
                details.append(name + " " + item[key])
        if details:
            print(" · ".join(details))
        if item.get("related"):
            print("关联 " + "、".join(item["related"]))
        key = item["id"] if item["source"] == "registry" else item.get("registry_id")
        if ids := ([key] if key else item.get("citation_ids")):
            print("核验登记 " + " ".join(ids))
        refs = item.get("citations", ())
        urls = {url for c in refs for url in re.findall(r"\]\((https?://[^)]+)\)", c)}
        for key in ("excerpt", "basis"):
            if item.get(key):
                value = item[key]
                if key == "basis" and refs:
                    value = re.sub(r"(?:，(?:发布页|官方附件)\s*)?(https?://[^\s，。；）]+)\s*",
                                   lambda m: "" if m[1] in urls else m[0], value)
                print(value)
        for citation in refs:
            print(("候选依据 " if item.get("match") == "related" else "可引用 ") + citation)
        # Keep distinct page links and annexes, even on the same issuing page.
        ref = item.get("registry_id") or item.get("id") or item.get("path")
        printed.update((ref, url) for url in urls)
        cite(ref, item.get("url"))
        cite(ref, item.get("official_url"), "发布机关 ")
        cite(ref, item.get("attachment_url"), "原件 ")
        cite(ref, item.get("transcription_url"), "转录参考（非发布页） ")
        cite(ref, item.get("continuation_url"), "接页 ")
        cite(ref, item.get("evidence_url"), "补充依据 ")
        if item.get("original_path"):
            print("离线原件 " + item["original_path"])
        if item.get("path"):
            print(item["path"] + (f"#{item['line']}" if "line" in item else ""))
        for warning in item.get("warnings", ()):
            print(warning)
        for url in item.get("official_references", ()):
            cite(ref, url)
        cite(ref, item.get("source_hint"), "快照标注的原件入口（未核验） ")
    if not data["results"] and not data["issues"]:
        print("未命中。可拆分检索词、改用文号或放宽地区。")
    for issue in data["issues"]:
        print(issue)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="一次定位版本登记、官方原文、项目资料、手册和 ECNote。")
    parser.add_argument("query", nargs="+", help="空格分开的检索词，须全部命中")
    parser.add_argument("--also", action="append", nargs="+", default=[], help="追加一组独立检索词，可重复")
    parser.add_argument("--region", default="", help="地区，例如 山东、华北区域 或 国家")
    parser.add_argument("--date", type=date.fromisoformat, help="交易日 YYYY-MM-DD")
    parser.add_argument("--source", action="append", choices=LABELS, help="只查指定来源，可重复")
    parser.add_argument("--project", type=Path)
    parser.add_argument("--full-text", action="store_true", help="即使已命中也搜索官方及 ECNote 正文")
    parser.add_argument("--literal", action="store_true", help="整句无命中时不提示手册相关主题")
    parser.add_argument("--cache", action="store_true", help="在项目内复用官方资料和 ECNote 的全文检索缓存")
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--format", choices=("text", "json", "citations"), default="text",
                        help="citations 仅列可引用的官方链接和核验提示")
    args = parser.parse_args()
    try:
        if args.project and not (args.project / ".bailu-install.json").exists():
            project = args.project.resolve(strict=True)
        else:
            project = deployment_project(FRAMEWORK, args.project)
        cache = None
        if args.cache:
            folder = user_store(project or FRAMEWORK, ".bailu", "检索缓存")
            cache = folder / "ecnote-search.tsv"
        requests = [args.query, *args.also]
        replies = lookup_many(FRAMEWORK / "knowledge", project, requests, region=args.region,
                              day=args.date.isoformat() if args.date else "", sources=args.source,
                              limit=args.limit, full_text=args.full_text, cache=cache, literal=args.literal)
        if args.format == "json":
            data = ([{"query": " ".join(words), **reply} for words, reply in zip(requests, replies)]
                    if args.also else replies[0])
            print(json.dumps(data, ensure_ascii=False))
        else:
            for words, reply in zip(requests, replies):
                if args.also:
                    print("# " + " ".join(words))
                if args.format == "citations":
                    render_citations(reply)
                else:
                    render(reply)
    except (ValueError, KeyError, OSError) as exc:
        parser.exit(1, f"检索失败：{exc}\n")


if __name__ == "__main__":
    main()

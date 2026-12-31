"""Report policy coverage and check the offline knowledge bundle."""

import argparse
from collections import Counter
import csv
from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

if __package__:
    from .make_tariff_data import load_tables, render
    from .policy_text import ORDINAL, PORTAL_URL, SECTION_HEADING, fold
    from .project_paths import ECNOTE_OVERLAY, archive_ids, deployment_project, user_store
else:
    from make_tariff_data import load_tables, render
    from policy_text import ORDINAL, PORTAL_URL, SECTION_HEADING, fold
    from project_paths import ECNOTE_OVERLAY, archive_ids, deployment_project, user_store


ARCHIVE_FIELDS = ("id", "title", "province", "category", "date", "status", "publisher",
                  "doc_no", "clauses", "channel", "chars")
ARCHIVE_URL = "https://ecnote.alioc17.cn/doc/"
ARCHIVE_ID = re.compile(r"[A-Za-z0-9_-]+")
MISSING_TARIFF_HOURS = re.compile(r"(?:高峰|低谷|深谷|尖峰|平)时段[-—–](?:[，；。-]|$)")
MISSING_DATE_PART = re.compile(r"[自至]\s*(?:年\s*[0-9０-９]{1,2}\s*月|月\s*[0-9０-９]{1,2}\s*日)")
MISSING_PARAMETER = re.compile(
    r"[于为至涨过浮长低后时]\s*(?:(?P<price>元[/／，。]|万元[，。]|元每)|(?P<rate>[%％])"
    r"|(?P<term>个(?:工作日|月|小时|自然日)|天内|日内)|(?P<power>(?:万?千瓦时?|兆瓦时?|[kKM]Wh?)(?:/|，|。|以上|以下)))"
)
PARAMETER_LEADS = {
    "price": ("每千瓦时", "每兆瓦时", "标准为", "标准调整为", "不超过", "不得超过", "分别为", "费用为", "均为",
              "下限为", "上限为", "限价为", "上涨", "降低至", "降至", "调整为", "电价为", "不高于", "不低于"),
    "rate": ("不低于", "不得低于", "不高于", "不超过", "分别为", "降至", "降低", "增长", "占比为", "上浮",
             "下浮", "上限为", "下限为", "均为", "大于", "小于"),
    "term": ("结束后", "完成后", "到期后", "签订后", "出具后", "到达后", "收到后", "通知后", "生效后"),
    "power": ("不低于", "不得低于", "不高于", "不超过", "上限为", "下限为", "等于", "大于", "小于"),
}
MISSING_DOCUMENT_NUMBER = re.compile(r"〔\s*(?:19|20)\d{2}\s*〕\s*号")
SNAPSHOT_SOURCE = re.compile(r"来源[：:]\s*(" + PORTAL_URL.pattern + r")\s+采集时间[：:]", PORTAL_URL.flags)
WARNING_LABELS = {
    "official_review": "官方材料含历史摘录、图表或待核文字，请按转录提示查看原件",
    "ecnote_extraction_damage": "快照正文存在提取乱码",
    "ecnote_original_only": "快照缺少可引用的原文或关键参数",
    "ecnote_missing_status": "快照未标注状态",
    "ecnote_edition_conflict": "快照把正文列明同时废止的文号标为本件文号，版本冲突",
    "ecnote_low_quality": "收录站已标记低质文本",
    "ecnote_scan": "扫描转录可能错字错数，引用请核对发布机关原件",
    "ecnote_title_clipped": "收录标题被截短，全称待核",
    "ecnote_consultation": "标题或收录状态显示为征求意见材料，草案不能作为生效依据",
    "ecnote_missing_number": "文号缺少序号，须核对原件或确认是否为空白模板",
    "ecnote_missing_parameter": "快照中的价格、比例、期限或电量参数疑似缺数，请核对原件",
    "ecnote_status_conflicts": "快照状态与官方废止记录冲突",
    "ecnote_version_review": "快照标注现行有效，核验时新版尚未施行或旧版已到复核期，请查发布机关原件",
    "ecnote_incomplete": "旧快照的条文单元或正文长度与索引不符，需补页",
    "ecnote_page_boundary": "旧版只存了 20 个单元且没有页次，尚不能判定收齐，仅供定位",
}


def catalogue(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def by_key(rows, field, label, errors):
    indexed = {}
    for row in rows:
        key = row[field]
        if not key or key in indexed:
            errors.append(f"{label} 的 {field} 为空或重复：{key!r}")
        indexed[key] = row
    return indexed


def compare_keys(left, right, label, errors):
    left_only, right_only = sorted(left.keys() - right.keys()), sorted(right.keys() - left.keys())
    for value in left_only + right_only:
        errors.append(f"{label}仅单侧有记录：{value}")


def archive_header(text):
    first, _, rest = text.partition("\n")
    header, separator, body = rest.partition("\n---\n")
    if first != "---" or not separator or not body.strip():
        raise ValueError("缺少完整元数据或正文")
    values = {}
    for line in header.splitlines():
        field, delimiter, value = line.partition(": ")
        if not delimiter or field in values:
            raise ValueError(f"无效或重复的元数据字段：{field}")
        values[field] = json.loads(value) if value.startswith('"') else value
    return values


def archive_payload(text):
    body = text.partition("\n---\n")[2].strip()
    blocks = body.split("\n\n", 2)
    if len(blocks) >= 2 and blocks[0].startswith("# ") and blocks[1].startswith(">"):
        return blocks[2].strip() if len(blocks) == 3 else ""
    return body


def missing_units(body, header):
    """An index row alone cannot establish that all pages of a long document are present."""
    count = int(header.get("clauses") or 0)
    if header.get("pages"):
        pages = re.findall(r"^## \[第 (\d+) 页\]\(", body, re.M)
        units = re.findall(r"^### \[#U(\d+)\]", body, re.M)
        return (len(pages) != int(header["pages"]) or len(units) != count
                or any(int(n) != i for i, n in enumerate(pages, 1))
                or any(int(n) != i for i, n in enumerate(units, 1)))
    if count and "[#U" in body:
        return len(set(re.findall(r"\[#U(\d+)\]", body))) < count
    if count and header.get("channel") in ("direct", "reader"):
        # Older single-page exports used one blank line between cards, without anchors.
        return body.count("\n\n") + 1 < count
    return False


def unverified_page(header):
    # Legacy card counts came from the first HTML page, which stops at 20.
    return (not header.get("pages") and header.get("channel") in ("reader", "direct")
            and str(header.get("clauses")) == "20")


def transcription_warnings(header, text):
    title = header.get("title", "")
    if header.get("status") == "征求意见" or "意见" in title.partition("征求")[2]:
        yield "ecnote_consultation"
    if header.get("quality") == "扫描转录" or "OCR 文本，可能有误" in text:
        yield "ecnote_scan"
    number = header.get("doc_no", "")
    if number and number != "无" and "同时废止" in text:
        code, body = fold(number), fold(archive_payload(text))
        if code + "]同时废止" in body or code + "同时废止" in body:
            yield "ecnote_edition_conflict"
    if title.endswith(("...", "…")):
        yield "ecnote_title_clipped"
    # Check only immediately adjacent units. “单位为元/兆瓦时” is a label, not a lost price.
    for match in MISSING_PARAMETER.finditer(text):
        if text.endswith(PARAMETER_LEADS[match.lastgroup], 0, match.start() + 1):
            yield "ecnote_missing_parameter"
            break


def original_only(text):
    body = archive_payload(text)
    if body.startswith("## [第 ") and len(body) < 2048:
        body = re.sub(r"^##(?: \[第 \d+ 页\]|# \[#U\d+\]).*$", "", body, flags=re.M).strip()
    if len(body) <= 500:
        notice = ("附件查看路径" in body or "扉页.indd" in body
                  or ("展示图" in body and "红色" in body and "黄色" in body)
                  or ("登录" in body or "登陆" in body) and ("已发布" in body or "更多信息" in body)
                  or len(body) < 200 and len(re.findall(r"附件\s*\d+", body)) >= 2)
        if notice:
            return True
    return ("[本件原件为扫描件/无文本层" in body
            or body in ("扫一扫在手机打开当前页面相关稿件：", "云南省能源局附件下载:扫一扫在手机上查看当前页面关闭窗口")
            or MISSING_TARIFF_HOURS.search(body) is not None
            or MISSING_DATE_PART.search(body) is not None)


def check_archive(archive, errors, warnings, shadowed=()):
    csv_rows = by_key(catalogue(archive / "index.csv"), "id", "ECNote CSV", errors)
    json_rows = by_key(json.loads((archive / "index.json").read_text(encoding="utf-8")), "id", "ECNote JSON", errors)
    bodies = dict.fromkeys(archive_ids(archive, include_empty=True))
    compare_keys(csv_rows, json_rows, "ECNote CSV 与 JSON", errors)
    compare_keys(csv_rows, bodies, "ECNote 索引与正文", errors)
    sources = archive / "issuer-pages.csv"
    if sources.is_file():
        for key, page in by_key(catalogue(sources), "收录编号", "发布页", errors).items():
            link = urlsplit(page["发布页"])
            if key not in csv_rows or link.scheme not in {"http", "https"} or not (link.hostname or "").endswith(".gov.cn"):
                errors.append(f"发布页没有对应的收录记录或政府网站地址：{key}")
                continue
            row = csv_rows[key]
            if (row["date"], row["title"]) == (page["发布日期"], page["原题"]) and (
                    row["doc_no"], row["publisher"]) != (page["发文字号"], page["发布页标注机关"]):
                errors.append(f"文号、发文机关与同版发布页不符：{key}")
    for key in shadowed:
        csv_rows.pop(key, None)
    for doc_id in sorted(csv_rows.keys() & json_rows.keys()):
        csv_row, json_row = csv_rows[doc_id], json_rows[doc_id]
        fields = [field for field in ARCHIVE_FIELDS
                  if field not in json_row or csv_row.get(field) != str(json_row[field])]
        fields += [field for field in ("clauses", "chars") if field not in fields
                   and (type(json_row[field]) is not int or json_row[field] < 0)]
        if (csv_row.get("pages", "") != str(json_row.get("pages", "")) or
                ("pages" in json_row and (type(json_row["pages"]) is not int or json_row["pages"] < 1))):
            fields.append("pages")
        if csv_row.get("quality", "") != json_row.get("quality", ""):
            fields.append("quality")
        if not ARCHIVE_ID.fullmatch(doc_id) or csv_row.get("url") != ARCHIVE_URL + doc_id:
            fields.append("id/url")
        if fields:
            errors.append(f"ECNote {doc_id} 索引字段不一致：{', '.join(fields)}")

    for doc_id in sorted(csv_rows.keys() & bodies.keys()):
        path = archive / "docs" / f"{doc_id}.md"
        try:
            text = path.read_text(encoding="utf-8")
            header = archive_header(text)
        except ValueError as error:
            errors.append(f"ECNote {doc_id}：{error}")
            continue
        fields = [field for field in (*ARCHIVE_FIELDS[:-1], "url") if header.get(field) != csv_rows[doc_id].get(field)]
        fields += [name for name in ("pages", "quality") if header.get(name, "") != csv_rows[doc_id].get(name, "")]
        if "source_hint" in header and not PORTAL_URL.fullmatch(header["source_hint"]):
            fields.append("source_hint")
        if fields:
            errors.append(f"ECNote {doc_id} 正文头部与目录不一致：{', '.join(fields)}")
        payload = archive_payload(text)
        expected = csv_rows[doc_id].get("chars")
        if not payload:
            errors.append(f"ECNote {doc_id} 缺少正文内容")
        elif missing_units(payload, header) or (expected and expected != "0" and str(len(payload)) != expected):
            if header.get("pages"):
                errors.append(f"ECNote {doc_id} 分页、条文序号或正文长度与索引不符")
            else:
                warnings["ecnote_incomplete"].append(doc_id)
        elif unverified_page(header):
            warnings["ecnote_page_boundary"].append(doc_id)
        replacement_count = text.count("\ufffd")
        if replacement_count:
            warnings["ecnote_extraction_damage"].append({"archive_id": doc_id, "replacement_characters": replacement_count})
        if original_only(text):
            warnings["ecnote_original_only"].append(doc_id)
        if header.get("quality") == "低质文本":
            warnings["ecnote_low_quality"].append(doc_id)
        for warning in transcription_warnings(header, text):
            warnings[warning].append(doc_id)
        if MISSING_DOCUMENT_NUMBER.search(text):
            warnings["ecnote_missing_number"].append(doc_id)
        if not csv_rows[doc_id]["status"]:
            warnings["ecnote_missing_status"].append(doc_id)
    return csv_rows


def check_official_library(library, errors):
    records = by_key(catalogue(library / "catalogue.csv"), "文件", "官方文库", errors)
    bodies = {path.relative_to(library).as_posix(): path for path in library.rglob("*.md") if path.is_file()}
    compare_keys(records, bodies, "官方文库目录与正文", errors)
    page_ranges = {}
    for name in sorted(records.keys() & bodies.keys()):
        evidence, _, body = bodies[name].read_text(encoding="utf-8").partition("\n\n")
        source, _, text = body.partition("\n\n")
        record = records[name]
        url = record["来源"]
        text = text.rstrip("\n")
        if (not text.strip() or evidence != f"# {record['标题']}" or f"来源：{url} ·" not in source
                or urlsplit(url).hostname != record["站点"] or str(len(text)) != record["字数"]):
            errors.append(f"官方文库正文与目录不一致：{name}")
        if mark := record.get("原件SHA256"):
            if not re.fullmatch("[0-9a-f]{64}", mark) or f"原始文件 SHA-256：{mark}" not in source:
                errors.append(f"原件校验值与目录不一致：{name}")
        if "正文SHA256" in record and record["正文SHA256"] != hashlib.sha256(text.encode()).hexdigest():
            errors.append(f"官方文库正文校验值与目录不一致：{name}")
        if file_url := record.get("附件地址"):
            parsed = urlsplit(file_url)
            if parsed.scheme not in {"http", "https"} or not parsed.hostname or file_url not in source:
                errors.append(f"官方附件链接与目录不一致：{name}")
        if "## 原图 第 " in text:
            labels = re.findall(r"^## 原图 第 (\d+) 页$", text, re.M)
            if not labels or labels != [str(i + 1) for i in range(len(labels))]:
                errors.append(f"官方原图页码不连续：{name}")
            record["原图页数"] = len(labels)
        for fmt in ("PDF", "OFD"):
            expected = record.get(fmt + "页数")
            if expected or f"## {fmt} 第 " in text:
                pages = [int(p) for p in re.findall(rf"^## {fmt} 第 (\d+) 页$", text, re.M)]
                if not pages or str(len(pages)) != expected or pages != list(range(pages[0], pages[0] + len(pages))):
                    errors.append(f"官方 {fmt} 页码或总页数不符：{name}")
                else:
                    # 一份文件可含多个独立检索的附件。各段须在同一原件内首尾相接。
                    source_key = (fmt, record.get("原件SHA256") or name)
                    page_ranges.setdefault(source_key, []).append((pages[0], pages[-1], name))
        if record["日期"]:
            try:
                date.fromisoformat(record["日期"])
            except ValueError:
                errors.append(f"官方文库日期无效：{name}")
    for (fmt, _), ranges in page_ranges.items():
        expected_page = 1
        for first, last, name in sorted(ranges):
            if first != expected_page:
                errors.append(f"官方 {fmt} 分段页码不连续：{name} 从第 {first} 页开始，应为第 {expected_page} 页")
            expected_page = last + 1
    return records


def status_warning(record, label):
    if not record or label != "现行有效":
        return
    day = record.get("checked_on", "")
    if record.get("repealed_on") and record["repealed_on"] <= day:
        return "ecnote_status_conflicts"
    if (record.get("effective_on", "") > day or day > record.get("original_end_on", day)
            or record.get("review_on") and record["review_on"] <= day):
        return "ecnote_version_review"


def section_order_matches(text, count, repeated):
    """Compare section order and exact source pages for publisher-assigned duplicate numbers."""
    labels = SECTION_HEADING.findall(text)
    if len(labels) != count:
        return False
    if repeated:
        pages = {}
        parts = re.split(r"^## PDF 第 (\d+) 页$", text, flags=re.M)
        for page, body in zip(parts[1::2], parts[2::2]):
            for label in SECTION_HEADING.findall(body):
                pages.setdefault(label, []).append(int(page))
        if {key: values for key, values in pages.items() if len(values) > 1} != repeated:
            return False
        labels = list(dict.fromkeys(labels))
    indices = [tuple(map(int, label.split("."))) for label in labels]
    return indices == sorted(set(indices))


def check_registry(path, archive, library, errors, warnings):
    registry = json.loads(path.read_text(encoding="utf-8"))
    records = by_key(registry["documents"], "id", "官方政策版本登记", errors)
    originals = registry.get("originals", {})
    files = {p.name: p for p in (path.parent / "originals").glob("*.pdf")}
    marks = {r.get("原件SHA256") for r in library.values() if r.get("PDF页数")}
    compare_keys(dict.fromkeys(originals.values()), files, "离线原件清单与文件", errors)
    for mark, name in originals.items():
        if mark not in marks or name in files and hashlib.sha256(files[name].read_bytes()).hexdigest() != mark:
            errors.append(f"离线原件与官方文库的 SHA-256 不符：{name}")
    seen_archive_ids = set()
    annexes = set()
    image_docs = {key for key, row in library.items() if row.get("原图页数")}
    for doc_id, record in records.items():
        if "attachment_no" in record:
            number, annex = record.get("number"), record["attachment_no"]
            if not number or type(annex) is not int or annex <= 0:
                errors.append(f"政策版本 {doc_id} 需要文号和正整数附件序号")
            elif (number, annex) in annexes:
                errors.append(f"政策版本 {doc_id} 重复登记了 {number} 附件{annex}")
            else:
                annexes.add((number, annex))
        for field in ("title", "province", "category", "issuer", "basis", "checked_on"):
            if not record.get(field):
                errors.append(f"政策版本 {doc_id} 缺少 {field}")
        for field, value in record.items():
            if field.endswith("_on"):
                try:
                    if date.fromisoformat(value).isoformat() != value:
                        raise ValueError(value)
                except (TypeError, ValueError):
                    errors.append(f"政策版本 {doc_id} 的 {field} 不是有效的年月日")
        for field in ("source_url", "evidence_url"):
            if field == "source_url" or field in record:
                parsed = urlsplit(record.get(field, ""))
                if parsed.scheme not in ("http", "https") or not parsed.hostname:
                    errors.append(f"政策版本 {doc_id} 的 {field} 无法定位官方来源")
        for related in record.get("related", ()):
            if related not in records or related == doc_id:
                errors.append(f"政策版本 {doc_id} 关联了不存在的其他版本：{related}")
        local = record.get("local_document")
        if local in library and "page_images" in record:
            pages = record["page_images"]
            if (len(pages) != library[local].get("原图页数")
                    or len({p.get("url") for p in pages}) != len(pages)):
                errors.append(f"政策版本 {doc_id} 页序与原图清单不符")
            image_docs.discard(local)
            for i, page in enumerate(pages, start=1):
                url = urlsplit(page.get("url", ""))
                if (url.scheme != "https" or url.hostname != urlsplit(record["source_url"]).hostname
                        or not re.fullmatch("[0-9a-f]{64}", page.get("sha256", ""))):
                    errors.append(f"政策版本 {doc_id} 第 {i} 页原图地址或指纹不符")
        if local and local not in library:
            errors.append(f"政策版本 {doc_id} 关联了未收录的官方正文：{local}")
        elif local and (count := record.get("article_count")):
            text = (path.parent / "documents" / local).read_text(encoding="utf-8")
            actual = [fold(term) for term in re.findall("^" + ORDINAL, text, re.M)]
            skipped = record.get("skipped_articles", [])
            if skipped and (not record.get("source_note") or skipped != sorted(set(skipped))
                            or skipped[0] < 1 or skipped[-1] >= count + len(skipped)):
                errors.append(f"政策版本 {doc_id} 的原件跳号须注明出处并按条号列出")
            if actual != [fold(f"第{i}条") for i in range(1, count + len(skipped) + 1) if i not in skipped]:
                errors.append(f"政策版本 {doc_id} 的官方正文条次或总数不符，应有 {count} 条")
        elif local and (count := record.get("item_count")):
            text = (path.parent / "documents" / local).read_text(encoding="utf-8")
            indices = re.findall(r"^[（(]([零〇一二三四五六七八九十百千]+)[）)]", text, re.M)
            if [fold(f"第{s}条") for s in indices] != [fold(f"第{i}条") for i in range(1, count+1)]:
                errors.append(f"政策版本 {doc_id} 的分项次序或总数不符，应有 {count} 项")
        elif local and (count := record.get("section_count")):
            text = (path.parent / "documents" / local).read_text(encoding="utf-8")
            if not section_order_matches(text, count, record.get("repeated_sections")):
                errors.append(f"政策版本 {doc_id} 的分节次序或总数不符，应有 {count} 节")
        if "amends" in record or "article_changes" in record:
            parent = records.get(record.get("amends"))
            if not (parent and record.get("effective_on") and record.get("article_changes")
                    and parent["province"] == record["province"] and local in library):
                errors.append(f"修订通知 {doc_id} 应关联同地区原件、施行日期和变更条款")
                continue
            lines = (path.parent / "documents" / local).read_text(encoding="utf-8").splitlines()
            for number, change in record["article_changes"].items():
                start = change.get("line", 0)
                end = change.get("through", start)
                action = change.get("action")
                label = fold(f"第{number}条")
                if not (action in {"修订", "新增", "删除"} and 1 <= start <= end <= len(lines)
                        and label in fold(lines[start - 1])
                        and (action == "修订" or action in lines[start - 1])):
                    errors.append(f"修订通知 {doc_id} 的{label}变更类型或定位有误")
                elif any(line.startswith("原条款") for line in lines[:start]):
                    marker = next(line for line in reversed(lines[:start]) if line.startswith(("原条款", "修订后条款")))
                    if marker.startswith("原条款"):
                        errors.append(f"修订通知 {doc_id} 的{label}误指原条款")
        if bool(record.get("review_on")) != bool(record.get("review_note")):
            errors.append(f"政策版本 {doc_id} 应同时提供复核日期与说明")
        for archive_id in record.get("archive_ids", ()):
            if archive_id not in archive or archive_id in seen_archive_ids:
                errors.append(f"政策版本 {doc_id} 关联了不存在或重复的快照：{archive_id}")
            elif warning := status_warning(record, archive[archive_id]["status"]):
                warnings[warning].append({"archive_id": archive_id, "policy_id": doc_id})
            seen_archive_ids.add(archive_id)
    for filename in sorted(image_docs):
        errors.append(f"官方正文缺少原图清单：{filename}")
    return len(records)


def archive_evidence(knowledge, doc_id, archive=None, *, records=None, evidence=None, text=None, chars=0):
    if not ARCHIVE_ID.fullmatch(doc_id):
        raise ValueError("请输入有效的 ECNote 文档 ID")
    archive = archive or knowledge / "ecnote"
    seed = knowledge / "ecnote"
    document = archive / "docs" / f"{doc_id}.md"
    if text is None:
        # Standalone evidence requests should see the same repaired pages as lookup.py.
        text = document.read_text(encoding="utf-8") if document.is_file() else ""
        if archive != seed and (not text or not archive_header(text).get("pages")):
            bundled = seed / "docs" / document.name
            if bundled.is_file():
                candidate = bundled.read_text(encoding="utf-8")
                if not text or archive_header(candidate).get("pages"):
                    archive, document, text = seed, bundled, candidate
        if not text:
            raise ValueError(f"ECNote 正文不存在或为空：{doc_id}")
        index = archive / "index.json"
        if index.is_file():
            rows = json.loads(index.read_text(encoding="utf-8"))
            chars = next((row.get("chars", 0) for row in rows if row["id"] == doc_id), 0)
    header = archive_header(text)
    if header.get("id") != doc_id:
        raise ValueError(f"ECNote 文档 ID 与正文不一致：{doc_id}")
    if records is None:
        records = json.loads((knowledge / "policy_registry.json").read_text(encoding="utf-8"))["documents"]
    if evidence is None:
        evidence = json.loads((knowledge / "ecnote" / "evidence.json").read_text(encoding="utf-8"))
    version = next((row for row in records if doc_id in row.get("archive_ids", [])), None)
    references = evidence.get(doc_id, [])
    warnings = []
    replacement_count = text.count("\ufffd")
    if replacement_count:
        warnings.append("ecnote_extraction_damage")
    if original_only(text):
        warnings.append("ecnote_original_only")
    if header.get("quality") == "低质文本":
        warnings.append("ecnote_low_quality")
    warnings.extend(transcription_warnings(header, text))
    if MISSING_DOCUMENT_NUMBER.search(text):
        warnings.append("ecnote_missing_number")
    payload = archive_payload(text)
    if not payload or (chars and chars != len(payload)) or missing_units(payload, header):
        warnings.append("ecnote_incomplete")
    elif unverified_page(header):
        warnings.append("ecnote_page_boundary")
    label = header.get("status", "")
    if not label:
        warnings.append("ecnote_missing_status")
    if warning := status_warning(version, label):
        warnings.append(warning)
    if {"ecnote_extraction_damage", "ecnote_original_only", "ecnote_incomplete", "ecnote_page_boundary",
        "ecnote_low_quality", "ecnote_scan", "ecnote_missing_number", "ecnote_title_clipped",
        "ecnote_consultation", "ecnote_edition_conflict", "ecnote_missing_parameter"}.intersection(warnings):
        body_usage = "仅用于定位文件。金额、单位、公式或条款原句须从发布机关原件取证。"
    else:
        body_usage = "快照可用于查找条文，适用版本以发布机关原文和核验记录为准。"
    result = {
        "id": doc_id, "title": header.get("title", ""), "archive_status": label,
        "path": f"knowledge/ecnote/docs/{doc_id}.md" if archive == knowledge / "ecnote" else str(document),
        "warnings": warnings,
        "body_usage": body_usage, "official_version": version, "official_references": references,
    }
    # An archive locator is not reviewed evidence. Older scans put it in the body.
    if warnings:
        hint = header.get("source_hint", "")
        if not hint and (match := SNAPSHOT_SOURCE.search(payload)):
            hint = match[1]
        if PORTAL_URL.fullmatch(hint) and hint not in references and (not version or hint != version.get("source_url")):
            result["source_hint"] = hint
    return result


def check_knowledge(knowledge, archive_path=None, state_path=None):
    errors = []
    warnings = {key: [] for key in WARNING_LABELS}
    handbook = list((knowledge / "handbook").glob("*.md"))
    topics = sum(len(re.findall(r"^## ", path.read_text(encoding="utf-8"), re.M)) for path in handbook)
    archive_path = archive_path or knowledge / "ecnote"
    archive = check_archive(archive_path, errors, warnings)
    if (archive_path / ECNOTE_OVERLAY).is_file():
        archive.update(check_archive(knowledge / "ecnote", errors, warnings, shadowed=archive))
    official = check_official_library(knowledge / "documents", errors)
    warnings["official_review"] = [name for name, row in official.items() if row.get("转录提示")]
    registry_count = check_registry(knowledge / "policy_registry.json", archive, official, errors, warnings)
    evidence = json.loads((knowledge / "ecnote" / "evidence.json").read_text(encoding="utf-8"))
    for archive_id, references in evidence.items():
        if archive_id not in archive or not references:
            errors.append(f"快照补充来源缺少相应文档或链接：{archive_id}")
        for link in references:
            parts = urlsplit(link)
            if parts.scheme != "https" or not parts.hostname:
                errors.append(f"快照补充来源不是 HTTPS 链接：{archive_id}")
    tariffs, coal = load_tables(knowledge / "data" / "source")
    expected, _ = render(tariffs, coal)
    if (knowledge / "data" / "tariffs.txt").read_text(encoding="utf-8") != expected:
        errors.append("电价表与已核验的结构化来源不一致。请从项目根运行 scripts/make_tariff_data.py 重新生成。")
    history = knowledge / "data" / "tariffs-526.txt"
    if (not history.is_file() or hashlib.sha256(history.read_text(encoding="utf-8").encode()).hexdigest()
            != "b6311ff6bc864799f640458470dfc1a76c05125427a39de12a47923f18859052"):
        errors.append("526 号历史价表缺失或与复核结果不符，请按 knowledge/data/source/README.md 从原附件复核。")
    counts = {"handbook_files": len(handbook), "handbook_topics": topics, "ecnote_documents": len(archive),
              "official_documents": len(official), "verified_records": registry_count,
              "transmission_tariff_grids": len(tariffs["grids"]), "coal_capacity_prices": len(coal["items"])}
    errors.extend(f"{name} 为空" for name, count in counts.items() if not count)
    return {"counts": counts, "errors": errors, "warnings": warnings,
            "snapshot": snapshot_freshness(state_path or archive_path, knowledge / "ecnote" if state_path else None)}


def snapshot_freshness(archive, seed=None):
    """How old the ECNote snapshot is, as recorded by scripts/ecnote_sync.py."""
    try:
        state = json.loads((archive / ".sync-state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(state, dict) or not state.get("index_revision"):
        return {}
    if __package__:
        from .ecnote_sync import Archive
    else:
        from ecnote_sync import Archive
    if state["index_revision"] != Archive(archive, seed).revision():
        return {}
    checked = str(state.get("checked_at", ""))
    days = None
    try:
        moment = datetime.fromisoformat(checked.replace("Z", "+00:00"))
        if moment.tzinfo is None:
            return {}
        days = (datetime.now(timezone.utc) - moment).days
        if days < 0:
            return {}
    except ValueError:
        return {}
    return {"checked_at": checked, "age_days": days, "status": state.get("status", ""),
            "remote_total": state.get("remote_total")}


def tally(knowledge, archive=None):
    archive = archive or knowledge / "ecnote"
    primary = knowledge / "documents"
    missing = []
    snapshot = Counter()
    full_text = Counter()
    verified = Counter()
    roots = (archive, knowledge / "ecnote") if (archive / ECNOTE_OVERLAY).is_file() else (archive,)
    seen = set()
    for root in roots:
        present = archive_ids(root)
        for row in catalogue(root / "index.csv"):
            if row["id"] in seen:
                continue
            seen.add(row["id"])
            if row["id"] in present:
                snapshot[row["province"] or "未标地区"] += 1
            else:
                body = root / "docs" / (row["id"] + ".md")
                missing.append(body.as_posix() if not body.is_relative_to(knowledge) else body.relative_to(knowledge).as_posix())
    for row in catalogue(primary / "catalogue.csv"):
        body = primary / row["文件"]
        if body.is_file():
            full_text[row["省份或区域"] or "未标地区"] += 1
        else:
            missing.append(body.relative_to(knowledge).as_posix())
    registry = json.loads((knowledge / "policy_registry.json").read_text(encoding="utf-8"))
    for record in registry["documents"]:
        verified[record["province"]] += 1
    return [
        {"region": region, "ecnote_files": snapshot[region], "official_library_files": full_text[region],
         "verified_records": verified[region]}
        for region in sorted(snapshot.keys() | full_text.keys() | verified.keys())
    ], missing


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--region", help="按各库原始地区筛选，匹配明确列出该地区的组合标签")
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    parser.add_argument("--check", action="store_true", help="额外检查全部索引、正文、版本引用与电价表")
    parser.add_argument("--summary", action="store_true", help="省略分地区清单和逐篇警告，保留总数与错误")
    parser.add_argument("--archive-id", help="核对指定 ECNote 快照的文本质量与官方版本证据")
    parser.add_argument("--project", type=Path, help="核对已部署项目的本地 ECNote 快照")
    args = parser.parse_args()
    knowledge = Path(__file__).resolve().parents[1] / "knowledge"
    archive = knowledge / "ecnote"
    state = archive
    if args.project is not None:
        try:
            project = deployment_project(knowledge.parent, args.project)
            state = user_store(project, ".bailu/ecnote", "ECNote 快照")
        except (OSError, ValueError, TypeError) as error:
            parser.exit(1, f"{error}\n")
        if (state / "index.json").is_file():
            archive = state
    if args.archive_id:
        try:
            item = archive_evidence(knowledge, args.archive_id, archive)
        except (OSError, ValueError, KeyError) as error:
            parser.exit(1, f"{error}\n")
        if args.format == "json":
            print(json.dumps(item, ensure_ascii=False))
        else:
            print(f"# {item['title']}\n\n{item['body_usage']}")
            for warning in item["warnings"]:
                print(f"- {WARNING_LABELS[warning]}")
            if version := item["official_version"]:
                print(f"- 已登记的官方证据 {version['basis']} {version['source_url']}")
            else:
                print("- 尚无核验的版本记录。")
            for link in item["official_references"]:
                print(f"- {link}")
            if item.get("source_hint"):
                print(f"- 快照标注的原件入口（未核验） {item['source_hint']}")
        return 0
    audit = None
    if args.check:
        try:
            audit = check_knowledge(knowledge, archive, state)
        except (OSError, ValueError, KeyError, TypeError) as error:
            audit = {"counts": {}, "errors": [str(error)], "warnings": {}}
    if args.summary and not args.region and audit and not audit["errors"]:
        counts = audit["counts"]
        rows = [{"ecnote_files": counts["ecnote_documents"], "official_library_files": counts["official_documents"],
                 "verified_records": counts["verified_records"]}]
        missing = []
    else:
        rows, missing = ([], []) if audit and not audit["counts"] else tally(knowledge, archive)
    if args.region:
        rows = [row for row in rows if row["region"] == args.region or args.region in row["region"].split("、")]
    columns = ("ecnote_files", "official_library_files", "verified_records")
    totals = {key: sum(row[key] for row in rows) for key in columns}
    if args.summary:
        rows = []
    if args.format == "json":
        report = {"totals": totals, "regions": rows, "missing_files": missing, "archive_path": str(archive)}
        if audit is not None:
            if args.summary:
                audit["warning_counts"] = {k: len(v) for k, v in audit.pop("warnings").items()}
            report["audit"] = audit
        print(json.dumps(report, ensure_ascii=False))
    else:
        print("地区按各库原始名称统计。不同库可能收录同一文件，核验记录也可能只有官方链接。\n")
        print("| 地区 | ECNote 快照正文 | 官方文库文件 | 已核验版本记录 |\n| --- | ---: | ---: | ---: |")
        for row in rows + [{"region": "合计", **totals}]:
            print("|", row["region"], "|", " | ".join(str(row[key]) for key in columns), "|")
        if missing:
            print("\n目录中有条目且正文缺失的文件：")
            for path in missing:
                print(f"- {path}")
        if audit is not None:
            print("\n完整性检查" + ("未通过。" if audit["errors"] else "通过。"))
            for error in audit["errors"]:
                print(f"- {error}")
            for kind, entries in audit["warnings"].items():
                print(f"- {WARNING_LABELS[kind]}：{len(entries)}。逐条记录见 --format json。")
            snapshot = audit.get("snapshot") or {}
            if snapshot.get("checked_at"):
                print(f"- ECNote 快照：{snapshot['checked_at']} 检查，状态 {snapshot.get('status')}，"
                      f"站点 {snapshot.get('remote_total')} 篇")
    return bool(missing or (audit and audit["errors"]))


if __name__ == "__main__":
    raise SystemExit(main())

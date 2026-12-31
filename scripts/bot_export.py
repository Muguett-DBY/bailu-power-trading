"""Build offline, read-only chatbot libraries from the committed public sources."""

import argparse
import hashlib
import io
import json
import re
import subprocess
import zipfile
from collections import Counter
from itertools import groupby
from pathlib import Path
from urllib.parse import urlsplit

if __package__:
    from . import lookup
else:
    import lookup


FORMAT_NAMES = {"handbook": "手册", "registry": "版本核验", "official": "官方原文转录", "ecnote": "ECNote定位"}
PUBLIC_URL = re.compile(
    r"https?://(?:[a-z0-9-]+\.)*(?:gov\.cn|sgcc\.com\.cn|bjets\.com\.cn|gzpec\.cn|jspec\.com\.cn)"
    r"(?::[0-9]{2,5})?(?:/[a-z0-9_./?&%+#=~-]*)?", re.I | re.ASCII)
URL = re.compile(r"(?:https?://|file:|javascript:|data:)[^\s，。；）》、”<>\]]+", re.I)
UNWANTED = re.compile(
    r"(?m)^#{1,6}\s+|!?\[([^\]\n]*)\]\(([^)\n]*)\)|<[/!?a-zA-Z][^<>\n]*>"
    r"|(?<![a-zA-Z])(?:[a-zA-Z]:[\\/]|\.bailu[\w-]*/|knowledge/)[^\s，。；、）]+")
CHARS = 900
MAX_FILE = 1_000_000


def public_url(url):
    return bool(PUBLIC_URL.fullmatch(url))


def public_text(text):
    """Keep policy links readable in plain text. Exclude images and untrusted URLs."""
    def plain(match):
        if match[2] and not match[0].startswith("!") and public_url(match[2]):
            return f"{UNWANTED.sub('', match[1])}（{match[2]}）"
        return ""
    text = UNWANTED.sub(plain, text)
    return URL.sub(lambda m: m[0] if public_url(m[0]) else "（链接待核）", text).strip()


def links(citations):
    for citation in citations:
        yield re.sub(r"\[([^\]]+)\]\(([^)]+)\)", lambda m: m[0] if public_url(m[2]) else m[1] + "待核", citation)


def chunks(text):
    """Prefer paragraph and sentence boundaries. Keep the same citation on every piece."""
    start = 0
    while start < len(text):
        stop = min(start + CHARS, len(text))
        if stop < len(text):
            split = max(text.rfind(mark, start + CHARS // 2, stop) for mark in ("\n", "。", "；"))
            if split >= 0:
                stop = split + 1
        if part := text[start:stop].strip():
            yield part
        start = stop


def version(row):
    if not row:
        return "适用时间及版本待核"
    dates = [f"{label} {row[field]}" for field, label in (
        ("checked_on", "核验"), ("effective_on", "施行"), ("repealed_on", "废止"),
        ("original_end_on", "原定届满")) if row.get(field)]
    return " · ".join([*dates, lookup.version_status(row, "")])


def handbook(library):
    for path in sorted((library.knowledge / "handbook").iterdir(), key=lambda p: p.name):
        if not path.name.endswith(".md"):
            continue
        raw = path.read_text(encoding="utf-8")
        book = raw.partition("\n")[0].lstrip("# ").strip()
        slug = path.name[:-3]
        area = lookup.PLACES.get(slug.removeprefix("province-"), "北京" if slug == "beijing-carbon" else "")
        parts = lookup.HEADING.split(raw)
        for i in range(1, len(parts), 2):
            title, body = parts[i:i + 2]
            body = body.strip()
            item = lookup.topic(Path(path.name), 0, title, body)
            refs = list(links(library.citations_for(item)))
            basis = item.get("basis", "")
            notes = [item["status"]] if item.get("status") else []
            for key in item.get("citation_ids", ()):
                row = library.by_id[key]
                if lookup.version_status(row, "") != "适用范围及后续修订待核":
                    notes.append(row["title"] + " · " + version(row))
            if basis:
                body = "\n".join(s for s in body.splitlines() if not s.startswith("依据："))
                basis = public_text(basis)
                if basis:
                    notes.append("依据：" + basis)
            if not refs and not any(public_url(url) for url in URL.findall(basis)):
                notes.append("官方原文待核")
            for ref in refs:
                urls = re.findall(r"\]\((https?://[^)]+)\)", ref)
                if not urls or not all(url in basis for url in urls):
                    notes.append(ref)
            body = re.sub(r"用 \x60[a-z]+-[a-z-]+\x60 ", "", body)
            for n, part in enumerate(chunks(public_text(body)), 1):
                yield book, f"{slug}-{(i + 1) // 2}-{n}", area, title, [part, *notes]


def registry(library):
    for row in library.records:
        area = row["province"]
        yield area, row["id"], area, row["title"], [
            version(row), public_text(row["basis"]), *links([library.citation(row)])]


def official(library):
    for name, row in library.official.items():
        area, title = row["省份或区域"], row["标题"]
        path = library.knowledge / "documents" / name
        payload = path.read_text(encoding="utf-8").split("\n\n", 2)[-1]
        rule = library.by_path.get(name)
        source = rule or {"source_url": row["来源"], "title": title, "number": row["文号"]}
        key = rule["id"] if rule else hashlib.sha256(name.encode()).hexdigest()[:16]
        details = [row["日期"], version(rule), public_text(row.get("转录提示", ""))]
        if not rule and "征求意见" in title:
            details.append("征求意见材料，不能作为生效依据")
        groups = groupby(lookup.passages(payload, sections=True), key=lambda p: (p.page_format, p.page))
        for j, ((fmt, page), parts) in enumerate(groups, 1):
            ref = {"source": "official", "url": row["来源"]}
            if row.get("附件地址") and not lookup.DIRECT_FILE.search(urlsplit(row["来源"]).path):
                ref["attachment_url"] = row["附件地址"]
            if fmt == "PDF":
                field = "attachment_url" if "attachment_url" in ref else "url"
                if urlsplit(ref[field]).path.lower().endswith((".pdf", "/download")):
                    ref[field] = ref[field].partition("#")[0] + "#page=" + page
            elif fmt == "原图" and rule and rule.get("page_images"):
                ref["attachment_url"] = rule["page_images"][int(page) - 1]["url"]
            location = f"{fmt} 第 {page} 页" if fmt and page else ""
            citation = next(links([library.citation(source, ref)]))
            text = "\n".join(p.text if "〔图符〕" not in p.text else "【图表或公式待核原件】" for p in parts)
            for n, part in enumerate(chunks(public_text(text)), 1):
                yield area, f"{key}-{j}-{n}", area, title, [location, *details, part, citation]


def archive(library):
    """Locators only. A third-party status or date is not proof of current applicability."""
    root = library.knowledge / "ecnote"
    evidence = json.loads((root / "evidence.json").read_text(encoding="utf-8"))
    for row in lookup.coverage.catalogue(root / "index.csv"):
        key = row["id"]
        if not lookup.coverage.ARCHIVE_ID.fullmatch(key):
            raise ValueError("ECNote 文档编号无效")
        area = row["province"]
        notes = [row["date"], public_text(row["publisher"]), public_text(row["doc_no"]) if row["doc_no"] != "无" else "",
                 "只供定位，不能作为生效依据", lookup.coverage.ARCHIVE_URL + key]
        if "征求意见" in row["title"] + row["status"]:
            notes.append("征求意见材料")
        if key in library.registered:
            rule = library.by_id[library.registered[key]]
            notes.extend([version(rule), *links([library.citation(rule)])])
        notes += ["相关原件：" + link for link in evidence.get(key, []) if public_url(link)]
        yield area, key, area, public_text(row["title"]), notes


def build(snapshot, out, fmt, full):
    """Export a single Git tree. Never walk the working copy or open an imported user file."""
    root = zipfile.Path(snapshot)
    knowledge = root / "knowledge"
    library = lookup.Library(knowledge, {"handbook", "registry", "official"}, "")
    version_id = re.search(r"^## \[([0-9]+\.[0-9]+\.[0-9]+)\]", (root / "CHANGELOG.md").read_text(
        encoding="utf-8"), re.M)[1]
    counts, files = Counter(), {}
    manifest = {"version": version_id, "snapshot": snapshot.comment.decode("ascii"), "format": fmt,
                "full": full, "records": counts, "files": files}
    if full:
        manifest["ecnote_index_sha256"] = hashlib.sha256((knowledge / "ecnote/index.csv").read_bytes()).hexdigest()
    out.mkdir(parents=True)
    (out / "knowledge").mkdir()

    def save(name, data):
        (out / name).write_bytes(data)
        files[name] = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}

    save("instructions.md", (root / "BOT.md").read_bytes())
    sources = {"handbook": handbook}
    if full:
        sources.update(registry=registry, official=official, ecnote=archive)
    for source, rows in sources.items():
        buffers, serials = {}, Counter()
        for group, key, area, title, pieces in rows(library):
            heading = " · ".join(dict.fromkeys(s for s in (FORMAT_NAMES[source], group, title) if s))
            text = "## " + public_text(heading) + "\n\n" + "\n\n".join(x for x in pieces if x)
            if fmt == "txt":
                text = re.sub(r"\[([^\]]+)\]\((https?://[^\s)]+)\)", r"\1 \2", text.removeprefix("## "))
                data = (text + "\n\n\n").encode()
            elif fmt == "jsonl":
                record = {"id": source + ":" + key, "source": source, "region": area, "title": title, "text": text}
                data = (json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
            else:
                data = (text + "\n\n").encode()
            name = FORMAT_NAMES[source] + "-" + re.sub(r"[^\w-]", "", group)[:45]
            buffer = buffers.setdefault(name, bytearray())
            if buffer and len(buffer) + len(data) > MAX_FILE:
                serials[name] += 1
                save(f"knowledge/{name}-{serials[name]:02}.{fmt}", buffer)
                buffer.clear()
            buffer.extend(data)
            counts[source] += 1
        for name, buffer in buffers.items():
            save(f"knowledge/{name}-{serials[name] + 1:02}.{fmt}", buffer)
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
                                       encoding="utf-8", newline="\n")
    return counts


def export(root, out, fmt="md", full=False):
    paths = ["BOT.md", "CHANGELOG.md", "knowledge/handbook/*.md", "knowledge/policy_registry.json",
             "knowledge/documents/catalogue.csv"]
    if full:
        paths.extend(["knowledge/documents/*.md", "knowledge/ecnote/index.csv", "knowledge/ecnote/evidence.json"])
    raw = subprocess.check_output(["git", "archive", "--format=zip", "-0", "HEAD", "--", *paths], cwd=root)
    with zipfile.ZipFile(io.BytesIO(raw)) as snapshot:
        return build(snapshot, out, fmt, full)


def main():
    parser = argparse.ArgumentParser(description="从当前框架的 Git 提交导出机器人知识包，不含用户项目资料。")
    parser.add_argument("--out", type=Path, required=True, help="新的输出目录")
    parser.add_argument("--format", choices=("md", "txt", "jsonl"), default="md")
    parser.add_argument("--full", action="store_true", help="增加版本核验、官方原文转录与 ECNote 定位")
    args = parser.parse_args()
    if args.out.exists():
        parser.error("输出目录已存在，请选择新目录。")
    try:
        counts = export(lookup.FRAMEWORK, args.out, args.format, args.full)
    except subprocess.CalledProcessError:
        parser.error("请在包含 BOT.md 的已提交 Git 框架中导出。")
    print("只上传 knowledge 内的文件。instructions.md 用作机器人指令。\n" +
          "，".join(f"{FORMAT_NAMES[key]} {number} 条" for key, number in counts.items()))


if __name__ == "__main__":
    main()

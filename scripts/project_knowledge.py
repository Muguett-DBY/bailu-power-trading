"""Import and find project-owned power trading sources using the standard library."""

import argparse
import hashlib
import http.client
import json
import os
import re
import shutil
import stat
import sys
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path

if __package__:
    from .fetch_cited_sources import Text
    from .policy_text import fold, in_region, match_offsets, query_terms, region_name, term_offset
    from .project_paths import project_arguments, unredirected, user_store
    from .project_source import bounded_read, fetch_source
else:
    from fetch_cited_sources import Text
    from policy_text import fold, in_region, match_offsets, query_terms, region_name, term_offset
    from project_paths import project_arguments, unredirected, user_store
    from project_source import bounded_read, fetch_source


STORE = ".bailu-knowledge"
STORE_LABEL = "项目知识库"
KINDS = ("policy", "knowledge")
TEXT_FORMATS = {".md", ".txt", ".csv", ".tsv", ".json", ".jsonl", ".html", ".htm"}
DOCUMENT_FORMATS = {".pdf", ".docx", ".doc", ".wps", ".ofd", ".xlsx", ".pptx"}
SUPPORTED = TEXT_FORMATS | DOCUMENT_FORMATS
CONTENT_TYPES = {
    "text/html": ".html", "application/xhtml+xml": ".html", "text/plain": ".txt",
    "text/markdown": ".md", "text/csv": ".csv", "text/tab-separated-values": ".tsv",
    "application/json": ".json", "application/pdf": ".pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
    "application/msword": ".doc", "application/ofd": ".ofd",
    "application/kswps": ".wps", "application/vnd.kswps": ".wps",
}
MAX_TEXT_CHARS = 2_000_000
IGNORE = "# Project-owned source material, excluded from Git by default.\n*\n!.gitignore\n"
ENTRY_ID = re.compile(r"[0-9a-f]{64}")
METADATA = ("title", "region", "effective_date", "filename")
FRAMEWORK_DIRS = {"analysis", "bot", "docs", "integrations", "knowledge", "licenses", "office", "scripts", "skills", "tools"}
FRAMEWORK_FILES = {"AGENTS.md", "BOT.md", "CHANGELOG.md", "NOTICE.md", "README.en.md", "README.md", "skills-lock.json"}


def decode_text(data: bytes, charset: str | None) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    declared = re.search(rb'charset=["\']?([A-Za-z0-9_-]+)', data[:4096], re.I)
    if charset is None and declared:
        charset = declared.group(1).decode("ascii")
    for encoding in dict.fromkeys((charset or "utf-8-sig", "utf-8-sig", "gb18030")):
        try:
            text = data.decode(encoding)
        except (UnicodeError, LookupError):
            continue
        if "\0" not in text:
            return text
    raise ValueError("文字资料须使用 UTF-8、带 BOM 的 UTF-16、GB18030 或网页声明的编码")


def text_for(data: bytes, suffix: str, charset: str | None, *, powers=True) -> tuple[str, str]:
    if suffix not in TEXT_FORMATS:
        return "", "metadata"
    text = decode_text(data, charset)
    if suffix in {".htm", ".html"}:
        parser = Text(powers=powers)
        parser.feed(text)
        parser.close()
        text = "\n".join(line for block in (*parser.lines, "".join(parser.current))
                         if (line := " ".join(block.split())))
    return text[:MAX_TEXT_CHARS], "truncated" if len(text) > MAX_TEXT_CHARS else "full"


def clean_filename(value: str) -> str:
    return re.split(r"[/\\]", value)[-1].strip()


def file_format(filename: str, data: bytes, media_type: str) -> str:
    suffix = Path(filename).suffix.lower()
    if data.startswith(b"%PDF-"):
        return ".pdf"
    if data.startswith(b"PK\x03\x04") and not suffix and media_type in ("application/octet-stream", ""):
        # Trading portals sometimes return just /download?fileId=… without a filename.
        from io import BytesIO
        from zipfile import BadZipFile, ZipFile

        try:
            with ZipFile(BytesIO(data)) as package:
                kinds = {"OFD.xml": ".ofd", "word/document.xml": ".docx",
                         "xl/workbook.xml": ".xlsx", "ppt/presentation.xml": ".pptx"}
                names = package.namelist()
                parts = kinds.keys() & names
                if len(parts) == 1 and not any(name.lower().endswith("vbaproject.bin") for name in names):
                    return kinds[parts.pop()]
        except BadZipFile as exc:
            raise ValueError("下载内容不是完整的办公文件") from exc
    detected = CONTENT_TYPES.get(media_type)
    if detected in (".doc", ".wps") and suffix in (".doc", ".wps"):
        return suffix
    if detected and not (detected == ".txt" and suffix in TEXT_FORMATS):
        suffix = detected
    if suffix not in SUPPORTED:
        raise ValueError(f"不支持的资料格式：{suffix or media_type or '无扩展名'}")
    if suffix == ".pdf":
        raise ValueError("内容缺少 PDF 文件标识")
    if suffix in {".docx", ".xlsx", ".pptx", ".ofd"} and not data.startswith(b"PK\x03\x04"):
        raise ValueError(f"内容缺少 {suffix} 文件标识")
    return suffix


def file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with archive_file(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def verify_original(store: Path, record: dict) -> Path:
    original = store.parent / record["path"]
    if file_digest(original) != record["sha256"]:
        raise ValueError(f"资料原件与录入指纹不一致，请用同一来源重新导入：{original}")
    return original


WORD_FORMATS = {".doc", ".wps", ".docx"}


def write_index(folder: Path, record: dict, data: bytes, suffix: str, charset: str | None, *, extract=False) -> None:
    if extract and suffix in DOCUMENT_FORMATS:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "office"))
        try:
            from read_file import document_text
            text, record["indexing"] = document_text(data, suffix, MAX_TEXT_CHARS)
        except ImportError as exc:
            raise ValueError("正文提取需要框架的办公环境，请用 uv run --project office --locked python 运行。") from exc
        finally:
            sys.path.pop(0)
        record["extractor"] = "office-v2" if suffix in WORD_FORMATS else "office-v1"
    else:
        text, record["indexing"] = text_for(data, suffix, charset)
        if suffix in {".html", ".htm"}:
            record["text_format"] = "html-v2"
    record.pop("text_sha256", None)
    if record["indexing"] != "metadata":
        content = text.encode("utf-8")
        (folder / "text.txt").write_bytes(content)
        record["text_sha256"] = hashlib.sha256(content).hexdigest()


def write_record(folder: Path, record: dict) -> None:
    (folder / "source.json").write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def read_index(path: Path, record: dict) -> str:
    content = archive_file(path).read_bytes()
    expected = record.get("text_sha256")
    if expected is None:
        original = path.parent / Path(record["path"]).name
        with archive_file(original).open("rb") as stream:
            raw = bounded_read(stream)
        if hashlib.sha256(raw).hexdigest() != record["sha256"]:
            raise ValueError(f"资料原件与录入指纹不一致，请用同一来源重新导入：{original}")
        # The earliest HTML imports flattened inline superscripts.
        text, _ = text_for(raw, original.suffix, None, powers=False)
        encoded = text.encode("utf-8")
        matches = content in (encoded, encoded.replace(b"\n", b"\r\n"))
    else:
        matches = hashlib.sha256(content).hexdigest() == expected
    if not matches:
        raise ValueError(f"正文索引与录入指纹不一致，请用同一来源重新导入：{path}")
    return content.decode("utf-8")


def restore_import(store: Path, folder: Path, record: dict, data: bytes, sha256: str, charset: str | None, *, extract=False) -> dict:
    if record["sha256"] != sha256:
        raise ValueError(f"资料记录的指纹不匹配：{folder}")
    original = store.parent / record["path"]
    try:
        same_original = file_digest(original) == sha256
    except FileNotFoundError:
        same_original = False
    text_index = folder / "text.txt"
    upgrade = (
        extract and original.suffix in DOCUMENT_FORMATS and (
            not record.get("extractor") or original.suffix in WORD_FORMATS and record["extractor"] == "office-v1"
        )
        or original.suffix in {".html", ".htm"} and not record.get("text_format")
    )
    if record["indexing"] == "metadata" and same_original and not upgrade:
        return {"status": "already_imported", **record}
    if same_original and not upgrade and record.get("text_sha256"):
        try:
            read_index(text_index, record)
        except (FileNotFoundError, ValueError):
            pass
        else:
            return {"status": "already_imported", **record}

    with tempfile.TemporaryDirectory(prefix=".repair-", dir=store, ignore_cleanup_errors=True) as staging:
        temporary = Path(staging)
        write_index(temporary, record, data, original.suffix, charset, extract=extract or bool(record.get("extractor")))
        if not same_original:
            (temporary / original.name).write_bytes(data)
            if original.exists():
                # The archive may contain a user's edits. Keep a copy of those
                # bytes before restoring the recorded version from the source.
                with tempfile.NamedTemporaryFile(dir=folder, prefix="preserved-", suffix=original.suffix,
                                                 delete=False) as backup:
                    record["preserved_path"] = Path(backup.name).relative_to(store.parent).as_posix()
                    with archive_file(original).open("rb") as stream:
                        shutil.copyfileobj(stream, backup)
        write_record(temporary, record)
        if not same_original:
            (temporary / original.name).replace(original)
        if record["indexing"] != "metadata":
            (temporary / "text.txt").replace(text_index)
        (temporary / "source.json").replace(folder / "source.json")
    return {"status": "indexed" if same_original and upgrade else "repaired", **record}


def save_source(store: Path, filename: str, data: bytes, provenance: dict, args, media_type="", charset=None) -> dict:
    filename = clean_filename(filename)
    suffix = file_format(filename, data, media_type)
    extract = getattr(args, "extract", False)
    sha256 = hashlib.sha256(data).hexdigest()
    key = {
        "kind": args.kind, "title": args.title or Path(filename).stem or provenance["original"],
        "region": args.region, "effective_date": args.effective_date or "", "source": provenance, "sha256": sha256,
    }
    identity = hashlib.sha256(json.dumps(key, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    folder = unredirected(store / identity, STORE_LABEL)
    store.mkdir(exist_ok=True)
    ignore = unredirected(store / ".gitignore", STORE_LABEL)
    try:
        with ignore.open("x", encoding="utf-8") as gitignore:
            gitignore.write(IGNORE)
    except FileExistsError:
        rules = [line for line in ignore.read_text(encoding="utf-8-sig").splitlines()
                 if line and not line.startswith("#")]
        if rules[-1:] != ["*"] and rules[-2:] != ["*", "!.gitignore"]:
            raise ValueError("项目知识库的 .gitignore 未保护全部资料，请先恢复末尾的 * 忽略规则")
    if not folder.exists():
        document = f"original{suffix}"
        record = {
            "schema": 1, "id": identity, **key, "filename": filename or document,
            "path": f"{STORE}/{identity}/{document}", "size_bytes": len(data),
            "imported_at": datetime.now(timezone.utc).isoformat(timespec="microseconds"),
        }
        temporary = Path(tempfile.mkdtemp(prefix=".import-", dir=store))
        try:
            (temporary / document).write_bytes(data)
            write_index(temporary, record, data, suffix, charset, extract=extract)
            write_record(temporary, record)
            try:
                temporary.rename(folder)
            except OSError:
                if not (folder / "source.json").is_file():
                    raise
            else:
                return {"status": "imported", **record}
        finally:
            if temporary.exists():
                shutil.rmtree(temporary, ignore_errors=True)
    record = read_source(folder / "source.json", store, require_original=False)
    return restore_import(store, folder, record, data, sha256, charset, extract=extract)


def read_source(path: Path, store: Path, *, require_original: bool = True) -> dict:
    identity = path.parent.name
    try:
        with archive_file(path).open(encoding="utf-8") as stream:
            record = json.load(stream)
        if record["id"] != identity or record["schema"] != 1:
            raise ValueError(f"资料记录标识不匹配：{path}")
        relative = record["path"]
        suffix = Path(relative).suffix
        if suffix not in SUPPORTED or relative != f"{STORE}/{identity}/original{suffix}":
            raise ValueError(f"资料原件路径不匹配：{path}")
        if require_original:
            archive_file(store.parent / relative)
        fields = (
            *(record[key] for key in (*METADATA, "kind", "indexing", "imported_at", "sha256")),
            record["source"]["original"],
        )
        if not all(isinstance(value, str) for value in fields):
            raise ValueError(f"资料记录的来源或检索字段应为文本：{path}")
    except (KeyError, TypeError, json.JSONDecodeError) as error:
        raise ValueError(f"资料记录格式不正确：{path}") from error
    return record


def local_sources(source: Path, store: Path) -> list[Path]:
    if source.is_relative_to(store):
        raise ValueError("请选择项目知识库目录之外的原始资料")
    if source.is_file():
        return [source]
    project = store.parent
    manifest = project / ".bailu-install.json"
    installed = None
    if project.is_relative_to(source) and manifest.is_file():
        record = json.loads(manifest.read_text(encoding="utf-8"))
        location = record.get("framework", ".") if isinstance(record, dict) else None
        if not isinstance(location, str):
            raise ValueError("部署记录的框架路径无效")
        installed = (project / location).resolve()
    files = []
    for folder, children, filenames in os.walk(source):
        folder = Path(folder)
        in_place_root = folder == project == installed
        children[:] = [name for name in children
                       if not name.startswith(".") and folder / name != installed
                       and not (in_place_root and name in FRAMEWORK_DIRS)
                       and not redirected((folder / name).lstat())]
        for name in filenames:
            candidate = folder / name
            if (name.startswith(".") or candidate.suffix.lower() not in SUPPORTED
                    or (in_place_root and name in FRAMEWORK_FILES)):
                continue
            info = candidate.lstat()
            if stat.S_ISREG(info.st_mode) and not redirected(info):
                files.append(candidate)
    return sorted(files)


def import_source(store: Path, args) -> tuple[list[dict], list[dict]]:
    if args.source.lower().startswith(("http://", "https://")):
        final, name, data, media_type, charset = fetch_source(args.source)
        provenance = {"type": "url", "original": args.source, "final": final}
        return [save_source(store, name, data, provenance, args, media_type, charset)], []

    source = (store.parent / args.source).resolve(strict=True)
    paths = local_sources(source, store)
    if not paths:
        raise ValueError("没有找到支持的资料文件")
    if len(paths) > 1 and args.title:
        raise ValueError("批量导入请保留各自文件名，可对单个文件设置 --title")
    records, errors = [], []
    for path in paths:
        name = path.relative_to(store.parent).as_posix() if path.is_relative_to(store.parent) else str(path)
        try:
            with path.open("rb") as stream:
                data = bounded_read(stream)
            records.append(save_source(store, path.name, data, {"type": "local", "original": name}, args))
        except (OSError, ValueError) as error:
            errors.append({"source": name, "error": str(error)})
    return records, errors


def redirected(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def archive_file(path: Path) -> Path:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or redirected(info):
        raise ValueError(f"资料路径不是常规文件：{path}")
    return path


def source_record(path, store, kind, region):
    record = read_source(path, store)
    if (kind and record["kind"] != kind) or (region and not in_region(region, record["region"].casefold())):
        return None
    body = path.with_name("text.txt")
    if record["indexing"] != "metadata":
        try:
            body = archive_file(body)
        except FileNotFoundError:
            original = verify_original(store, record)
            # Older imports omitted the index for pages with no visible text.
            if "text_sha256" not in record and original.suffix in {".html", ".htm"} and not text_for(
                    original.read_bytes(), original.suffix, None)[0]:
                body = None
            else:
                raise ValueError(f"缺少正文索引，请用同一来源重新导入：{body}") from None
    else:
        body = None
    if body is not None:
        record["text_path"] = f"{STORE}/{path.parent.name}/text.txt"
    return record


def excerpt_record(record, content, at):
    """Each result has its own location, even when the underlying file was read only once."""
    hit = record.copy()
    excerpt_at = max(0, at - 60)
    excerpt_end = excerpt_at + 220
    if record.get("extractor"):
        start = content.rfind("\n", 0, at) + 1
        end = content.find("】", start, start + 100)
        if end > start:
            hit["location"] = content[start + 1:end]
            excerpt_at = max(end + 1, excerpt_at)
            excerpt_end = content.find("\n", excerpt_at, excerpt_at + 220)
            if excerpt_end < 0:
                excerpt_end = excerpt_at + 220
    hit["excerpt"] = content[excerpt_at:excerpt_end].strip()
    return hit


def collect_matches(store, record, groups, matches, issues, checked):
    metadata = "\n".join(map(fold, (*(record[key] for key in METADATA), record["source"]["original"])))
    needed = []
    for i, terms in enumerate(groups):
        missing = [term for term in terms if term_offset(metadata, term) < 0]
        if not missing:
            matches[i].append((len(terms), record))
        elif "text_path" in record:
            needed.append((i, missing))
    if not needed:
        return
    try:
        content = read_index(store.parent / record["text_path"], record)
    except (OSError, ValueError) as error:
        for i, _ in needed:
            issues[i].append(f"{record['id']} {error}")
        return
    checked.add(record["id"])
    offsets = match_offsets(content, (missing for _, missing in needed), prefer=[groups[i] for i, _ in needed])
    for (i, missing), at in zip(needed, offsets):
        if at >= 0:
            hit = excerpt_record(record, content, at)
            score = len(groups[i]) - len(missing)
            if len(missing) > 1:
                excerpt = fold(hit["excerpt"])
                if not all(term_offset(excerpt, term) >= 0 for term in missing):
                    hit["location"] = (hit.get("location", "") + " · 摘录仅含部分检索词，须核对全文").lstrip(" ·")
                    score = -1
            matches[i].append((score, hit))


def find_sources_many(store, groups, *, region="", kind=None, limit=0, day=""):
    """Read each project record and its text at most once. Keep no private cache on disk."""
    region = region_name(region).casefold()
    matches = [[] for _ in groups]
    issues = [[] for _ in groups]
    checked, verified = set(), set()
    try:
        directory = os.scandir(store)
    except FileNotFoundError:
        return list(zip(matches, issues))
    with directory as entries:
        for entry in entries:
            if not ENTRY_ID.fullmatch(entry.name):
                continue
            try:
                info = entry.stat(follow_symlinks=False)
                if not stat.S_ISDIR(info.st_mode) or redirected(info):
                    raise ValueError("资料目录已损坏或指向其他位置")
                record = source_record(Path(entry.path) / "source.json", store, kind, region)
            except (OSError, ValueError) as error:
                for problems in issues:
                    problems.append(f"{entry.name} {error}")
                continue
            if record and (not day or record["effective_date"] <= day):
                collect_matches(store, record, groups, matches, issues, checked)
    replies = []
    for candidates, problems in zip(matches, issues):
        candidates.sort(key=lambda hit: (hit[0], hit[1]["effective_date"] if day else "",
                                         hit[1]["imported_at"], hit[1]["id"]), reverse=True)
        results = []
        for _, record in candidates:
            key = record["id"]
            try:
                if key not in verified:
                    verify_original(store, record)
                    verified.add(key)
                if key not in checked and "text_path" in record:
                    read_index(store.parent / record["text_path"], record)
                    checked.add(key)
            except (OSError, ValueError) as error:
                problems.append(f"{key} {error}")
                continue
            results.append(record)
            if limit and len(results) == limit:
                break
        replies.append((results, problems))
    return replies


def find_sources(store: Path, args) -> tuple[list[dict], list[str]]:
    terms = query_terms(getattr(args, "query", []))
    return find_sources_many(store, [terms], kind=args.kind, region=args.region, limit=args.limit,
                             day=getattr(args, "date", ""))[0]


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="导入、列出和搜索项目自有的电力交易资料。")
    actions = parser.add_subparsers(dest="action", required=True)
    add = actions.add_parser("import", help="导入本地文件、文件夹或一个公开 URL")
    add.add_argument("source")
    add.add_argument("--kind", choices=KINDS, default="knowledge")
    add.add_argument("--title", default="")
    add.add_argument("--region", default="")
    add.add_argument("--extract", action="store_true", help="用办公环境提取 PDF、OFD、DOC、WPS、DOCX、XLSX、PPTX 正文和位置")
    add.add_argument("--summary", action="store_true", help="批量导入时仅返回计数和错误")
    add.add_argument("--effective-date", type=lambda value: date.fromisoformat(value).isoformat())
    listing = actions.add_parser("list", help="列出项目资料")
    verify = actions.add_parser("verify", help="核对全部项目原件和正文索引")
    verify.add_argument("--summary", action="store_true", help="仅输出数量和问题")
    search = actions.add_parser("search", help="搜索标题、来源和已索引正文，用空格分隔关键词")
    search.add_argument("query", nargs="+")
    for action in (listing, search):
        action.add_argument("--kind", choices=KINDS)
        action.add_argument("--region", default="")
        action.add_argument("--date", type=lambda value: date.fromisoformat(value).isoformat(), default=None,
                            help="交易日 YYYY-MM-DD，排除标注在此日后生效的资料，保留未标日期的资料")
        action.add_argument("--limit", type=int, choices=range(101), metavar="0..100", default=20,
                            help="最多返回多少条，0 返回全部")
    args = project_arguments(parser, actions)
    try:
        store = user_store(args.project, STORE, STORE_LABEL)
        if args.action == "import":
            entries, errors = import_source(store, args)
            imported = sum(entry["status"] == "imported" for entry in entries)
            repaired = sum(entry["status"] == "repaired" for entry in entries)
            indexed = sum(entry["status"] == "indexed" for entry in entries)
            summary = {"imported": imported, "already_imported": len(entries) - imported - repaired - indexed, "failed": len(errors)}
            if repaired:
                summary["repaired"] = repaired
            if indexed:
                summary["indexed"] = indexed
            if args.extract:
                summary["metadata_only"] = sum(entry["indexing"] == "metadata" for entry in entries)
                summary["truncated"] = sum(entry["indexing"] == "truncated" for entry in entries)
            output = {"summary": summary, "errors": errors}
            if not args.summary:
                output["entries"] = entries
            print(json.dumps(output, ensure_ascii=False, indent=2))
            return int(bool(errors))
        if args.action == "verify":
            args.kind, args.region, args.limit = None, "", 0
        records, issues = find_sources(store, args)
        if args.action == "verify" and args.summary:
            print(json.dumps({"verified": len(records), "issues": issues}, ensure_ascii=False))
            return int(bool(issues))
        print(json.dumps(records, ensure_ascii=False, indent=2))
        for issue in issues:
            print(f"跳过无法读取的资料 {issue}", file=sys.stderr)
        return int(bool(issues))
    except (OSError, ValueError, http.client.HTTPException) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    raise SystemExit(main())

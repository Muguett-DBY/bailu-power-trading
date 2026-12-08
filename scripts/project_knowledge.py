"""Import and find project-owned power trading sources using the standard library."""

import argparse
import hashlib
import http.client
import ipaddress
import json
import os
import re
import socket
import stat
import sys
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import quote, unquote, urljoin, urlsplit

from fetch_cited_sources import Text
from project_paths import unredirected, user_store


STORE = ".bailu-knowledge"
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
}
MAX_SOURCE_BYTES = 128 * 1024 * 1024
MAX_TEXT_CHARS = 2_000_000
REDIRECTS = {301, 302, 303, 307, 308}
IGNORE = "# Project-owned source material, excluded from Git by default.\n*\n!.gitignore\n"
ENTRY_ID = re.compile(r"[0-9a-f]{64}")
METADATA = ("title", "region", "effective_date", "filename")
FRAMEWORK_DIRS = {"analysis", "docs", "integrations", "knowledge", "licenses", "office", "scripts", "skills", "tools"}
FRAMEWORK_FILES = {"AGENTS.md", "CHANGELOG.md", "NOTICE.md", "README.en.md", "README.md", "skills-lock.json"}


def plain_path(path: Path) -> Path:
    return unredirected(path, "项目知识库")


def project_store(project_arg: Path | None) -> Path:
    return user_store(project_arg, STORE, "项目知识库")


def bounded_read(stream) -> bytes:
    data = stream.read(MAX_SOURCE_BYTES + 1)
    if len(data) > MAX_SOURCE_BYTES:
        raise ValueError(f"单个资料不能超过 {MAX_SOURCE_BYTES // (1024 * 1024)} MiB")
    if not data:
        raise ValueError("资料为空")
    return data


def public_url(url: str):
    parts = urlsplit(url)
    if (parts.scheme not in {"http", "https"} or not parts.hostname or parts.username is not None
            or parts.password is not None or parts.port not in {None, 80, 443}):
        raise ValueError("在线来源须为无登录凭据的公开 HTTP(S) 地址，使用标准 Web 端口")
    return parts


def connect_public(address, timeout, source_address):
    # Resolve once and use a numeric address for the entire request. Check all
    # redirect targets in the same way, without proxy, cookie or auth settings.
    addresses = [ipaddress.ip_address(entry[4][0]) for entry in socket.getaddrinfo(*address, type=socket.SOCK_STREAM)]
    if not addresses or any(not ip.is_global or ip.is_multicast for ip in addresses):
        raise ValueError("在线来源只允许公共网络地址")
    last_error = None
    for ip in dict.fromkeys(addresses):
        try:
            return socket.create_connection((str(ip), address[1]), timeout, source_address)
        except OSError as error:
            last_error = error
    raise last_error


def fetch_source(url: str) -> tuple[str, str, bytes, str, str | None]:
    current = url
    for _ in range(6):
        parts = public_url(current)
        transport = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
        connection = transport(parts.hostname, parts.port or transport.default_port, timeout=20)
        connection._create_connection = connect_public
        try:
            target = quote(parts.path or "/", safe="/%:@!$&'()*+,;=-._~")
            if parts.query:
                target += "?" + quote(parts.query, safe="/%?:@!$&'()*+,;=-._~")
            connection.request("GET", target, headers={"Accept": "*/*", "User-Agent": "Bailu-Knowledge/1.0"})
            response = connection.getresponse()
            if response.status in REDIRECTS and response.getheader("Location"):
                next_url = urljoin(current, response.getheader("Location"))
                if parts.scheme == "https" and public_url(next_url).scheme != "https":
                    raise ValueError("在线来源从 HTTPS 重定向到不加密的地址")
                current = next_url
                continue
            if not 200 <= response.status < 300:
                raise ValueError(f"在线来源返回 HTTP {response.status}")
            media_type = response.headers.get_content_type()
            charset = response.headers.get_content_charset()
            filename = response.headers.get_filename() or unquote(parts.path.rsplit("/", 1)[-1])
            data = bounded_read(response)
            return current, filename, data, media_type, charset
        finally:
            connection.close()
    raise ValueError("在线来源重定向次数超限")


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


def text_for(data: bytes, suffix: str, charset: str | None) -> tuple[str, str]:
    if suffix not in TEXT_FORMATS:
        return "", "metadata"
    text = decode_text(data, charset)
    if suffix in {".htm", ".html"}:
        parser = Text()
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
    detected = CONTENT_TYPES.get(media_type)
    if detected and not (detected == ".txt" and suffix in TEXT_FORMATS):
        suffix = detected
    if suffix not in SUPPORTED:
        raise ValueError(f"不支持的资料格式：{suffix or media_type or '无扩展名'}")
    if suffix == ".pdf":
        raise ValueError("内容缺少 PDF 文件标识")
    if suffix in {".docx", ".xlsx", ".pptx", ".ofd"} and not data.startswith(b"PK\x03\x04"):
        raise ValueError(f"内容缺少 {suffix} 文件标识")
    return suffix


def save_source(store: Path, filename: str, data: bytes, provenance: dict, args, media_type="", charset=None) -> dict:
    filename = clean_filename(filename)
    suffix = file_format(filename, data, media_type)
    sha256 = hashlib.sha256(data).hexdigest()
    key = {
        "kind": args.kind, "title": args.title or Path(filename).stem or provenance["original"],
        "region": args.region, "effective_date": args.effective_date or "", "source": provenance, "sha256": sha256,
    }
    identity = hashlib.sha256(json.dumps(key, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    folder = plain_path(store / identity)
    store.mkdir(exist_ok=True)
    ignore = plain_path(store / ".gitignore")
    try:
        with ignore.open("x", encoding="utf-8") as gitignore:
            gitignore.write(IGNORE)
    except FileExistsError:
        pass
    if not folder.exists():
        text, indexing = text_for(data, suffix, charset)
        document = f"original{suffix}"
        record = {
            "schema": 1, "id": identity, **key, "filename": filename or document,
            "path": f"{STORE}/{identity}/{document}", "size_bytes": len(data),
            "imported_at": datetime.now(timezone.utc).isoformat(timespec="microseconds"), "indexing": indexing,
        }
        with tempfile.TemporaryDirectory(prefix=".import-", dir=store) as staging:
            temporary = Path(staging) / "source"
            temporary.mkdir()
            (temporary / document).write_bytes(data)
            if text:
                (temporary / "text.txt").write_text(text, encoding="utf-8")
            (temporary / "source.json").write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            try:
                temporary.rename(folder)
            except OSError:
                if not (folder / "source.json").is_file():
                    raise
            else:
                return {"status": "imported", **record}
    record = read_source(folder / "source.json", store)
    return {"status": "already_imported", **record}


def read_source(path: Path, store: Path) -> dict:
    with archive_file(path).open(encoding="utf-8") as stream:
        record = json.load(stream)
    identity = path.parent.name
    if not isinstance(record, dict) or record.get("id") != identity or record.get("schema") != 1:
        raise ValueError(f"资料记录不匹配：{path}")
    relative = record["path"]
    suffix = Path(relative).suffix
    if suffix not in SUPPORTED or relative != f"{STORE}/{identity}/original{suffix}":
        raise ValueError(f"资料原件路径不匹配：{path}")
    archive_file(store.parent / relative)
    if not all(isinstance(value, str) for value in (
        *(record[key] for key in METADATA), record["source"]["original"], record["imported_at"],
    )):
        raise ValueError("资料记录的来源或检索字段不是文本")
    return record


def local_sources(source: Path, store: Path) -> list[Path]:
    if source == store or source.is_relative_to(store):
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


def match_source(path: Path, store: Path, args, terms: list[str], region: str) -> tuple | None:
    record = read_source(path, store)
    if (args.kind and record["kind"] != args.kind) or (region and region not in record["region"].casefold()):
        return None
    metadata = "\n".join((*(record[key] for key in METADATA), record["source"]["original"])).casefold()
    missing = [term for term in terms if term not in metadata]
    body = path.with_name("text.txt")
    if record["indexing"] != "metadata":
        try:
            body = archive_file(body)
        except FileNotFoundError:
            body = None
    else:
        body = None
    if missing:
        if body is None:
            return None
        content = body.read_text(encoding="utf-8")
        lowered = content.casefold()
        if not all(term in lowered for term in missing):
            return None
        excerpt_at = max(0, lowered.find(missing[0]) - 60)
        record["excerpt"] = content[excerpt_at:excerpt_at + 220].strip()
    if body is not None:
        record["text_path"] = f"{STORE}/{path.parent.name}/text.txt"
    return len(terms) - len(missing), record


def find_sources(store: Path, args, *, issues: list[str] | None = None) -> list[dict]:
    terms = list(dict.fromkeys(" ".join(getattr(args, "query", [])).casefold().split()))
    region = args.region.casefold()
    matches = []
    if not store.exists():
        return []
    with os.scandir(store) as entries:
        for entry in entries:
            if not ENTRY_ID.fullmatch(entry.name):
                continue
            try:
                info = entry.stat(follow_symlinks=False)
                if not stat.S_ISDIR(info.st_mode) or redirected(info):
                    raise ValueError("资料目录已损坏或指向其他位置")
                match = match_source(Path(entry.path) / "source.json", store, args, terms, region)
            except (OSError, ValueError, KeyError, TypeError) as error:
                if issues is None:
                    raise
                issues.append(f"{entry.name} {error}")
                continue
            if match is not None:
                matches.append(match)
    matches.sort(key=lambda match: (match[0], match[1]["imported_at"], match[1]["id"]), reverse=True)
    return [record for _, record in matches[:args.limit or None]]


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="导入、列出和搜索项目自有的电力交易资料。")
    parser.add_argument("--project", type=Path)
    actions = parser.add_subparsers(dest="action", required=True)
    add = actions.add_parser("import", help="导入本地文件、文件夹或一个公开 URL")
    add.add_argument("source")
    add.add_argument("--kind", choices=KINDS, default="knowledge")
    add.add_argument("--title", default="")
    add.add_argument("--region", default="")
    add.add_argument("--effective-date", type=lambda value: date.fromisoformat(value).isoformat())
    listing = actions.add_parser("list", help="列出项目资料")
    search = actions.add_parser("search", help="搜索标题、来源和已索引正文，用空格分隔关键词")
    search.add_argument("query", nargs="+")
    for action in (listing, search):
        action.add_argument("--kind", choices=KINDS)
        action.add_argument("--region", default="")
        action.add_argument("--limit", type=int, choices=range(101), metavar="0..100", default=20,
                            help="最多返回多少条，0 返回全部")
    args = parser.parse_args()
    try:
        store = project_store(args.project)
        if args.action == "import":
            entries, errors = import_source(store, args)
            imported = sum(entry["status"] == "imported" for entry in entries)
            summary = {"imported": imported, "already_imported": len(entries) - imported, "failed": len(errors)}
            print(json.dumps({"summary": summary, "entries": entries, "errors": errors}, ensure_ascii=False, indent=2))
            return int(bool(errors))
        issues = []
        print(json.dumps(find_sources(store, args, issues=issues), ensure_ascii=False, indent=2))
        for issue in issues:
            print(f"跳过无法读取的资料 {issue}", file=sys.stderr)
        return int(bool(issues))
    except (OSError, ValueError, http.client.HTTPException) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    raise SystemExit(main())

"""Project-local cache of public policy text. Excerpts always come from the source file."""

import hashlib
import os
from pathlib import Path
import tempfile


def source_versions(documents, official):
    if official:
        for key, root in documents.items():
            stat = (root / key).stat()
            yield key, str(root), stat.st_size, stat.st_mtime_ns
        return
    # One directory walk per ECNote snapshot, including which copy won a project overlay.
    for root in dict.fromkeys(documents.values()):
        with os.scandir(root / "docs") as entries:
            for entry in entries:
                key = entry.name.removesuffix(".md")
                if documents.get(key) == root and entry.name.endswith(".md"):
                    stat = entry.stat(follow_symlinks=False)
                    yield key, str(root), stat.st_size, stat.st_mtime_ns


def revision(documents, official):
    files = sorted(source_versions(documents, official))
    if len(files) != len(documents):
        raise ValueError("政策目录与正文不一致，请先检查知识库。")
    digest = hashlib.sha256(b"bailu-public-normalized-v5\n")
    for record in files:
        digest.update(repr(record).encode())
    return digest.hexdigest().encode() + b"\n"


def build(path: Path, documents, signature, normalized, official):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    pending = Path(temp.name)
    try:
        with temp:
            for key, root in documents.items():
                body = normalized(root / key if official else root / "docs" / f"{key}.md")
                temp.write(key.encode() + b"\t" + body.encode() + b"\n")
            temp.write(signature)
        pending.replace(path)
    finally:
        if pending.exists():
            pending.unlink()


def matching_queries(cache, documents, queries, normalized, *, official=False):
    """The footer identifies both a complete write and the current source inventory."""
    signature = revision(documents, official)
    ready = False
    if cache.exists() and cache.stat().st_size >= len(signature):
        with cache.open("rb") as stream:
            stream.seek(-len(signature), os.SEEK_END)
            ready = stream.read() == signature
    if not ready:
        build(cache, documents, signature, normalized, official)
    needed = {key.encode(): [(tag, tuple(term.encode() for term in terms)) for tag, terms in requests]
              for key, requests in queries}
    hits = set()
    with cache.open("rb", buffering=262144) as stream:
        for line in stream:
            key, _, text = line.partition(b"\t")
            for tag, terms in needed.get(key, ()):
                if all(term in text for term in terms):
                    hits.add((key.decode(), tag))
    return hits

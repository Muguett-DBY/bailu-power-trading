"""Format selected registry entries or check a UTF-8 draft for their links, offline."""
import argparse
import re
import sys
from pathlib import Path

if __package__:
    from .lookup import FRAMEWORK, Library
else:
    from lookup import FRAMEWORK, Library


def references(ids):
    library = Library(FRAMEWORK / "knowledge", {"registry", "official"}, "")
    rows = []
    for key in dict.fromkeys(ids):
        if key not in library.by_id:
            raise ValueError(f"未知核验登记 {key}，请先用 lookup.py 定位文件。")
        rows.append(library.citation(library.by_id[key]))
    return rows


def missing(rows, draft):
    """Compare complete URLs. A PDF page anchor still points to the same file."""
    # For Markdown links the destination, not the visible label, is the evidence.
    draft = re.sub(r"\[[^\[\]\n]*\]\(", "(", draft)
    urls = set(re.findall(r"""https?://[^\s<>()"'，。；、）】\]]+""", draft))
    urls |= {url.partition("#")[0] for url in urls if re.search(r"#page=\d+$", url)}
    return [row for row in rows if not set(re.findall(r"\]\((https?://[^)]+)\)", row)) <= urls]


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="按核验登记编号生成政策引用，或检查草稿里是否缺少已登记链接。")
    parser.add_argument("ids", nargs="+", help="lookup.py 返回的核验登记编号，可给多个")
    parser.add_argument("--check", metavar="FILE", help="只读检查 UTF-8 文本或 Markdown，- 表示标准输入")
    args = parser.parse_args()
    try:
        rows = references(args.ids)
        if args.check is not None:
            data = sys.stdin.buffer.read() if args.check == "-" else Path(args.check).read_bytes()
            absent = missing(rows, data.decode("utf-8-sig"))
            if absent:
                print("缺少已登记的链接，请补齐以下引用：", *absent, sep="\n")
                return 1
            print("所选文件的已登记链接齐全。仍需核对条款、适用范围及待核项。")
        else:
            print(*rows, sep="\n")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    sys.exit(main())

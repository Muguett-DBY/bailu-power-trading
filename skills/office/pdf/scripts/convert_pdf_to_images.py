"""Bailu adaptation of the PDF skill. Render a physical page range, one page at a time."""

import argparse
from contextlib import closing
import json
from math import nextafter
from pathlib import Path
import sys

import pypdfium2 as pdfium


def convert(pdf_path, output_dir, max_dim=1000, *, start=1, limit=None):
    target = Path(output_dir)
    if start < 1 or max_dim < 1 or limit is not None and limit < 1:
        raise ValueError("页码、页数和长边像素须为正整数")
    pages = []
    with pdfium.PdfDocument(pdf_path) as doc:
        doc.init_forms()
        total = len(doc)
        if start > total:
            raise ValueError(f"起始页 {start} 超过 PDF 总页数 {total}")
        stop = min(total, start + limit - 1) if limit is not None else total
        target.mkdir(parents=True, exist_ok=True)
        for number in range(start, stop + 1):
            output = target / f"page_{number}.png"
            with closing(doc[number - 1]) as page:
                # PDFium rounds up after scaling, including floating point overshoot.
                scale = nextafter(max_dim / max(page.get_size()), 0.0)
                with closing(page.render(scale=scale)) as bitmap, bitmap.to_pil() as image:
                    with output.open("xb") as stream:
                        image.save(stream, format="PNG")
                    pages.append({"page": number, "image": str(output), "size": image.size})
    return {"file": str(pdf_path), "page_count": total, "pages": pages}


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="将指定 PDF 物理页导出为 PNG。文件已存在时请换一个输出目录。")
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--start", type=int, default=1)
    parser.add_argument("--limit", type=int, help="最多导出页数，省略时到文末")
    parser.add_argument("--max-dim", type=int, default=1000, help="长边像素")
    args = parser.parse_args()
    try:
        report = convert(args.input, args.output, args.max_dim, start=args.start, limit=args.limit)
    except (ValueError, OSError, pdfium.PdfiumError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()

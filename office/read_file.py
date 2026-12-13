"""Read a bounded window of evidence and retain the original positions."""

import argparse
from contextlib import closing, contextmanager
from io import BytesIO
from itertools import islice
import json
from pathlib import Path
import sys


def pdf(path, start, limit, _):
    from pypdf import PdfReader

    with path.open("rb") as stream:
        reader = PdfReader(stream)
        return {
            "page_count": len(reader.pages),
            "pages": [
                {"page": index, "text": reader.pages[index - 1].extract_text()}
                for index in range(start, min(len(reader.pages) + 1, start + limit))
            ],
        }


@contextmanager
def ofd_pages(source):
    """Follow DocRoot and BaseLoc in reading order. Open only requested XML, never extract to disk."""
    from posixpath import dirname, join, normpath
    from xml.etree.ElementTree import ParseError
    from zipfile import BadZipFile, ZipFile

    from defusedxml.ElementTree import parse

    def member(parent, name):
        path = normpath(join(dirname(parent), name.strip().replace("\\", "/"))).lstrip("/")
        if not path or path.startswith("../"):
            raise ValueError("OFD 页面引用无效")
        return path

    def xml(path):
        entry = package.getinfo(path)
        if entry.flag_bits & 1:
            raise ValueError("OFD 已加密，请提供可读副本")
        if entry.file_size > 32 << 20:
            raise ValueError(f"OFD XML 超过单项读取上限：{path}")
        with package.open(entry) as stream:
            return parse(stream, forbid_dtd=True).getroot()

    def page(index):
        result = []
        for node in xml(pages[index]).iterfind(".//{*}TextObject"):
            if node.get("Visible") == "false":
                continue
            text = "".join(code.text or "" for code in node.iterfind("{*}TextCode"))
            if text.strip():
                result.append(text)
        return "\n".join(result)

    try:
        with ZipFile(source) as package:
            pages = []
            for root in xml("OFD.xml").iterfind("{*}DocBody/{*}DocRoot"):
                path = member("", root.text or "")
                pages.extend(member(path, p.attrib["BaseLoc"]) for p in
                             xml(path).iterfind("{*}Pages/{*}Page"))
            if not pages:
                raise ValueError("OFD 无可读取的页面目录")
            yield len(pages), page
    except (KeyError, BadZipFile, ParseError) as exc:
        raise ValueError(f"无法读取 OFD 的页面目录或文字层：{exc}") from exc


def ofd(path, start, limit, _):
    with ofd_pages(path) as (count, read):
        return {"page_count": count,
                "pages": [{"page": i + 1, "text": read(i)}
                          for i in range(start - 1, min(count, start - 1 + limit))],
                "note": "仅取 OFD 文字层，未校验签章。文字层与版面可不同，数字和条款请对照原页。"}


def cells(rows, start):
    return [{"row": index, "cells": list(row)} for index, row in enumerate(rows, start)]


def excel(path, start, limit, sheet, include_formula_cache=False, *, select_columns=None):
    from openpyxl import load_workbook
    from openpyxl.worksheet.formula import ArrayFormula, DataTableFormula

    book = load_workbook(path, read_only=True, data_only=False)
    try:
        selected = book[sheet] if sheet else book.active
        if selected not in book.worksheets:
            if sheet or not book.worksheets:
                raise ValueError("请选择包含单元格的数据工作表")
            selected = book.worksheets[0]
        # Exporters may emit dimensions (such as A1) smaller than the actual grid.
        selected.reset_dimensions()
        window, formats, special, formulas, errors = [], {}, {}, [], {}
        indices = None
        with closing(selected.iter_rows(min_row=start)) as rows:
            for row, line in enumerate(islice(rows, limit), start):
                if row == start and select_columns is not None:
                    indices = tuple(select_columns([cell.value for cell in line]))
                values = [None] * (len(line) if indices is None else len(indices))
                for dest, col in enumerate(range(len(line)) if indices is None else indices):
                    if col >= len(line):
                        continue
                    cell = line[col]
                    value = cell.value
                    if value is not None:
                        if cell.number_format != "General":
                            formats[cell.coordinate] = cell.number_format
                        if isinstance(value, (ArrayFormula, DataTableFormula)):
                            special[cell.coordinate] = dict(value)
                            value = value.text if isinstance(value, ArrayFormula) else special[cell.coordinate]
                        if include_formula_cache and cell.data_type == "f":
                            formulas.append((row, col, cell.coordinate, value))
                        if cell.data_type == "e":
                            errors[cell.coordinate] = value
                    values[dest] = value
                window.append({"row": row, "cells": values})
        result = {"sheets": book.sheetnames, "sheet": selected.title, "rows": window}
        if indices is not None:
            result["column_indices"] = indices
        if formats:
            result["number_formats"] = formats
        if special:
            result["special_formulas"] = special
        if errors:
            result["cell_errors"] = errors
        if include_formula_cache:
            result["formulas"] = formula_cache(path, selected.title, formulas)
        return result
    finally:
        book.close()


def formula_cache(path, sheet, formulas):
    from openpyxl import load_workbook

    if not formulas:
        return []

    book = load_workbook(path, read_only=True, data_only=True)
    try:
        selected = book[sheet]
        selected.reset_dimensions()
        result = []
        first, last = formulas[0][0], formulas[-1][0]
        left, right = min(f[1] for f in formulas), max(f[1] for f in formulas)
        with closing(selected.iter_rows(min_row=first, max_row=last, min_col=left + 1, max_col=right + 1)) as rows:
            cached = enumerate(rows, first)
            cached_row, line = next(cached)
            for row, column, cell, formula in formulas:
                while cached_row < row:
                    cached_row, line = next(cached)
                value = line[column - left]
                state = "missing" if value.value is None else "error" if value.data_type == "e" else "available"
                result.append({"cell": cell, "formula": formula, "cached_value": value.value, "cache_status": state})
        return result
    finally:
        book.close()


SUPERSCRIPT = str.maketrans("0123456789+-−()", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁻⁽⁾")
WORD_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
WORD_FIGURES = {WORD_NS + name for name in ("drawing", "pict", "object")}
WORD_MATH = "{http://schemas.openxmlformats.org/officeDocument/2006/math}oMath"
WORD_CHOICE = "{http://schemas.openxmlformats.org/markup-compatibility/2006}AlternateContent"
REVISION_TYPES = {WORD_NS + name: name for name in ("ins", "del", "moveFrom", "moveTo")}
REMOVED_REVISIONS = {WORD_NS + "del", WORD_NS + "moveFrom"}
WORD_SEPARATORS = {WORD_NS + name: value for name, value in (
    ("tab", "\t"), ("ptab", "\t"), ("br", "\n"), ("cr", "\n"), ("noBreakHyphen", "-"),
)}


def word_text(element, include_deleted=False):
    if element.tag in REMOVED_REVISIONS and not include_deleted:
        return ""
    if element.tag == WORD_NS + "t" or include_deleted and element.tag == WORD_NS + "delText":
        return element.text or ""
    if element.tag in WORD_SEPARATORS:
        return WORD_SEPARATORS[element.tag]
    if element.tag == WORD_MATH:
        return "〔公式见原件〕"
    if element.tag == WORD_CHOICE and len(element):
        return word_text(element[0], include_deleted)
    text = "".join(word_text(child, include_deleted) for child in element)
    if element.tag in WORD_FIGURES and not text.strip():
        return "〔图或公式见原件〕"
    if element.tag == WORD_NS + "r":
        align = element.find(f"{WORD_NS}rPr/{WORD_NS}vertAlign")
        if align is not None and align.get(WORD_NS + "val") == "superscript":
            return text.translate(SUPERSCRIPT)
    return text


def word_revisions(element, ancestors):
    return [{
        "type": REVISION_TYPES[change.tag],
        "text": word_text(element if change in ancestors else change, True),
        **{attr: value for attr in ("id", "author", "date") if (value := change.get(WORD_NS + attr)) is not None},
    } for change in (*ancestors, *element.iter(*REVISION_TYPES))]


def word_blocks(container, ancestors=()):
    blocks = (WORD_NS + "p", WORD_NS + "tbl")
    wrappers = (WORD_NS + "sdt", WORD_NS + "sdtContent", WORD_NS + "customXml")
    for element in container:
        if element.tag in blocks:
            yield element, ancestors
        elif element.tag in REVISION_TYPES:
            yield from word_blocks(element, (*ancestors, element))
        elif element.tag in wrappers:
            yield from word_blocks(element, ancestors)


def numbered_blocks(doc, start=1, limit=sys.maxsize):
    if __package__:
        from .word_numbering import WordLabels
    else:
        from word_numbering import WordLabels

    labels = WordLabels(doc)
    for index, (element, ancestors) in enumerate(islice(word_blocks(doc.element.body), start - 1 + limit), 1):
        removed = any(change.tag in REMOVED_REVISIONS for change in ancestors)
        table = element.tag == WORD_NS + "tbl"
        content = {"rows": []} if table else {"text": ""}
        if not removed:
            if table:
                content["rows"] = word_rows(element, doc, labels)
            else:
                # Preserve list position even when reading a window starting on a later page.
                prefix = labels.label(element)
                if index >= start:
                    text = word_text(element)
                    content["text"] = prefix + text.lstrip() if prefix else text
        if index >= start:
            yield index, element, ancestors, removed, content


def word_rows(element, doc, labels):
    from docx.table import Table

    # A merged cell may occur in more than one slot. Count each paragraph once.
    cells = {}

    def text(tc):
        if tc not in cells:
            cells[tc] = "\n".join(labels.label(p) + word_text(p) for p, revisions in word_blocks(tc)
                                   if not any(change.tag in REMOVED_REVISIONS for change in revisions))
        return cells[tc]

    return [
        {"row": index, "cells": [text(cell._tc) for cell in row.cells]}
        for index, row in enumerate(Table(element, doc).rows, 1)
        if row._tr.find(f"{WORD_NS}trPr/{WORD_NS}del") is None
    ]


def word(path, start, limit, _):
    from docx import Document

    doc = Document(path)
    items = []
    for index, element, ancestors, _, content in numbered_blocks(doc, start, limit):
        revisions = word_revisions(element, ancestors)
        if revisions:
            content["revisions"] = revisions
        items.append({"block": index} | content)
    return {"blocks": items}


LEGACY_NOTICE = "旧格式按正文顺序转录。表格、公式、域代码、修订及自动编号可能与版面不同，引用前核原件。"


def legacy_superscripts(data, doc):
    """Preserve numeric exponents in Word 97/WPS. wps2md exposes paragraphs but no character formatting."""
    from struct import unpack_from
    from olefile import OleFileIO
    from wps2md import core

    # MS-DOC PlcfBteChpx → ChpxFkp → sprmCIss. Only edit the in-memory
    # UTF-16 stream, preserving byte offsets and wps2md's paragraph grouping.
    with OleFileIO(BytesIO(data)) as ole:
        wd = ole.openstream("WordDocument").read()
        table = ole.openstream("1Table" if unpack_from("<H", wd, 10)[0] & 512 else "0Table").read()
    start, = unpack_from("<I", wd, 0x18)
    count, = unpack_from("<I", wd, 0x4C)
    stop = start + count * 2
    fc, size = unpack_from("<II", wd, 0xFA)
    if size < 12 or fc + size > len(table):
        return
    pages = (size - 4) // 8
    formatted = bytearray(wd)
    for page in unpack_from(f"<{pages}I", table, fc + 4 * (pages + 1)):
        offset = (page & 0x3FFFFF) * 512
        block = wd[offset:offset + 512]
        if len(block) != 512 or block[-1] > 101:
            raise ValueError("DOC/WPS 字符格式页损坏，请核对原件。")
        runs = block[-1]
        bounds = unpack_from(f"<{runs + 1}I", block)
        refs = 4 * (runs + 1)
        for i, ref in enumerate(block[refs:refs + runs]):
            left, right = bounds[i:i + 2]
            if not ref or not start <= left < right <= stop:
                continue
            pos = 2 * ref
            properties = block[pos + 1:pos + 1 + block[pos]]
            if dict(core._iter_sprms(properties)).get(0x2A48) == b"\x01":
                text = wd[left:right].decode("utf-16-le")
                formatted[left:right] = text.translate(SUPERSCRIPT).encode("utf-16-le")
    if formatted != wd:
        doc.paragraphs = core._read_paragraphs(formatted, table, start, stop)


def legacy_blocks(data):
    from struct import error as StructError
    from wps2md import parse, WpsParseError

    try:
        doc = parse(data)
        if b"\x48\x2a\x01" in data and doc.paragraphs and doc.encoding == "utf-16-le":
            legacy_superscripts(data, doc)
    except (WpsParseError, OSError, StructError) as exc:
        raise ValueError("无法提取 DOC/WPS，请确认是未加密的 Word 二进制格式，或另存为 DOCX。") from exc
    if doc.paragraphs:
        for index, part in enumerate(doc.paragraphs, 1):
            yield index, part.text, part.in_table
    else:
        for index, line in enumerate(doc.main_text.splitlines(), 1):
            yield index, line, False


def legacy_word(path, start, limit, _):
    data = path.read_bytes()
    if data.startswith(b"PK\x03\x04"):
        return word(BytesIO(data), start, limit, None)
    blocks = islice(legacy_blocks(data), start-1, start-1+limit)
    return {"notice": LEGACY_NOTICE, "blocks": [
        {"block": i, "text": text, "in_table": table} for i, text, table in blocks
    ]}


def slide_items(shapes):
    for shape in shapes:
        if shape.has_text_frame:
            yield {"shape": shape.name, "text": shape.text}
        elif shape.has_table:
            yield {"shape": shape.name, "rows": cells(([cell.text for cell in row.cells] for row in shape.table.rows), 1)}
        elif hasattr(shape, "shapes"):
            yield from slide_items(shape.shapes)


def slides(path, start, limit, _):
    from pptx import Presentation

    deck = Presentation(path)
    slides = []
    for index, slide in enumerate(islice(deck.slides, start - 1, start - 1 + limit), start):
        record = {"slide": index, "items": list(slide_items(slide.shapes))}
        if slide.has_notes_slide:
            frame = slide.notes_slide.notes_text_frame
            if frame is not None and frame.text:
                record["notes"] = frame.text
        slides.append(record)
    return {"slide_count": len(deck.slides), "slides": slides}


READERS = {".pdf": pdf, ".ofd": ofd, ".xlsx": excel, ".xlsm": excel,
           ".doc": legacy_word, ".wps": legacy_word, ".docx": word, ".pptx": slides}


def document_fragments(stream, suffix):
    """Yield positions with visible text. Do not materialize whole sheets or run formulas."""
    if suffix in (".doc", ".wps"):
        data = stream.getvalue()
        if data.startswith(b"PK\x03\x04"):
            suffix = ".docx"
        else:
            for index, text, table in legacy_blocks(data):
                marker = " · 表格" if table else ""
                yield f"旧格式第 {index} 段{marker} · 须核原件", text
            return
    if suffix == ".pdf":
        from pypdf import PdfReader

        for index, page in enumerate(PdfReader(stream).pages, 1):
            yield f"第 {index} 页", page.extract_text()
    elif suffix == ".ofd":
        with ofd_pages(stream) as (count, read):
            for index in range(count):
                yield f"第 {index + 1} 页 · OFD 文字层，须核原页", read(index)
    elif suffix == ".xlsx":
        from openpyxl import load_workbook
        from openpyxl.worksheet.formula import ArrayFormula, DataTableFormula

        with closing(load_workbook(stream, read_only=True, data_only=False)) as book:
            for sheet in book.worksheets:
                sheet.reset_dimensions()
                with closing(sheet.iter_rows()) as rows:
                    for index, row in enumerate(rows, 1):
                        content = "  ".join(f"{cell.coordinate}={cell.value}" for cell in row
                                            if cell.value is not None and not isinstance(cell.value, (ArrayFormula, DataTableFormula)))
                        if content:
                            yield f"{sheet.title} 第 {index} 行", content
    elif suffix == ".docx":
        from docx import Document

        doc = Document(stream)
        for index, _, _, removed, content in numbered_blocks(doc):
            if removed:
                continue
            if "rows" in content:
                for row in content["rows"]:
                    yield f"第 {index} 块 表格第 {row['row']} 行", "  ".join(row["cells"])
            else:
                yield f"第 {index} 块", content["text"]
    elif suffix == ".pptx":
        from pptx import Presentation

        for index, slide in enumerate(Presentation(stream).slides, 1):
            for item in slide_items(slide.shapes):
                yield f"第 {index} 张", item.get("text", "")
                for row in item.get("rows", []):
                    yield f"第 {index} 张 表格第 {row['row']} 行", "  ".join(row["cells"])
            if slide.has_notes_slide and (frame := slide.notes_slide.notes_text_frame) is not None:
                yield f"第 {index} 张备注", frame.text


def document_text(data, suffix, limit):
    """Plain text for later offline searches. Keep source locators in the index."""
    from zipfile import BadZipFile
    from pypdf.errors import PyPdfError
    from openpyxl.utils.exceptions import InvalidFileException

    parts, size = [], 0
    try:
        with closing(document_fragments(BytesIO(data), suffix)) as fragments:
            for position, text in fragments:
                text = " ".join(text.split())
                if not text:
                    continue
                block = f"【{position}】{text}\n"
                parts.append(block[:limit - size])
                size += len(block)
                if size > limit:
                    return "".join(parts), "truncated"
    except (BadZipFile, PyPdfError, InvalidFileException, KeyError) as exc:
        raise ValueError(f"无法抽取 {suffix} 正文，请核对文件格式和加密状态：{exc}") from exc
    return "".join(parts), "full" if parts else "metadata"


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="按页、行或文档块读取办公文件，保留原文位置。")
    parser.add_argument("input", type=Path)
    parser.add_argument("--start", type=int, default=1)
    parser.add_argument("--limit", type=int, default=12)
    parser.add_argument("--sheet", help="Excel 工作表名，缺省读活动表")
    parser.add_argument("--formula-cache", action="store_true", help="Excel 同时读取已有公式缓存，标记缺失和错误值")
    args = parser.parse_args()
    if args.start < 1 or args.limit < 1:
        parser.error("--start 和 --limit 必须大于零")
    suffix = args.input.suffix.lower()
    if suffix not in READERS:
        parser.error(f"不支持 {suffix}，可读 {', '.join(READERS)}")
    if (args.sheet or args.formula_cache) and suffix not in {".xlsx", ".xlsm"}:
        parser.error("--sheet 和 --formula-cache 仅用于 Excel")
    try:
        if args.formula_cache:
            result = excel(args.input, args.start, args.limit, args.sheet, include_formula_cache=True)
        else:
            result = READERS[suffix](args.input, args.start, args.limit, args.sheet)
    except (KeyError, ValueError) as error:
        parser.error(str(error))
    if suffix == ".pdf" and any(not page["text"].strip() for page in result["pages"]):
        result["notice"] = "部分页没有文字层。用 PDF 技能的 convert_pdf_to_images.py 按 --start 和 --limit 导出原页核对。"
    print(json.dumps({"file": str(args.input)} | result, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()

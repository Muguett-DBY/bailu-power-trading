import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from docx import Document
from docx.oxml import OxmlElement
from openpyxl import Workbook, load_workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.worksheet.formula import ArrayFormula, DataTableFormula
from pptx import Presentation
from pypdf import PdfWriter
from pypdf.generic import ArrayObject, DictionaryObject, NameObject, RectangleObject, TextStringObject

import read_file
import reconcile
import report as report_module
from report import load_report, settlement_report, write_reports


SKILLS = Path(__file__).resolve().parents[1] / "skills/office"


class OfficeTest(unittest.TestCase):
    def test_period_errors_keep_their_cells_without_blocking_other_months(self):
        spec = reconcile.load_spec(reconcile.DEFAULT_SPEC)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "汇总.xlsx"
            book = Workbook()
            sheet = book.active
            sheet.title = spec["sheet"]
            sheet.append(["无关列", "结算金额", "月份", "购电量"])
            sheet.append(["=1000+42", 300, "=C3-1", 10])
            sheet.append(["=A1", 140, "2026-02", 12])
            sheet.append(["=5", 50, "#N/A", 20])
            sheet.append(["=B2"])
            book.save(path)
            pages = ["结算月份：2026-02\n结算电量：12 MWh\n应付金额：140 元"]
            with patch("reconcile.pdf_pages", return_value=pages), patch(
                    "read_file.formula_cache", wraps=read_file.formula_cache) as cache:
                data = reconcile.reconcile(path, ["2.pdf"], spec)
            self.assertEqual([item[2] for item in cache.call_args.args[-1]], ["C2"])
            self.assertEqual(data["summary"], {"match": 2, "different": 0, "missing": 2})
            missing = [item["workbook_evidence"] for item in data["findings"] if item["status"] == "missing"]
            self.assertEqual([item["cell"] for item in missing], ["C2", "C4"])
            self.assertEqual(missing[0]["formula"], "=C3-1")
            self.assertEqual(missing[1]["cell_error"], "#N/A")
            self.assertIn("C2", str(settlement_report(data)["tables"]))

    def test_office_indexes_upgrade_in_place_and_return_the_matching_location(self):
        cli = Path(__file__).resolve().parents[1] / "scripts/project_knowledge.py"
        with tempfile.TemporaryDirectory() as temp:
            def run(*args):
                cmd = [sys.executable, str(cli), "--project", temp, *args]
                result = subprocess.run(cmd, capture_output=True, encoding="utf-8")
                self.assertEqual(result.returncode, 0, result.stderr)
                return json.loads(result.stdout)

            src = Path(temp) / "材料"
            src.mkdir()
            book = Workbook()
            book.active["D6"] = "零售套餐"
            book.save(src / "电量.xlsx")
            doc = Document()
            doc.add_paragraph("售电公司资质")
            doc.add_paragraph("分时电价")
            doc.add_paragraph("发电企业统一打包")
            doc.add_paragraph("售电公司合同统一打包，第 20 条")
            doc.save(src / "合同.docx")
            deck = Presentation()
            slide = deck.slides.add_slide(deck.slide_layouts[0])
            slide.notes_slide.notes_text_frame.text = "调峰辅助服务"
            deck.save(src / "简报.pptx")
            ofd = src / "价格通知.ofd"
            with ZipFile(ofd, "w") as z:
                z.writestr("OFD.xml", '<OFD xmlns="urn:ofd"><DocBody><DocRoot>/Doc/Document.xml</DocRoot></DocBody></OFD>')
                z.writestr("Doc/Document.xml", '<Document><Pages><Page BaseLoc="B.xml"/>'
                           '<Page BaseLoc="Pages/A.xml"/></Pages></Document>')
                z.writestr("Doc/Pages/A.xml", '<Page><TextObject><TextCode>谷段</TextCode>'
                           '<TextCode>浮动比例</TextCode></TextObject></Page>')
                z.writestr("Doc/B.xml", '<Page><TextObject Visible="false"><TextCode>未公布</TextCode></TextObject></Page>')
            page = read_file.ofd(ofd, 2, 1, None)
            self.assertEqual((page["page_count"], page["pages"]), (2, [{"page": 2, "text": "谷段浮动比例"}]))
            self.assertEqual(run("import", "材料", "--summary")["summary"]["imported"], 4)
            result = run("import", "材料", "--extract", "--summary")
            self.assertEqual(result["summary"]["indexed"], 4)
            self.assertNotIn("entries", result)
            for query, location in (("零售套餐", "第 6 行"), ("分时电价", "第 2 块"), ("调峰辅助服务", "第 1 张备注"),
                                    ("谷段浮动比例", "第 2 页")):
                self.assertIn(location, run("search", query)[0]["location"])
            for query in ("售电公司 统一打包", "统一打包 售电公司", "第20条 售电公司", "合同 统一打包"):
                self.assertIn("第 4 块", run("search", query)[0]["location"])
            self.assertIn("须核对全文", run("search", "资质", "分时电价")[0]["location"])
            self.assertEqual(run("search", "未公布"), [])
            self.assertEqual(run("import", "材料", "--extract", "--summary")["summary"]["already_imported"], 4)
            self.assertEqual(run("verify", "--summary"), {"verified": 4, "issues": []})

    def test_word_numbered_clauses_keep_their_positions_after_slicing(self):
        from io import BytesIO
        from docx.oxml import parse_xml
        from docx.oxml.ns import nsdecls

        doc = Document()
        nums = doc.part.numbering_part.element
        nums.append(parse_xml(f"""<w:abstractNum {nsdecls('w')} w:abstractNumId="17">
            <w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="chineseCounting"/>
            <w:lvlText w:val="第%1条"/></w:lvl>
            <w:lvl w:ilvl="1"><w:start w:val="1"/><w:numFmt w:val="decimal"/>
            <w:lvlText w:val="（%2）"/></w:lvl></w:abstractNum>"""))
        nums.append(parse_xml(f"""<w:num {nsdecls('w')} w:numId="26"><w:abstractNumId w:val="17"/>
            <w:lvlOverride w:ilvl="0"><w:startOverride w:val="10"/></w:lvlOverride></w:num>"""))
        for item, level in [("交易时序", 0), ("日前", 1), ("实时", 1), ("市场结算", 0), ("电量", 1)]:
            num = doc.add_paragraph(item)._p.get_or_add_pPr().get_or_add_numPr()
            num.get_or_add_numId().val = 26
            num.get_or_add_ilvl().val = level
        data = BytesIO()
        doc.save(data)
        rows = read_file.word(data, 3, 3, None)["blocks"]
        self.assertEqual([r["text"] for r in rows], ["（2） 实时", "第十一条 市场结算", "（1） 电量"])
        records = list(read_file.document_fragments(data, ".docx"))
        self.assertEqual(records[0][1], "第十条 交易时序")
        self.assertEqual(records[3], ("第 4 块", "第十一条 市场结算"))

    def test_word_never_silently_drops_a_formula_image(self):
        p = Document().add_paragraph("如果")
        p.add_run()._r.append(OxmlElement("w:object"))
        p.add_run(">2，按2取值。")
        self.assertEqual(read_file.word_text(p._p), "如果〔图或公式见原件〕>2，按2取值。")

    def test_word_keeps_numeric_powers_and_plain_coefficients(self):
        doc = Document()
        p = doc.add_paragraph("U2 = Q × (1-X)")
        p.add_run("2").font.superscript = True
        p.add_run(" + 10")
        p.add_run("-3").font.superscript = True
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "偏差资金.docx"
            doc.save(path)
            self.assertEqual(read_file.word(path, 1, 1, None)["blocks"][0]["text"], "U2 = Q × (1-X)² + 10⁻³")
            body, _ = read_file.document_text(path.read_bytes(), ".docx", 100)
            self.assertIn("U2 = Q × (1-X)² + 10⁻³", body)

    def test_legacy_word_locators_use_paragraphs_and_respect_the_actual_container(self):
        from types import SimpleNamespace
        parts = [SimpleNamespace(text="公告", in_table=False), SimpleNamespace(text="挂牌交易", in_table=True)]
        with patch("wps2md.parse", return_value=SimpleNamespace(paragraphs=parts)):
            text, state = read_file.document_text(b"sample", ".wps", 400)
            self.assertIn("【旧格式第 2 段 · 表格 · 须核原件】挂牌交易", text)
            self.assertEqual(state, "full")
        with tempfile.TemporaryDirectory() as tmp:
            doc = Document()
            doc.add_paragraph("月内交易")
            src = Path(tmp) / "通知.wps"
            doc.save(src)
            self.assertEqual(read_file.legacy_word(src, 1, 1, None)["blocks"][0]["text"], "月内交易")
            self.assertEqual(read_file.document_text(src.read_bytes(), ".wps", 400)[0], "【第 1 块】月内交易\n")
        with self.assertRaisesRegex(ValueError, "DOC/WPS"):
            read_file.document_text(b"invalid", ".doc", 100)

    def test_monthly_reconciliation_decimal_units_union_and_formula_evidence(self):
        spec = reconcile.load_spec(reconcile.DEFAULT_SPEC)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "总表.xlsx"
            book = Workbook()
            sheet = book.active
            sheet.title = spec["sheet"]
            sheet.append(["月份", "购电量", "结算金额"])
            sheet.append([202509, 2046, 745040])
            sheet.append(["2025/10/01", "=1+1", "#N/A"])
            sheet.append(["2025-11", 0, 0])
            sheet.append(["合计", 2046, 745040])
            book.save(path)
            pages = [
                ["结算月份：2025 年 9 月\n结算电量：2,046,001 kWh", "结算月份：2025-09", "应付金额：74.632 万元"],
                ["结算月份：2025-10\n结算电量：2 MWh\n应付金额：0 元"],
                ["结算月份：2025年12月\n结算电量：—"],
            ]
            with patch("reconcile.pdf_pages", side_effect=pages):
                data = reconcile.reconcile(path, ["9.pdf", "10.pdf", "12.pdf"], spec)
            self.assertEqual(data["summary"], {"match": 1, "different": 1, "missing": 6})
            energy, amount, missing, error, *rest = data["findings"]
            self.assertEqual(energy["delta_pdf_minus_workbook"], "0.001")
            self.assertEqual((amount["pdf"]["page"], amount["workbook"]["cell"]), (3, "C2"))
            self.assertEqual(float(amount["delta_pdf_minus_workbook"]), 1280)
            self.assertEqual(missing["workbook_evidence"]["formula"], "=1+1")
            self.assertEqual(error["workbook_evidence"]["cell_error"], "#N/A")
            self.assertEqual(rest[0]["workbook"]["normalized"], "0")
            self.assertEqual(rest[-2]["pdf_evidence"]["page"], 1)
            self.assertEqual(rest[-1]["pdf_evidence"], {"source": "12.pdf", "absent_label": "应付金额"})
            self.assertEqual(energy["pdf"]["unit_source"], "printed")
            self.assertEqual(energy["workbook"]["unit_source"], "spec")
            result = settlement_report(data)
            out = path.with_name("核对")
            write_reports(result, out, ["xlsx"], reconciliation=data)
            self.assertEqual(load_report(out.with_suffix(".json"), True), result)
            with self.assertRaises(FileExistsError):
                write_reports(result, out, ["docx"], reconciliation=data)
            self.assertFalse(out.with_suffix(".docx").exists())

    def test_split_labels_and_accounting_amounts_keep_their_printed_signs(self):
        spec = {**reconcile.load_spec(reconcile.DEFAULT_SPEC), "pdf_next_line": True}
        pages = ["结算月份：\n2025年3月\n结算电量：\n应付金额：\n（1,280.00）元"]
        with patch("reconcile.pdf_pages", return_value=pages):
            bill = reconcile.bills(["march.pdf"], spec)["2025-03"]
        self.assertNotIn("normalized", bill["购电侧结算电量"])
        self.assertEqual(bill["结算金额"]["raw"], "(1,280.00)")
        self.assertEqual(bill["结算金额"]["normalized"], "-1280.00")

    def test_printed_units_multiple_fields_and_month_missing_from_both_sources(self):
        spec = reconcile.load_spec(reconcile.DEFAULT_SPEC)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "总表.xlsx"
            book = Workbook()
            sheet = book.active
            sheet.title = spec["sheet"]
            sheet.append(["月份", "购电量（万千瓦时）", "结算金额[万元]"])
            sheet.append(["2025-12", 204.6, 74.632])
            book.save(path)
            text = "结算月份：2025年12月  结 算 电 量（kW·h）：2,046,000    应付金额：746,320 元"
            with patch("reconcile.pdf_pages", return_value=[text]):
                data = reconcile.reconcile(path, ["账单.pdf"], spec, expect_months=("2025-12", "2026-01"))
            self.assertEqual(data["summary"], {"match": 2, "different": 0, "missing": 2})
            power, amount, gap, _ = data["findings"]
            self.assertEqual(power["workbook"]["unit_cell"], "B1")
            self.assertEqual(power["pdf"]["unit_source"], "label")
            self.assertEqual(amount["workbook"]["unit_source"], "header")
            self.assertEqual((gap["period"], gap["missing"]), ("2026-01", ["总表缺少月份", "账单缺少月份"]))
            self.assertIn("B1", settlement_report(data)["tables"][0]["rows"][0][3])
            self.assertIn("标签", settlement_report(data)["tables"][0]["rows"][0][4])
            with patch("reconcile.pdf_pages", return_value=[text.replace("2,046,000", "2,046,000 MWh")]):
                with self.assertRaisesRegex(ValueError, "单位冲突"):
                    reconcile.bills(["账单.pdf"], spec)
            with patch("reconcile.pdf_pages", return_value=[text + "  应付金额：3 元"]):
                with self.assertRaisesRegex(ValueError, "标签重复"):
                    reconcile.bills(["账单.pdf"], spec)

    def test_excel_display_units_and_printable_delivery(self):
        spec = reconcile.load_spec(reconcile.DEFAULT_SPEC)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "总表.xlsx"
            book = Workbook()
            sheet = book.active
            sheet.title = spec["sheet"]
            sheet.append(["月份", "购电量", "结算金额"])
            sheet.append(["2025-12", 204.6, 74.504])
            sheet["B2"].number_format = '#,##0.000" 万千瓦时"'
            sheet["C2"].number_format = '0.0000"万元";[Red]-0.0000"万元"'
            book.save(path)
            text = "结算月份：2025年12月\n结算电量：2,046,000 kWh\n应付金额：746,320.00 元"
            with patch("reconcile.pdf_pages", return_value=[text]):
                data = reconcile.reconcile(path, ["十二月.pdf"], spec)
            self.assertEqual(data["summary"], {"match": 1, "different": 1, "missing": 0})
            self.assertEqual(data["findings"][1]["workbook"]["unit_source"], "format")
            sheet["B2"].number_format = "#,##0.000万千瓦时"
            sheet["C2"].number_format = r"0.0000\万\元"
            book.save(path)
            self.assertEqual(reconcile.workbook_rows(path, spec)[0]["2025-12"]["结算金额"]["normalized"], "745040")
            self.assertEqual(reconcile.format_unit('#,##0.00"万"kW·h'), "万kW·h")
            for unit, expected in (("万度", "100000"), ("亿度", "1000000000")):
                quantity = reconcile.quantity(10, "kWh", "kWh", {"number_format": "0.00" + unit})
                self.assertEqual(quantity["normalized"], expected)
            result = settlement_report(data)
            doc, xlsx, deck = write_reports(result, path.with_name("复核"), ["docx", "xlsx", "pptx"])
            detail = load_workbook(xlsx)["明细 1"]
            self.assertEqual((detail["F2"].value, detail["F3"].value, detail["G3"].value), (0, 1280, .01))
            self.assertEqual(detail.page_setup.fitToWidth, 1)
            self.assertTrue(detail.sheet_properties.pageSetUpPr.fitToPage)
            self.assertIn("月度汇总!C2", Document(doc).tables[0].cell(2, 3).text)
            slides = Presentation(deck).slides
            self.assertEqual(len(slides), 3)
            self.assertIn("账单比总表高", "".join(shape.text for shape in slides[1].shapes))
            self.assertIn("十二月.pdf · 第 1 页", slides[1].notes_slide.notes_text_frame.text)
            self.assertIn("月度汇总!B2", slides[2].notes_slide.notes_text_frame.text)
            sheet["B1"] = "购电量（兆瓦时）"
            book.save(path)
            with self.assertRaisesRegex(ValueError, "B2.*单位冲突"):
                reconcile.workbook_rows(path, spec)
            for fmt in ('0.0,"MWh"', '0.0%', '0"万元";0"元"', '0.00万元;[Red]-0元', '0.00"元/千瓦时"'):
                with self.assertRaises(ValueError):
                    reconcile.format_unit(fmt)

    def test_monthly_reconciliation_rejects_ambiguous_bills(self):
        spec = reconcile.load_spec(reconcile.DEFAULT_SPEC)
        with tempfile.TemporaryDirectory() as temp:
            bad = Path(temp) / "spec.json"
            bad.write_text(json.dumps({**spec, "fields": [None]}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "name"):
                reconcile.load_spec(bad)
        for line, error in [("结算电量：元", "单一数值"), ("结算电量：11,22 kWh", "单一数值"),
                            ("结算电量：34 元", "单位换算"), ("结算月份：2025-04", "月份不一致"),
                            ("应付金额：1 元\n应付金额：2 元", "标签重复")]:
            with self.subTest(line=line), patch("reconcile.pdf_pages", return_value=["结算月份：2025-03\n" + line]):
                with self.assertRaisesRegex(ValueError, error):
                    reconcile.bills(["a.pdf"], spec)
        with patch("reconcile.pdf_pages", return_value=["结算月份：2025-03"]):
            with self.assertRaisesRegex(ValueError, "月份 .*重复"):
                reconcile.bills(["a.pdf", "b.pdf"], spec)

    def test_excel_reads_actual_rows_and_columns_beyond_declared_dimensions(self):
        with tempfile.TemporaryDirectory() as temp:
            original = Path(temp) / "original.xlsx"
            exported = Path(temp) / "summary.xlsx"
            book = Workbook()
            book.active["A1"] = "月份"
            book.active["C3"] = 120
            book.save(original)
            with ZipFile(original) as source, ZipFile(exported, "w") as target:
                for name in source.namelist():
                    data = source.read(name)
                    if name == "xl/worksheets/sheet1.xml":
                        data = data.replace(b'<dimension ref="A1:C3"', b'<dimension ref="A1"')
                    target.writestr(name, data)
            self.assertEqual(read_file.excel(exported, 2, 3, None)["rows"], [
                {"row": 2, "cells": []}, {"row": 3, "cells": [None, None, 120]},
            ])
            self.assertEqual(read_file.excel(exported, 4, 3, None)["rows"], [])

    def test_excel_formula_cache_distinguishes_zero_missing_and_formula_like_text(self):
        with tempfile.TemporaryDirectory() as temp:
            original = Path(temp) / "original.xlsx"
            exported = Path(temp) / "summary.xlsx"
            book = Workbook()
            book.active["A2"] = "=1+1"
            book.active["B2"] = "=1-1"
            book.active["C2"] = "=2-2"
            book.active["C2"].data_type = "s"
            book.save(original)
            with ZipFile(original) as source, ZipFile(exported, "w") as target:
                for name in source.namelist():
                    data = source.read(name)
                    if name == "xl/worksheets/sheet1.xml":
                        data = data.replace(b"<f>1-1</f><v></v>", b"<f>1-1</f><v>0</v>")
                    target.writestr(name, data)
            result = read_file.excel(exported, 2, 1, None, include_formula_cache=True)
            self.assertEqual(result["rows"], [{"row": 2, "cells": ["=1+1", "=1-1", "=2-2"]}])
            self.assertEqual(result["formulas"], [
                {"cell": "A2", "formula": "=1+1", "cached_value": None, "cache_status": "missing"},
                {"cell": "B2", "formula": "=1-1", "cached_value": 0, "cache_status": "available"},
            ])

    def test_one_source_three_outputs(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp) / "2026.11结算"
            source = base.with_suffix(".json")
            source.write_text('''{"title":"结算说明","summary":["核对第十一期"],"notes":["保留负值"],
                "tables":[{"title":"明细","columns":["差额","来源"],"rows":[[0.0000000000000000001,"=1+1"]]}],
                "sources":["原始账单第 3 页"]}''', encoding="utf-8")
            report = load_report(source)
            doc, xlsx, deck = write_reports(report, base, ["docx", "xlsx", "pptx"])
            self.assertEqual(xlsx.name, "2026.11结算.xlsx")
            document = Document(doc)
            self.assertEqual(document.tables[0].cell(1, 0).text, "0.0000000000000000001")
            book = load_workbook(xlsx)
            self.assertEqual(book["明细 1"]["B2"].value, "=1+1")
            self.assertEqual(book["明细 1"]["B2"].data_type, "s")
            book.close()
            self.assertIn("原始账单第 3 页", Presentation(deck).slides[-1].notes_slide.notes_text_frame.text)
            self.assertEqual(read_file.excel(xlsx, 2, 12, "明细 1")["rows"], [
                {"row": 2, "cells": ["0.0000000000000000001", "=1+1"]},
            ])
            self.assertEqual(read_file.word(doc, 2, 1, None)["blocks"][0], {"block": 2, "text": "摘要"})
            self.assertEqual(read_file.slides(deck, 2, 1, None)["slides"][0]["slide"], 2)
            self.assertEqual(read_file.slides(deck, 5, 1, None)["slides"][0]["notes"], "原始账单第 3 页")
            with self.assertRaises(FileExistsError):
                write_reports(report, base, ["docx"])

    def test_excel_chart_tab_formats_and_special_formulas(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "models.xlsx"
            book = Workbook()
            sheet = book.active
            sheet["A1"] = ArrayFormula("A1:A2", "=ROW(A1:A2)")
            sheet["B1"] = 0.15
            sheet["B1"].number_format = "0.0%"
            sheet["C1"] = 123
            sheet["C1"].number_format = '0.0" MWh"'
            sheet["D2"] = DataTableFormula("D2:D5", dt2D=True)
            chart = BarChart()
            chart.add_data(Reference(sheet, min_col=2, min_row=1, max_row=1))
            chart_tab = book.create_chartsheet("Trend")
            chart_tab.add_chart(chart)
            book.active = chart_tab
            book.save(path)

            result = read_file.excel(path, 1, 2, None, include_formula_cache=True)
            self.assertEqual(result["sheet"], sheet.title)
            self.assertEqual(result["number_formats"], {"B1": "0.0%", "C1": '0.0" MWh"'})
            self.assertEqual(result["rows"][0]["cells"], ["=ROW(A1:A2)", 0.15, 123])
            self.assertEqual(result["special_formulas"]["A1"], {"t": "array", "ref": "A1:A2"})
            self.assertEqual(result["formulas"][1]["formula"]["ref"], "D2:D5")
            with self.assertRaisesRegex(ValueError, "数据工作表"):
                read_file.excel(path, 1, 2, "Trend")

    def test_word_revision_evidence_and_verified_output(self):
        with tempfile.TemporaryDirectory() as temp:
            original = Path(temp) / "tracked.docx"
            accepted = Path(temp) / "accepted.docx"
            document = Document()
            paragraph = document.add_paragraph("合同容量：")
            for name, tag, text in (("del", "delText", "30 MW"), ("ins", "t", "45 MW")):
                revision = OxmlElement(f"w:{name}")
                run = OxmlElement("w:r")
                node = OxmlElement(f"w:{tag}")
                node.text = text
                run.append(node)
                revision.append(run)
                paragraph._p.append(revision)
            document.save(original)
            original_bytes = original.read_bytes()

            block = read_file.word(original, 1, 1, None)["blocks"][0]
            self.assertEqual(block["text"], "合同容量：45 MW")
            self.assertEqual(block["revisions"], [{"type": "del", "text": "30 MW"}, {"type": "ins", "text": "45 MW"}])
            scripts = SKILLS / "docx/scripts"
            result = subprocess.run([sys.executable, str(scripts / "accept_changes.py"), str(original), str(accepted)],
                                    capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(read_file.word(accepted, 1, 1, None)["blocks"], [{"block": 1, "text": "合同容量：45 MW"}])
            self.assertEqual(original.read_bytes(), original_bytes)

            structural = Path(temp) / "structural.docx"
            output = Path(temp) / "timeout.docx"
            paragraph._p.get_or_add_pPr().append(OxmlElement("w:rPr"))
            paragraph._p.pPr[-1].append(OxmlElement("w:del"))
            document.add_paragraph("下一段")
            document.save(structural)
            with patch.object(sys, "path", [str(scripts), *sys.path]):
                command = runpy.run_path(str(scripts / "accept_changes.py"))["accept_changes"]
            with patch.dict(command.__globals__, {"run_soffice": lambda *args, **kwargs: self._soffice_timeout()}):
                _, message = command(str(structural), str(output))
            self.assertIn("timed out", message)
            self.assertFalse(output.exists())

    @staticmethod
    def _soffice_timeout():
        raise subprocess.TimeoutExpired("soffice", 10)

    def test_interrupted_report_publish_leaves_no_partial_batch(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "report"
            report = {"title": "月度结算", "summary": [], "notes": [], "sources": [], "tables": []}
            publish = Path.rename if report_module.os.name == "nt" else report_module.os.link

            def interrupt_after_publish(stage, target):
                publish(stage, target)
                if target.suffix == ".xlsx":
                    raise KeyboardInterrupt

            owner, name = (Path, "rename") if report_module.os.name == "nt" else (report_module.os, "link")
            with patch.object(owner, name, interrupt_after_publish), self.assertRaises(KeyboardInterrupt):
                write_reports(report, output, ["docx", "xlsx"])
            self.assertEqual(list(output.parent.iterdir()), [])
            self.assertEqual(len(write_reports(report, output, ["docx", "xlsx"])), 2)

    def test_pdf_choice_values_and_failed_geometry_exit(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "form.pdf"
            info = path.with_suffix(".json")
            scripts = SKILLS / "pdf/scripts"
            writer = PdfWriter()
            page = writer.add_blank_page(612, 792)
            widget = writer._add_object(DictionaryObject({
                NameObject("/Type"): NameObject("/Annot"),
                NameObject("/Subtype"): NameObject("/Widget"),
                NameObject("/FT"): NameObject("/Ch"),
                NameObject("/T"): TextStringObject("Region"),
                NameObject("/Rect"): RectangleObject([50, 50, 250, 100]),
                NameObject("/Opt"): ArrayObject([TextStringObject("N"), ArrayObject([
                    TextStringObject("S"), TextStringObject("South"),
                ])]),
            }))
            page[NameObject("/Annots")] = ArrayObject([widget])
            writer.root_object[NameObject("/AcroForm")] = writer._add_object(DictionaryObject({
                NameObject("/Fields"): ArrayObject([widget]),
            }))
            writer.write(path)
            subprocess.run([sys.executable, str(scripts / "extract_form_field_info.py"), str(path), str(info)],
                           capture_output=True, check=True, timeout=10)
            options = json.loads(info.read_text(encoding="utf-8"))[0]["choice_options"]
            self.assertEqual(options, [{"value": "N", "text": "N"}, {"value": "S", "text": "South"}])

            info.write_text(json.dumps({"form_fields": [{
                "page_number": 1, "description": "Region",
                "label_bounding_box": [20, 20, 60, 65], "entry_bounding_box": [30, 25, 90, 65],
            }]}), encoding="utf-8")
            result = subprocess.run([sys.executable, str(scripts / "check_bounding_boxes.py"), str(info)],
                                    capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 1)
            self.assertIn("FAILURE", result.stdout)

    def test_reconcile_representation_keeps_locations_and_deltas(self):
        data = json.loads('''{"summary":{"different":1,"missing":1},"findings":[
            {"period":"2026-10","field":"电量","status":"different","unit":"MWh","tolerance":"0.01",
             "workbook":{"source":"总表.xlsx","sheet":"月度","cell":"B2","normalized":"67.1023","raw":"67.1023","unit":"MWh","formula":"=SUM(C2:D2)"},
             "pdf":{"source":"十月.pdf","page":3,"normalized":"67.001","raw":"67001","unit":"kWh"},
             "delta_pdf_minus_workbook":"-0.1013"},
            {"period":"2026-11","field":"电量","status":"missing","unit":"MWh","tolerance":"0.01",
             "workbook_evidence":{"source":"总表.xlsx","sheet":"月度","cell":"B3","formula":"=SUM(C3:D3)"},
             "pdf_evidence":{"source":"十一月.pdf"},"missing":["总表公式无可用缓存","账单缺失"]}]}''')
        report = settlement_report(data)
        self.assertEqual(report["summary"], ["一致 0 项", "超差 1 项", "缺项 1 项"])
        first, second = report["tables"][0]["rows"]
        self.assertIn("月度!B2", first[3])
        self.assertIn("公式（使用文件内缓存） =SUM(C2:D2)", first[3])
        self.assertIn("十月.pdf · 第 3 页", first[4])
        self.assertEqual(first[5], "-0.1013")
        self.assertIn("月度!B3", second[3])
        self.assertIn("公式（无可用缓存） =SUM(C3:D3)", second[3])
        self.assertEqual(second[4], "十一月.pdf")
        self.assertEqual(second[-1], "总表公式无可用缓存、账单缺失")
        self.assertIn("十一月.pdf", report["sources"])

    def test_pdf_page_window_reports_empty_text(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "扫描件.pdf"
            pdf = PdfWriter()
            for _ in range(3):
                pdf.add_blank_page(width=612, height=792)
            pdf.write(path)
            self.assertEqual(read_file.pdf(path, 2, 1, None), {
                "page_count": 3, "pages": [{"page": 2, "text": ""}],
            })


if __name__ == "__main__":
    unittest.main()

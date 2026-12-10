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
import report as report_module
from report import load_report, settlement_report, write_reports


SKILLS = Path(__file__).resolve().parents[1] / "skills/office"


class OfficeTest(unittest.TestCase):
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

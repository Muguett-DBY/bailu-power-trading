"""A shared issuing page must not hide a missing attachment in the next answer."""
import unittest

import cite


class CitationTest(unittest.TestCase):
    def test_follow_up_needs_the_correct_attachment(self):
        report, quota = cite.references(["bj-carbon-report-2026-7-1", "bj-carbon-quota-2026-7-3"])
        self.assertEqual(cite.missing([report, quota], "京环发〔2026〕7号"), [report, quota])
        self.assertEqual(cite.missing([report, quota], report), [quota])
        self.assertEqual(cite.missing([quota], quota.replace(".docx", ".docx.invalid")), [quota])
        self.assertEqual(cite.missing([report, quota], report + "\n" + quota), [])

    def test_direct_pdf_page_and_unknown_id(self):
        rule, = cite.references(["cn-medium-2025-1656"] * 2)
        self.assertIn("202511261875764.pdf", rule)
        self.assertEqual(cite.missing([rule], rule.replace(".pdf", ".pdf#page=30")), [])
        self.assertEqual(cite.missing([rule], rule.replace("20581", "205810")), [rule])
        fake = rule.replace("[官方发布页](", "[").replace("20581)", "20581](https://example.org)")
        self.assertEqual(cite.missing([rule], fake), [rule])
        with self.assertRaisesRegex(ValueError, "unknown-id"):
            cite.references(["unknown-id"])

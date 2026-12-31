import json
import tempfile
import unittest
import unittest.mock
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from types import SimpleNamespace

import lookup
from project_knowledge import save_source

LIBRARY = Path(__file__).resolve().parents[1] / "knowledge"


class LookupTest(unittest.TestCase):
    def test_citations_pair_only_the_named_annex_with_its_notice(self):
        users = [["北京", "绿电", "抵碳排"], ["北京", "碳", "配额"], ["虚拟电厂参与电力市场交易工作指引"]]
        green, quota, market = (r["results"][0] for r in lookup.lookup_many(LIBRARY, None, users, limit=1))
        report, allowance = green["citations"][0], quota["citations"][0]
        self.assertEqual(green["citation_ids"], ["bj-carbon-report-2026-7-1"])
        for row in report, allowance:
            self.assertIn("[官方发布页](https://www.beijing.gov.cn/", row)
        self.assertIn("核算和报告要求", report)
        self.assertIn("[附件1](", report)
        self.assertIn("439205726335.docx", report)
        self.assertNotIn("439206073730.docx", report)
        self.assertIn("配额核定方案", allowance)
        self.assertIn("[附件3](", allowance)
        self.assertIn("439206073730.docx", allowance)
        self.assertNotIn("439205726335.docx", allowance)
        self.assertIn("P020261201567486773944.pdf", market["citations"][0])
        self.assertNotIn(market["evidence_url"], market["citations"][0])

    def test_citation_only_output_omits_unverified_locators_and_keeps_pdf_pages(self):
        answer = lookup.lookup(LIBRARY, None, ["1741号第32条"], sources=["official"], limit=1)
        buf = StringIO()
        with redirect_stdout(buf):
            lookup.render_citations(answer)
        self.assertIn(".pdf#page=8)", buf.getvalue())
        buf = StringIO()
        with redirect_stdout(buf):
            lookup.render_citations({"results": [{"source": "project", "url": "https://user.example"},
                                                 {"source": "ecnote", "url": "https://ecnote.example"}], "issues": []})
        self.assertIn("待核", buf.getvalue())
        self.assertNotIn("https://", buf.getvalue())

    def test_handbook_requires_a_matching_title_and_annex_when_both_are_given(self):
        library = lookup.Library(LIBRARY, {"handbook"}, "")
        title = "《北京市重点碳排放单位配额核定方案》"

        def refs(basis):
            return library.citations_for({"source": "handbook", "basis": basis})

        self.assertFalse(refs(title + "（京环发〔2026〕7号附件1）"))
        self.assertFalse(refs("京环发〔2026〕7号附件30"))
        self.assertFalse(refs(title + "（京环发〔2024〕7号）"))
        self.assertIn("[附件3]", refs(title + "（京环发〔2026〕7号附件3）")[0])
        self.assertIn("W020260319811407885281.pdf", refs("《北京市2026年电力市场化交易方案》（京管发〔2025〕4号）")[0])
        with tempfile.TemporaryDirectory() as td:
            isolated = lookup.Library(Path(td), {"handbook"}, "")
            self.assertFalse(isolated.citations_for({"source": "handbook", "basis": title}))

    def test_hebei_notice_date_and_subitems_after_a_page_break(self):
        library = lookup.Library(LIBRARY, {"registry", "official"}, "")
        official = library.citation(library.by_id["hebeinan-2026-772-1"])
        self.assertIn("pmos.he.sgcc.com.cn", official)
        self.assertNotIn("yuandian.space", official)
        terms = ["河北南网现货第四十七条"]
        before, after = [lookup.lookup(LIBRARY, None, terms, day=day, sources=["official"], limit=1)["results"][0]
                         for day in ("2026-08-31", "2026-09-01")]
        self.assertEqual([before["number"], after["number"]], ["冀发改运行〔2025〕1444号", "冀发改运行〔2026〕772号"])
        self.assertEqual((after["location"], after["through_page"]), ("PDF 第 66 页", "67"))
        self.assertIn("#page=66)", after["citations"][0])
        self.assertNotIn("yuandian.space", after["citations"][0])
        self.assertIn("代理用户运行日的用电需求曲线", after["excerpt"])
        self.assertEqual(after["excerpt"].count("竞价日 9:45 前"), 1)
        self.assertEqual("".join(after["warnings"]).count("105 页盖章 PDF"), 1)

    def test_explicit_edition_wins_over_date_but_cannot_be_invented(self):
        requests = [
            "《河北南部电网电力现货市场实施细则（V4.0版）》第47条",
            "河北南网现货 V4.0 版第47条",
            "《河北南部电网电力现货市场实施细则》Ｖ４．１ 第47条",
            "湖南中长期V2.0第14.3节",
            "河北南网现货（V4.10版）第47条",
            "冀发改运行〔2026〕772号附件3V4.0第47条",
        ]
        answers = lookup.lookup_many(LIBRARY, None, [[q] for q in requests], day="2026-12-14", limit=1)
        self.assertEqual([r["results"][0]["id"] for r in answers[:4]], [
            "hebeinan-2025-1444-4", "hebeinan-2025-1444-4", "hebeinan-2026-772-3", "hn-mid-2026-v2"])
        for reply in answers[4:]:
            self.assertFalse(reply["results"])
            self.assertIn("版本", reply["issues"][0])

    def test_same_title_revised_from_articles_to_decimal_sections(self):
        terms = [["湖南省电力中长期市场实施细则" + ref] for ref in ("第206条", "第14.3节")]
        before = lookup.lookup_many(LIBRARY, None, terms, day="2026-05-01", sources=["official"])
        after = lookup.lookup_many(LIBRARY, None, terms, day="2026-12-14", sources=["official"])
        self.assertEqual(before[0]["results"][0]["id"], "hn-mid-2026-21")
        self.assertFalse(before[1]["results"])
        self.assertIn("条文编号", before[1]["issues"][0])
        self.assertFalse(after[0]["results"])
        self.assertIn("分节编号", after[0]["issues"][0])
        self.assertEqual(after[1]["results"][0]["id"], "hn-mid-2026-v2")
        checks = ["湖南省电力现货市场交易实施细则第8.4.2.1.1.1节", "湖南省电力调频辅助服务市场交易实施细则第4.11节",
                  "湖南省电力市场计量实施细则第9.3.2节", "湘监能〔2026〕40号第8.6.3.2节"]
        rows = lookup.lookup_many(LIBRARY, None, [[q] for q in checks], sources=["official"], limit=1)
        self.assertEqual([r["results"][0]["location"] for r in rows], [f"PDF 第 {n} 页" for n in (158, 240, 269, 170)])
        self.assertIn("9:50", rows[-1]["results"][0]["excerpt"])
        clause = lookup.lookup(LIBRARY, None, ["湖南省电力中长期市场实施细则附件2出清算法第1.1节"],
                               sources=["official"])["results"][0]
        self.assertEqual((clause["id"], clause["location"]), ("hn-auction-2026-v2", "PDF 第 122 页"))

    def test_official_scans_link_each_side_of_a_page_break(self):
        terms = ["东北监能市场〔2026〕62号第11条", "东北监能市场〔2026〕62号第13条",
                 "东北监能市场〔2026〕15号第146条", "湘监能〔2026〕21号第202条"]
        hourly, final, trial, dispute = [r["results"][0] for r in lookup.lookup_many(
            LIBRARY, None, [[term] for term in terms], sources=["official"], limit=1)]
        self.assertEqual((hourly["location"], hourly["through_page"]), ("原图 第 4 页", "5"))
        self.assertIn("三者取小", hourly["excerpt"])
        self.assertIn("W020261208279316009083.png", hourly["attachment_url"])
        self.assertNotEqual(hourly["attachment_url"], hourly["continuation_url"])
        self.assertNotEqual(hourly["image_sha256"], hourly["continuation_sha256"])
        self.assertNotIn("13日印发", final["excerpt"])
        self.assertEqual(trial["location"], "原图 第 40 页")
        self.assertNotIn("名词解释", trial["excerpt"])
        self.assertIn("第三十九条", dispute["excerpt"])
        self.assertTrue(dispute["attachment_url"].endswith("#page=62"))
        self.assertIn("修订", dispute["version_status"])

    def test_amendment_switches_only_changed_articles_on_effective_day(self):
        queries = [["甘监能市场〔2025〕212号第" + str(n) + "条"] for n in (38, 41, 42, 88, 89, 52)]
        before = lookup.lookup_many(LIBRARY, None, queries, day="2026-10-18", limit=1)
        after = lookup.lookup_many(LIBRARY, None, queries, day="2026-10-19", limit=1)
        self.assertTrue(all(r["results"][0]["id"] == "gs-medium-2025-212" for r in before))
        self.assertIn("报装容量", before[3]["results"][0]["excerpt"])
        rows = [r["results"][0] for r in after]
        self.assertEqual([r.get("action") for r in rows], ["修订", "修订", "新增", "删除", "修订", None])
        for row, needle in zip(rows, ("净值为零", "正当理由", "未办理完毕", "删除原文", "8760", "日历天数平均分解至每日的相应时段")):
            self.assertIn(needle, row["excerpt"])
        direct = lookup.lookup(LIBRARY, None, [rows[1]["title"], "第41条"], sources=["official"])
        self.assertEqual(direct["results"][0]["line"], rows[1]["line"])
        self.assertFalse(lookup.lookup(LIBRARY, None, ["甘肃212号第88条", "报装容量"])["results"])

    def test_jiangxi_switch_preserves_old_numbers_and_printed_gaps(self):
        qs = [["江西中长期第49条"], ["江西现货第49条"], ["江西结算第89条"]]
        early = lookup.lookup_many(LIBRARY, None, qs, day="2026-02-01", limit=1)
        end = lookup.lookup_many(LIBRARY, None, qs, day="2026-12-31", limit=1)
        after = lookup.lookup_many(LIBRARY, None, qs, day="2027-01-01", limit=1)
        self.assertEqual(early[0]["results"][0]["id"], "jx-2025-118-medium")
        self.assertEqual(end[0]["results"][0]["id"], "jx-medium-2026-32")
        self.assertEqual(end[1]["results"][0]["id"], "jx-2025-118-spot")
        self.assertFalse(end[2]["results"])
        self.assertIn("第191页", end[2]["issues"][0])
        self.assertIn("新能源机制电量", after[0]["results"][0]["excerpt"])
        self.assertIn("储能申报", after[1]["results"][0]["excerpt"])
        self.assertEqual(after[2]["results"][0]["id"], "jx-2026-120-settlement")
        answers = lookup.lookup_many(LIBRARY, None, [
            ["截至2026年12月31日，江西中长期第49条"], ["2027-01-01 江西中长期第49条"],
            ["江西省电力中长期市场实施细则5.0版第49条"], ["江西现货4.0修订版第49条"],
            ["江西现货5.1版第49条"],
        ], limit=1)
        self.assertEqual([r["results"][0]["id"] for r in answers[:4]], [
            "jx-medium-2026-32", "jx-2026-120-medium", "jx-2026-120-medium", "jx-2025-118-spot"])
        self.assertFalse(answers[-1]["results"])
        cover, short, full, early = lookup.lookup_many(LIBRARY, None, [
            ["江西省电力市场规则（5.0版）第49条"],
            ["《江西省电力市场规则（5.0版）》现货实施细则第49条"],
            ["江西省电力市场规则（试行4.0修订版）", "江西省电力现货交易实施细则", "第49条"],
            ["2026-01-20 江西现货第49条"],
        ])
        self.assertFalse(cover["results"])
        self.assertIn("各细则独立编号", cover["issues"][0])
        self.assertEqual(short["results"][0]["id"], "jx-2026-120-spot")
        self.assertEqual(full["results"][0]["id"], "jx-2025-118-spot")
        self.assertFalse(early["results"])
        with self.assertRaisesRegex(ValueError, "交易日"):
            lookup.lookup(LIBRARY, None, ["2027-01-01 江西中长期第49条"], day="2026-12-31")

    def test_regional_annexes_and_introductory_lines(self):
        data = lookup.lookup_many(LIBRARY, None, [["华中11号附件一第4条"], ["华中35号附件3", "报价"]],
                                  sources=["official"], region="华中区域", limit=1)
        curve, bidding = (r["results"][0] for r in data)
        self.assertEqual((curve["attachment_no"], curve["location"]), (1, "PDF 第 43 页"))
        self.assertIn("0.8—1.2", curve["excerpt"])
        self.assertTrue(bidding["attachment_url"].endswith("#page=27"))
        self.assertFalse(lookup.lookup(LIBRARY, None, ["华中11号附件1第4条"], region="重庆")["results"])
        rule = lookup.lookup(LIBRARY, None, ["江西省电力中长期市场实施细则第四十九条"])["results"][0]
        self.assertIn("每日的48时段", rule["excerpt"])
        self.assertNotIn("第五十条", rule["excerpt"])

    def test_citation_aliases_do_not_borrow_a_neighbouring_rule_or_annex(self):
        questions = ["蒙东现货第11条", "内蒙古东部结算的第56条", "蒙西结算第11条", "蒙东结算附录二第11条",
                     "内能源电力发〔2025〕8号第6.37节"]
        skipped, *answers = lookup.lookup_many(LIBRARY, None, [[q] for q in questions], limit=1)
        self.assertFalse(skipped["results"])
        self.assertIn("未列第十一条", skipped["issues"][0])
        self.assertEqual([a["results"][0]["id"] for a in answers], [
            "md-rules-2025-settlement", "mx-rules-2024-settlement", "md-rules-2025-adjustment",
            "md-rules-2025-directory"])
        self.assertFalse(answers[-1]["issues"])
        self.assertIn("十五个工作日", answers[0]["results"][0]["excerpt"])
        self.assertFalse(lookup.lookup(LIBRARY, None, [questions[0]], sources=["handbook"])["results"])
        unknown = lookup.lookup(LIBRARY, None, ["蒙东现货市场交易办法第11条"])
        self.assertFalse(unknown["results"])
        self.assertIn("文号", unknown["issues"][0])

    def test_split_markets_and_question_fast_path(self):
        questions = ["内蒙古2026年售电公司要签多少", "内蒙古西部2026年年度签约率是多少",
                     "河北省南网的调度曲线偏差考核怎么算", "蒙东和蒙西都适用吗"]
        both, west, south, vague = lookup.lookup_many(LIBRARY, None, [[q] for q in questions], limit=2)
        self.assertEqual({x["region"] for x in both["results"]}, {"蒙东", "蒙西"})
        self.assertTrue(all("签约" in x["title"] for x in both["results"]))
        self.assertIn("两个市场", both["issues"][-1])
        for reply, market in ((west, "蒙西"), (south, "河北南网")):
            self.assertEqual({x["region"] for x in reply["results"]}, {market})
            self.assertNotIn("两个市场", "".join(reply["issues"]))
            self.assertFalse(reply["scanned_bodies"])
        self.assertFalse(vague["results"])
        self.assertTrue(lookup.lookup(LIBRARY, None, [questions[1]], full_text=True)["scanned_bodies"])

    def test_related_handbook_topics_keep_place_value_and_citation_constraints(self):
        questions = [["山东零售合同偏差考核算进封顶吗？"], ["请问什么是需求响应"],
                     ["浙江2023年的山东零售封顶费"], ["山东2020年的绿电封顶价是多少"],
                     ["山东", "合同", "某未收录用户"], ["山东零售合同第999条能否解约"],
                     ["绿电成交后没发够，绿证怎么结？"]]
        replies = lookup.lookup_many(LIBRARY, None, questions, sources=["handbook"], limit=2)
        sd = replies[0]["results"][0]
        self.assertEqual((sd["match"], sd["region"]), ("related", "山东"))
        self.assertIn("偏差考核费", sd["excerpt"])
        self.assertIn("定义", replies[1]["results"][0]["title"])
        self.assertFalse(any(r["results"] for r in replies[2:6]))
        self.assertIn("1656号", replies[-1]["results"][0]["basis"])
        self.assertNotIn("region", replies[-1]["results"][0])
        self.assertFalse(lookup.lookup(LIBRARY, None, questions[0], sources=["handbook"], literal=True)["results"])
        self.assertFalse(lookup.lookup(LIBRARY, None, questions[0], sources=["handbook"], region="山西")["results"])

    def test_follow_up_does_not_cite_a_policy_based_only_on_a_shared_verb(self):
        reply = lookup.lookup(LIBRARY, None, ["那配额怎么核定"], limit=3)
        output = StringIO()
        with redirect_stdout(output):
            lookup.render_citations(reply)
        self.assertNotIn("输配电价", output.getvalue())
        self.assertIn("配额核定方案", output.getvalue())
        self.assertIn("候选", output.getvalue())

    def test_credit_evaluation_year_does_not_change_the_trade_year(self):
        qs = [["广西2026年售电公司的保险能占多少"], ["广西", "2026年", "履约保险"],
              ["广西2027年售电公司的保险能占多少"], ["广西2026年信用评价如何影响2027年售电履约"]]
        a, b, *current = lookup.lookup_many(LIBRARY, None, qs, sources=["handbook"], limit=3)
        for answer in (a, b):
            self.assertFalse(any("广西 2027 年" in row["title"] for row in answer["results"]))
        for answer in current:
            self.assertIn("广西 2027 年售电公司", answer["results"][0]["title"])
        self.assertTrue(lookup.lookup(LIBRARY, None, qs[1], sources=["handbook"], literal=True)["results"])
        other = lookup.lookup(LIBRARY, None, ["广西售电公司的保险能占多少"], day="2026-12-31", sources=["handbook"])
        self.assertFalse(any("广西 2027 年" in row["title"] for row in other["results"]))

    def test_start_year_and_bid_window_are_separate(self):
        words = ["贵州", "绿证", "机制电量"]
        for day, expected in (("2026-12-31", False), ("2027-01-01", True), ("2028-01-01", True)):
            rows = lookup.lookup(LIBRARY, None, words, day=day, sources=["handbook"])["results"]
            self.assertEqual(any(row["title"].startswith("贵州2027年起") for row in rows), expected)
            spoken = lookup.lookup(LIBRARY, None, ["贵州" + day[:4] + "年机制电量绿证结算"], sources=["handbook"])
            self.assertEqual(any(r["title"].startswith("贵州2027年起") for r in spoken["results"]), expected)
        current, earlier, power = lookup.lookup_many(LIBRARY, None, [
            ["冀北2026用户侧偏差系数"], ["冀北2025用户侧偏差系数"], ["冀北2026千瓦用户侧偏差系数"]], sources=["handbook"])
        self.assertIn("冀北2026年用户侧", current["results"][0]["title"])
        self.assertFalse(earlier["results"] or power["results"])
        quotes, bill = lookup.lookup_many(LIBRARY, None, [
            ["贵州670号附件一何时施行"], ["贵州670号附件二何时施行"]], day="2026-12-14")
        self.assertEqual(quotes["results"][0]["effective_on"], "2026-11-30")
        self.assertEqual(bill["results"][0]["status"], "尚未施行")
        self.assertFalse(quotes["scanned_bodies"] or bill["scanned_bodies"])

    def test_single_pdf_annexes_keep_source_pages_and_independent_statuses(self):
        pricing, draft = lookup.lookup_many(LIBRARY, None, [
            ["冀北1343号附件2联动价差分成比例"], ["请查冀发改运行〔2025〕1343号附件三的代理协议？"]
        ], sources=["official", "registry"], limit=1)
        hit = pricing["results"][0]
        self.assertEqual((hit["attachment_no"], hit["location"]), (2, "PDF 第 45 页"))
        self.assertTrue(hit["excerpt"].startswith("②双方约定"))
        self.assertTrue(hit["url"].endswith("#page=45"))
        self.assertIn("征求意见稿", draft["results"][0]["status"])

    def test_trial_deadline_does_not_include_imprint_on_next_scanned_page(self):
        scope, dispute, term = lookup.lookup_many(LIBRARY, None, [
            ["冀北1039号第3条"], ["冀北1039号第50条"], ["冀发改运行〔2024〕1039号第五十三条"]
        ], day="2026-05-01", limit=1)
        self.assertEqual(scope["results"][0]["through_page"], "4")
        self.assertIn("30天内", dispute["results"][0]["excerpt"])
        article = term["results"][0]
        self.assertTrue(article["url"].endswith("#page=20"))
        self.assertIn("复核", article["version_status"])
        self.assertEqual(article["excerpt"], "第五十三条 本方案自发布之日起实施，有效期1年。")
        self.assertNotIn("through_page", article)

    def test_ofd_section_links_to_the_original_page_and_includes_its_body(self):
        result = lookup.lookup_many(LIBRARY, None, [["青发改价格〔2024〕179号", "尖峰电价"]],
                                    sources=["official"], limit=1)[0]["results"][0]
        self.assertEqual(result["location"], "OFD 第 2 页")
        self.assertIn("一季度和四季度", result["excerpt"])
        self.assertNotIn("#page=", result["url"])

    def test_official_sources_keep_the_correct_attachment_region_and_page(self):
        requests = [["电力辅助服务市场基本规则", "第67条"], ["供电营业规则 第110条"],
                    ["安徽", "市场报价"], ["广东", "储能"], ["黑龙江省电力现货"]]
        items = [reply["results"][0] for reply in lookup.lookup_many(
            LIBRARY, None, requests, sources=["official"], limit=1)]
        self.assertTrue(items[0]["url"].endswith(".pdf#page=13"))
        self.assertIn("第六十七条", items[0]["excerpt"])
        self.assertIn("第一百一十条", items[1]["excerpt"])
        for hit, region, keyword in zip(items[2:], ["安徽", "广东", "黑龙江"], ["优化市场报价", "新型储能", "3.0版"]):
            self.assertEqual(hit["region"], region)
            self.assertIn(keyword, hit["title"])

    def test_multiple_lookups_are_independent_and_share_the_same_scan(self):
        queries = [["1656号第98条"], ["节点电价"], ["中长期", "交易周期"], ["未收录测试词xx"]]
        options = {"limit": 2, "sources": ["registry", "handbook", "official"], "full_text": True}
        separate = [lookup.lookup(LIBRARY, None, q, **options) for q in queries]
        with unittest.mock.patch.object(lookup, "body_text", wraps=lookup.body_text) as read:
            together = lookup.lookup_many(LIBRARY, None, queries, **options)
        self.assertEqual(separate, together)
        scans = [call.args[0] for call in read.call_args_list if len(call.args) == 2]
        self.assertLessEqual(len(scans), len(set(scans)) + 1)
        self.assertTrue(lookup.body_matches("华中监能市场规﹝２０２６﹞１１８号", ["华中监能市场规[2026]118号"]))
        self.assertTrue(lookup.body_matches("参照第20条", ["二十条"]))

    def test_optional_public_index_reuses_unchanged_text_and_invalidates_replacements(self):
        from lookup_index import matching_queries
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cache = root / ".bailu" / "ecnote-search.tsv"
            doc = root / "docs" / "EXAMPLE.md"
            doc.parent.mkdir()
            doc.write_text("成交 价格", encoding="utf-8")
            read = unittest.mock.Mock(side_effect=lambda path: lookup.fold(path.read_text(encoding="utf-8")))
            args = cache, {"EXAMPLE": root}, [("EXAMPLE", [(0, ["成交价格"]), (1, ["价格上限"])])], read
            for _ in range(2):
                self.assertEqual(matching_queries(*args), {("EXAMPLE", 0)})
            read.assert_called_once()
            doc.write_text("新文件中的电量", encoding="utf-8")
            self.assertEqual(matching_queries(*args), set())
            self.assertEqual(read.call_count, 2)

    def test_article_shorthand_reaches_verified_record_without_scanning_other_documents(self):
        last = lookup.lookup(LIBRARY, None, ["国务院令第722号第72条"], limit=1)["results"][0]
        self.assertEqual(last["source"], "official")
        self.assertIn("本条例自2020年1月1日起施行", last["excerpt"])
        self.assertIn("checked_on", last)
        self.assertEqual(lookup.fold("第 10 条 第 98 条 第101条 第110条 第1004条"),
                         "第十条第九十八条第一百零一条第一百一十条第一千零四条")
        with unittest.mock.patch.object(lookup, "body_text", wraps=lookup.body_text) as reads:
            response = lookup.lookup(LIBRARY, None, ["1656号第９８条"], limit=3)
        self.assertEqual(response["results"][0]["id"], "cn-medium-2025-1656")
        self.assertIn("第九十八条", response["results"][0]["excerpt"])
        self.assertLessEqual(reads.call_count, 6)

    def test_order_shorthands_cannot_jump_to_a_cross_reference(self):
        for phrase in ("20号令", "令第20号", "国家发展改革委令2024年第20号"):
            item = lookup.lookup(LIBRARY, None, [phrase + "第30条"], limit=1)["results"][0]
            self.assertEqual(item["title"], "电力市场运行基本规则")
            self.assertEqual(item["location"], "PDF 第 5 页")
        missing = lookup.lookup(LIBRARY, None, ["411号第99条"], sources=["official"])
        self.assertEqual(missing["results"], [])
        self.assertIn("未命中该条", missing["issues"][0])
        full = lookup.lookup(LIBRARY, None, ["411号第99条"], sources=["official"], full_text=True)
        self.assertEqual(full["results"], [])
        self.assertIn("未命中该条", full["issues"][0])

    def test_local_pdf_keeps_printed_gaps_and_uses_physical_pages(self):
        title = "内蒙古电力多边交易市场经营主体交易行为及信用评价实施细则"
        missing, following, user = lookup.lookup_many(
            LIBRARY, None, [[title + "第六条"], [title + "第7条"], ["蒙西电力市场结算实施细则第十五条"]],
            sources=["official"], full_text=True,
        )
        self.assertEqual(missing["results"], [])
        self.assertIn("未列第六条", missing["issues"][0])
        self.assertEqual(following["results"][0]["location"], "PDF 第 237 页")
        result = user["results"][0]
        self.assertEqual((result["location"], result["through_page"]), ("PDF 第 152 页", "153"))
        self.assertTrue((LIBRARY.parent / result["original_path"]).is_file())
        self.assertEqual(len(result["original_sha256"]), 64)

    def test_numbers_and_articles_stay_with_their_sources(self):
        self.assertFalse(lookup.lookup(LIBRARY, None, ["741号"], sources=["handbook"])["results"])
        self.assertTrue(lookup.lookup(LIBRARY, None, ["1741号"], sources=["handbook"])["results"])
        for full_text in (False, True):
            queries = [["19号"], ["741号第32条"], ["741号附件2第7条"], ["217号第92条"], ["1490号附件6第7条"],
                       ["发改能源规〔2024〕1656号"], ["津工信电力〔2026〕19号附件五第7条怎么规定？"]]
            multi, *missing, last = lookup.lookup_many(LIBRARY, None, queries, sources=["official"], full_text=full_text)
            self.assertTrue(multi["results"])
            self.assertTrue(all(r["number"].endswith("〕19号") for r in multi["results"]))
            self.assertTrue(any("多个版本或附件" in s for s in multi["issues"]))
            for response in missing:
                self.assertFalse(response["results"])
            self.assertEqual(last["results"][0]["attachment_no"], 5)
            self.assertIn("0.8分", last["results"][0]["excerpt"])

    def test_shandong_dotted_articles_include_cap_boundary_and_preserve_pdf_folio(self):
        cap, cooling, fee, absent = lookup.lookup_many(LIBRARY, None, [
            ["鲁监能市场规〔2026〕27号第12.2.13条"], ["山东电力市场规则第12.2.14条 冷静期"],
            ["27号 12.2.31"], ["山东27号第12.2.130条"]], limit=1)
        item = cap["results"][0]
        self.assertTrue(item["attachment_url"].endswith("#page=224"))
        self.assertIn("不含绿电环境价值", item["excerpt"])
        self.assertTrue(cooling["results"][0]["attachment_url"].endswith("#page=225"))
        self.assertIn("M_已执行", fee["results"][0]["excerpt"])
        self.assertFalse(absent["results"])

    def test_section_references_skip_contents_and_stop_at_the_next_heading(self):
        queries = [["275号第４．３．１节的原文"], ["275号4.3.1 price_coe"], ["省间电力现货交易规则 第5.3.1节"],
                   ["275号4.3.1 集中竞价出清按照"], ["275号 4.3.10"], ["275号4.2.3.1节 分段曲线"]]
        spot, formula, intraday, outside, missing, steps = lookup.lookup_many(LIBRARY, None, queries)
        first = spot["results"][0]
        self.assertTrue(first["attachment_url"].endswith(".pdf#page=23"))
        self.assertTrue(first["excerpt"].startswith("4.3.1 电力和价格折算方法 "))
        self.assertNotIn("..", first["excerpt"])
        self.assertIn("price_coe", formula["results"][0]["excerpt"])
        self.assertIn("按 4.3.1 节", intraday["results"][0]["excerpt"])
        self.assertFalse(outside["results"])
        self.assertFalse(missing["results"])
        self.assertEqual(steps["results"][0]["article"], "4.2.3.1")
        quoted = lookup.lookup(LIBRARY, None, ["805号附件1第4.4.3.2节"], limit=1)
        self.assertTrue(quoted["results"][0]["excerpt"].startswith("4.4.3.2 “自调度”方式"))

    def test_bound_rules_preserve_two_printed_sections_with_the_same_number(self):
        requests = [["山西电力市场规则体系V16.0现货第5.4.3.2节"],
                    ["《电力市场规则体系（V16.0）》第4部分第5.4.3节"],
                    ["山西计量结算细则第15.3节"], ["山西计量结算细则第15.3节 市场运营费用"]]
        spot, part, repeated, filtered = lookup.lookup_many(LIBRARY, None, requests, limit=2)
        self.assertEqual(spot["results"][0]["location"], "PDF 第 320 页")
        self.assertEqual(part["results"][0]["location"], "PDF 第 305 页")
        self.assertEqual([r["location"] for r in repeated["results"]], ["PDF 第 526 页", "PDF 第 528 页"])
        self.assertIn("526、528", repeated["issues"][0])
        self.assertEqual(filtered["results"][0]["location"], "PDF 第 528 页")

    def test_rule_title_and_wrapped_cross_reference_do_not_point_to_another_text(self):
        terms = [["陕西电力现货市场实施细则（V1.0）"], ["陕西电力现货市场实施细则 V1.0"],
                 ["805号附件1第5.5.2节"], ["陕西现货细则第4.7.2节"], ["805号附件3第10.3节"],
                 ["陕西现货细则第7.1.3节"]]
        results = [r["results"][0] for r in lookup.lookup_many(LIBRARY, None, terms, sources=["official"], limit=1)]
        self.assertEqual([r["registry_id"] for r in results[:4]], ["sn-805-spot"] * 4)
        self.assertIn("第 4.7.2 节一致", results[2]["excerpt"])
        self.assertEqual((results[2]["location"], results[3]["location"]), ("PDF 第 65 页", "PDF 第 52 页"))
        self.assertIn("并网调试需求", results[3]["excerpt"])
        self.assertIn("新表所计电量", results[4]["excerpt"])
        self.assertEqual(results[4]["through_page"], "18")
        self.assertIn("同质性报价监测", results[5]["excerpt"])  # The vector contains an ellipsis.

    def test_numbered_items_keep_their_own_text_and_original_pdf_page(self):
        queries = [[f"814号第{i}项"] for i in range(1, 18)]
        rows = lookup.lookup_many(LIBRARY, None, queries + [["814号第（十二）项 基线"], ["814号第12项的原文"]], limit=1)
        for query, answer in zip(queries, rows):
            with self.subTest(query=query):
                self.assertEqual(answer["results"][0]["registry_id"], "national-vpp-2026-814")
                self.assertTrue(answer["results"][0]["excerpt"].startswith("（"))
        self.assertFalse(rows[-2]["results"])
        self.assertEqual(rows[-1]["results"][0]["location"], "PDF 第 4 页")
        self.assertIn("不可互抵", rows[-1]["results"][0]["excerpt"])

    def test_article_qualifiers_must_occur_inside_the_named_article(self):
        queries = [["1217号 第92条 发电侧"], ["1656号第98条 实施细则"], ["1217号第92条方式二"],
                   ["871号 第八条 外送电量"], ["1217号第92条"], ["1656号第97条 实施细则"]]
        for sources in ([], ["official"]):
            first, second, late, solar, main, matched = lookup.lookup_many(LIBRARY, None, queries, sources=sources)
            self.assertFalse(first["results"])
            self.assertFalse(second["results"])
            row = late["results"][0]
            self.assertIn("方式二", row["excerpt"])
            self.assertEqual(row["location"], "PDF 第 36 页")
            self.assertEqual(row["article"], "第九十二条")
            self.assertIn("外送电量", solar["results"][0]["excerpt"])
            self.assertIn("方式一", main["results"][0]["excerpt"])
            self.assertIn("实施细则", matched["results"][0]["excerpt"])

    def test_compact_output_keeps_the_clause_and_version_without_changing_json(self):
        result = lookup.lookup(LIBRARY, None, ["1656号第98条"], day="2026-03-01")
        original = json.dumps(result)
        buf = StringIO()
        with redirect_stdout(buf):
            lookup.render(result)
        text = buf.getvalue()
        self.assertEqual(json.dumps(result), original)
        self.assertEqual(text.count("knowledge/documents/"), 1)
        self.assertEqual(text.count("iteminfo.jsp?id=20581"), 1)
        self.assertIn("核验 ", text)
        self.assertIn("第九十八条 本规则", text)
        self.assertIn("施行 2026-03-01", text)
        self.assertIn("889号", text)

    def test_archive_batch_reuses_verified_text_and_respects_known_ids(self):
        name = "CN-CNPX-RULE-2025-002"
        read_text = Path.read_text
        reads = []
        def read(p, *args, **kwargs):
            reads.append(p.name)
            return read_text(p, *args, **kwargs)
        with unittest.mock.patch.object(Path, "read_text", read):
            results = lookup.lookup_many(LIBRARY, None, [["1656号"], [name], ["1656号第98条"]], sources=["ecnote"])
        self.assertEqual([hit["id"] for hit in results[0]["results"]], [name])
        self.assertEqual(reads.count("evidence.json"), 1)
        self.assertEqual(reads.count(name + ".md"), 1)
        self.assertIsNot(results[0]["results"][0], results[1]["results"][0])

    def test_concurrent_policy_editions_are_resolved_by_date_and_attachment(self):
        before = lookup.lookup(LIBRARY, None, ["售电公司管理办法第32条"], day="2000-01-01")
        self.assertEqual(before["results"], [])
        self.assertIn("没有可确认适用", before["issues"][0])
        for day, expected in [("2025-06-01", "1595号"), ("2027-01-01", "1741号")]:
            hit = lookup.lookup(LIBRARY, None, ["售电公司管理办法第32条"], day=day, limit=1)["results"][0]
            self.assertTrue(hit["number"].endswith(expected))
            self.assertIn("第三十二条", hit["excerpt"])
        transition = lookup.lookup(LIBRARY, None, ["1741号第32条"], day="2026-12-12", limit=1)["results"][0]
        self.assertEqual(transition["version_status"], "尚未施行")
        self.assertEqual(transition["location"], "PDF 第 8 页")
        old = lookup.lookup(LIBRARY, None, ["1595号第24条"], day="2026-12-12", limit=1)["results"][0]
        self.assertIn("过渡", old["version_status"])
        multi = lookup.lookup(LIBRARY, None, ["1490号第18条"], sources=["official"])
        self.assertTrue(any("多个版本或附件" in note for note in multi["issues"]))
        self.assertGreater(len(multi["results"]), 1)

    def test_version_questions_keep_region_year_attachment_and_each_business_day(self):
        questions = ["冀北独立储能1039号到期了还能用吗？", "1490号附件二截至2025年12月15日是否生效？",
                     "《售电公司管理办法》在2025年3月1日还有效吗", "到2027-01-01售电公司管理办法是否施行",
                     "1741号何时施行", "冀发改运行〔2025〕1039号是否生效", "山东1039号还有效吗",
                     "未知政策第999条在2025年1月1日还有效吗", "1490号附件6是否有效"]
        replies = lookup.lookup_many(LIBRARY, None, [[q] for q in questions], limit=1)
        first, annex, before, after, transition = [r["results"][0] for r in replies[:5]]
        self.assertIn("准入条件", first["status"])
        self.assertEqual((annex["attachment_no"], annex["status"]), (2, "尚未施行"))
        self.assertEqual(before["as_of"], "2025-03-01")
        self.assertTrue(before["number"].endswith("1595号"))
        self.assertTrue(after["number"].endswith("1741号"))
        self.assertEqual(transition["effective_on"], "2027-01-01")
        self.assertTrue(all(not r["scanned_bodies"] for r in replies[:5]))
        self.assertFalse(any(r["results"] for r in replies[5:]))
        self.assertFalse(lookup.lookup(LIBRARY, None, [questions[0]], region="河北")["results"])
        self.assertFalse(lookup.lookup(LIBRARY, None, [questions[0]], literal=True)["results"])

    def test_missing_article_never_borrows_the_number_from_another_edition(self):
        for title, day, n, count, other in [
            ("跨省跨区专项工程输电价格定价办法", "2026-01-01", 26, 24, "1455号"),
            ("售电公司管理办法", "2025-01-01", 50, 46, "1741号"),
        ]:
            with self.subTest(title=title):
                by_day, explicit = lookup.lookup_many(LIBRARY, None, [
                    [f"{title}第{n}条"], [f"{other}第{n}条"]
                ], day=day, limit=1)
                self.assertFalse(by_day["results"])
                self.assertTrue(any(f"共 {count} 条" in issue for issue in by_day["issues"]))
                self.assertTrue(explicit["results"][0]["number"].endswith(other))

    def test_official_article_from_a_cited_rule_outranks_local_cross_references(self):
        data = lookup.lookup(LIBRARY, None, ["《电力中长期市场基本规则》第98条"])
        self.assertEqual(data["results"][0]["id"], "cn-medium-2025-1656")
        evidence = next(r for r in data["results"] if r["source"] == "official")
        self.assertIn("1123", evidence["excerpt"])
        self.assertFalse(any(r.get("region") not in ("国家", None) for r in data["results"]))
        for ordinal in (92, 101):
            rule = lookup.lookup(LIBRARY, None, [f"1217号第{ordinal}条"], day="2026-11-01", limit=1)
            item = rule["results"][0]
            self.assertIn("原定届满", item["version_status"])
            self.assertIn("PDF 第", item["location"])
            source = (LIBRARY.parent / item["path"]).read_text(encoding="utf-8").splitlines()[item["line"] - 1]
            self.assertTrue(lookup.fold(source).startswith(lookup.fold(f"第{ordinal}条")))

    def test_attachment_numbers_do_not_mix_independent_sets_of_clauses(self):
        queries = [["津工信电力〔2026〕19号附件五第六条"], ["19号", "附件 4", "第19条"],
                   ["华北监能市场[2026]306号附件４第11条"], ["1490号附件二第18条"]]
        items = [r["results"][0] for r in lookup.lookup_many(LIBRARY, None, queries, sources=["official"])]
        self.assertEqual([r["attachment_no"] for r in items], [5, 4, 4, 2])
        self.assertIn("另行确定", items[0]["excerpt"])
        self.assertTrue(items[0]["attachment_url"].endswith(".docx"))
        self.assertIn("独立储能", items[1]["title"])
        self.assertIn("风电场", items[2]["title"])
        self.assertIn("省级电网", items[3]["title"])
        self.assertTrue(all("多个版本" not in i for i in lookup.lookup(LIBRARY, None, queries[0])["issues"]))
        old = lookup.lookup(LIBRARY, None, ["889号"], sources=["registry"], limit=1)
        self.assertEqual(old["results"][0]["status"], "已到登记废止日")
        last = lookup.lookup(LIBRARY, None, ["1217号"], day="2026-10-15", sources=["registry"])
        self.assertEqual(last["results"][0]["status"], "原定有效期最后一日")
        self.assertIn("已过原定届满日", lookup.lookup(
            LIBRARY, None, ["1217号"], sources=["registry"])["results"][0]["status"])
        draft = lookup.lookup(LIBRARY, None, ["电力零售市场基本规则"], sources=["registry"], limit=1)
        self.assertIn("征求意见稿", draft["results"][0]["status"])

    def test_page_and_clause_follow_the_matching_text(self):
        item = {"url": "https://ecnote.alioc17.cn/doc/TEST"}
        text = "## [第 2 页](url)\n### [#U0022] 第十六条\n\n其他\n### [#U0023] 第十七条\n\n主条款中的 889 号文"
        hit = lookup.excerpt(text, ["第十七条", "889号"], item=item)
        self.assertIn("主条款", hit)
        self.assertEqual(item["location"], "第 2 页 · U0023")
        self.assertTrue(item["url"].endswith("?page=2#U0023"))
        url = "https://ecnote.alioc17.cn/doc/TEST"
        item = {"url": url}
        text += f"\n## [第 3 页]({url}?page=3&size=50)\n### [#U0101] 第八十条\n\n结算电量"
        lookup.excerpt(text, ["第八十条", "结算电量"], item=item)
        self.assertEqual(item["url"], f"{url}?page=3&size=50#U0101")

    def test_pdf_line_wrap_retains_page_context_and_clause_boundary(self):
        replies = lookup.lookup_many(LIBRARY, None, [["1741号", "往复交易量"], ["1741号第32条"]],
                                     sources=["official"], limit=1)
        for reply in replies:
            item = reply["results"][0]
            self.assertEqual(item["location"], "PDF 第 8 页")
            self.assertIn("往复交易量", item["excerpt"])
            self.assertNotIn("第三十三条", item["excerpt"])
            self.assertTrue(item["attachment_url"].endswith("#page=8"))
            line = (LIBRARY.parent / item["path"]).read_text(encoding="utf-8").splitlines()[item["line"] - 1]
            self.assertIn(line.strip(), item["excerpt"])
        spanning, second = lookup.lookup_many(LIBRARY, None, [["1741号", "售电公司下一交易日限额"],
                                                               ["1741号", "足额缴纳后"]],
                                              sources=["official"], limit=1)
        first = spanning["results"][0]
        self.assertEqual((first["location"], first["through_page"]), ("PDF 第 8 页", "9"))
        self.assertIn("售电公司下一交易日限额", first["excerpt"])
        self.assertEqual(second["results"][0]["location"], "PDF 第 9 页")

    def test_version_dates_and_snapshot_disagreement(self):
        query = ["发改能源规[2020]889号"]
        response = lookup.lookup(LIBRARY, None, query, day="2026-03-01", limit=1)
        old = response["results"][0]
        self.assertEqual((old["source"], old["status"]), ("registry", "已到登记废止日"))
        self.assertIn("发改能源规〔2025〕1656号", old["related"])
        self.assertFalse(response["scanned_bodies"])
        new = lookup.lookup(LIBRARY, None, ["1656号"], day="2026-02-28")
        self.assertEqual(new["results"][0]["status"], "尚未施行")
        archive = lookup.lookup(LIBRARY, None, ["CN-CNPX-NOTI-2020-108"], sources=["ecnote"])
        self.assertEqual(archive["results"][0]["registry_id"], old["id"])
        snapshot = (LIBRARY / archive["results"][0]["path"].removeprefix("knowledge/")).read_text(encoding="utf-8")
        if "status: 现行有效" in snapshot.partition("\n---\n")[0]:
            self.assertIn("快照状态与官方废止记录冲突", archive["results"][0]["warnings"])
        # A document number in its own field outranks later provincial reposts.
        direct = lookup.lookup(LIBRARY, None, query, sources=["ecnote"], limit=1)
        self.assertEqual(direct["results"][0]["registry_id"], old["id"])

    def test_definition_and_regional_full_text_evidence(self):
        general = lookup.lookup(LIBRARY, None, ["节点电价"], sources=["handbook"])["results"][0]
        self.assertTrue(general["path"].endswith("/glossary.md"))
        self.assertIn("节点边际电价", general["excerpt"])
        conflict = lookup.lookup(LIBRARY, None, ["山东", "2027年", "补缴时限"], sources=["handbook"])["results"][0]
        self.assertIn("art_59960_10315175.html", conflict["basis"])
        self.assertIn("iteminfo.jsp?id=20683", conflict["basis"])
        line = (LIBRARY.parent / general["path"]).read_text(encoding="utf-8").splitlines()[general["line"] - 1]
        self.assertEqual(line, "## " + general["title"])
        local = lookup.lookup(LIBRARY, None, ["中长期", "交易周期"], region="山东省", full_text=True)
        self.assertTrue(local["scanned_bodies"])
        self.assertTrue(any(hit["source"] == "official" and "山东" in hit["region"] for hit in local["results"]))

    def test_digit_by_digit_articles_keep_the_printed_heading(self):
        text = "## PDF 第 3 页\n第一○二条 前文。\n第一○三条 限值。\n第一〇四条 下条。"
        blocks = lookup.article_blocks(lookup.passages(text))
        self.assertEqual(list(blocks), [lookup.fold(f"第{i}条") for i in range(102, 105)])
        self.assertEqual(blocks["第一百零三条"][0].text, "第一○三条 限值。")
        self.assertEqual(lookup.fold("第一四三条"), lookup.fold("第143条"))

    def test_project_policies_accept_the_same_region_and_ordinal_forms(self):
        import project_knowledge as project_index

        with tempfile.TemporaryDirectory() as td:
            project = Path(td).resolve()
            args = SimpleNamespace(kind="policy", title="示例〔2026〕42号", region="广西", effective_date="")
            source = {"type": "local", "original": "案卷.txt"}
            body = "日前合约\n" + "前文" * 140 + "\n第 九 十 八 条　资料测试"
            save_source(project / ".bailu-knowledge", "案卷.txt", body.encode(), source, args)
            data = lookup.lookup(LIBRARY, project, ["示例[2026]42号第 ９８ 条"],
                                 sources=["project"], region="广西壮族自治区")
            self.assertIn("资料测试", data["results"][0]["excerpt"])
            groups = [["示例[2026]42号第 ９８ 条"], ["日前合约"], ["案卷"], ["未命中"]]
            source_only = {"sources": ["project"], "region": "广西"}
            expected = [lookup.lookup(LIBRARY, project, words, **source_only) for words in groups]
            with unittest.mock.patch.object(project_index, "read_index", wraps=project_index.read_index) as read:
                actual = lookup.lookup_many(LIBRARY, project, groups, **source_only)
            self.assertEqual(expected, actual)
            read.assert_called_once()

    def test_project_rule_date_filters_future_editions_before_ranking(self):
        with tempfile.TemporaryDirectory() as td:
            project = Path(td).resolve()
            for start in ("2026-12-01", "2026-01-01", "", "2027-01-01"):
                args = SimpleNamespace(kind="policy", title="结算方案", region="江西", effective_date=start)
                save_source(project / ".bailu-knowledge", "项目规则.txt", ("口径 " + start).encode(),
                            {"type": "local", "original": "项目规则.txt"}, args)
            hits = lookup.lookup(LIBRARY, project, ["口径"], sources=["project"], day="2026-12-01")["results"]
            self.assertEqual([item.get("effective_date") for item in hits], ["2026-12-01", "2026-01-01", None])
            self.assertIn("待核", hits[-1]["status"])

    def test_public_index_refresh_and_truncated_project_snapshot(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            path = root / "ecnote"
            path.mkdir()
            row = dict(id="A1", title="测试文件", province="山东", date="", doc_no="", category="", publisher="")
            index = path / "index.json"
            index.write_text(json.dumps([row]), encoding="utf-8")
            def title():
                return next(lookup.catalogues(root, path, {"ecnote"}, []))[0].title
            self.assertEqual(title(), row["title"])
            index.write_text(json.dumps([{**row, "title": "测试修订文件"}]), encoding="utf-8")
            self.assertEqual(title(), "测试修订文件")
            project = root / "project"
            local = project / ".bailu/ecnote"
            (local / "docs").mkdir(parents=True)
            (local / "index.json").write_text(json.dumps([{**row, "chars": 999}]), encoding="utf-8")
            (local / "docs/A1.md").write_text("---\nid: A1\nstatus: 现行有效\n---\n\n测试残文", encoding="utf-8")
            hit = lookup.lookup(LIBRARY, project, ["测试残文"], sources=["ecnote"], region="山东")["results"][0]
            self.assertIn(lookup.coverage.WARNING_LABELS["ecnote_incomplete"], hit["warnings"])
            self.assertNotIn("excerpt", hit)

    def test_user_material_and_incomplete_project_snapshot_do_not_hide_bundle(self):
        with tempfile.TemporaryDirectory() as td:
            project = Path(td).resolve()
            args = SimpleNamespace(kind="policy", title="本项目偏差口径", region="天津", effective_date="")
            store = project / ".bailu-knowledge"
            record = save_source(store, "test.txt", "合成检索词".encode(), {"type": "local", "original": "test.txt"}, args)
            item = lookup.lookup(LIBRARY, project, ["合成检索词"], region="天津市")["results"][0]
            self.assertEqual(item["path"], record["path"])
            path = project / ".bailu/ecnote"
            path.mkdir(parents=True)
            key = "CN-CNPX-RULE-2025-002"
            (path / "index.json").write_text(json.dumps([{"id": key}]), encoding="utf-8")
            response = lookup.lookup(LIBRARY, project, [key], sources=["ecnote"])
            self.assertTrue(any("缺少" in issue for issue in response["issues"]))
            self.assertEqual(response["results"][0]["id"], key)
            (path / "docs").mkdir()
            (path / "docs" / f"{key}.md").write_text("旧副本", encoding="utf-8")
            damaged = [None, {"id": key, "pages": 1, "title": None}]
            (path / "index.json").write_text(json.dumps(damaged), encoding="utf-8")
            response = lookup.lookup(LIBRARY, project, [key], sources=["ecnote"])
            self.assertTrue(any("2 条记录" in issue for issue in response["issues"]))
            self.assertEqual(response["results"][0]["id"], key)
            (path / "index.json").write_text("[", encoding="utf-8")
            response = lookup.lookup(LIBRARY, project, [key], sources=["ecnote"])
            self.assertTrue(any("无法读取" in issue for issue in response["issues"]))
            self.assertEqual(response["results"][0]["id"], key)

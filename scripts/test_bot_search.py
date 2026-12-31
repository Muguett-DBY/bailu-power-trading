"""The public bot boundary must preserve evidence without ever inheriting a user's files or chat."""
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import bot_search as bot


class ChatSearch(unittest.TestCase):
    def test_group_follow_up_uses_only_explicit_context_and_repeats_links(self):
        q = '@_user_1 北京企业买了24870MWh绿电能抵多少碳排？'
        green = bot.search(q, limit=1)
        self.assertEqual(green["status"], "related")
        self.assertIn("不等于可用于履约的抵销量", green["answer"])
        self.assertIn("439205726335.docx", green["answer"])
        self.assertIn("https://www.beijing.gov.cn/", green["answer"])
        quota = bot.search("那配额呢？", previous=q)
        self.assertIn("439206073730.docx", quota["answer"])
        self.assertNotIn("439205726335.docx", quota["answer"])
        self.assertEqual(bot.search("那配额呢？")["status"], "clarify")
        for follow in ("给个链接", "请给个官方链接", "那改成 450 MWh 呢？"):
            self.assertEqual(bot.search(follow, previous=q, limit=1)["answer"], green["answer"])
        self.assertEqual(bot.search("换成 450 MWh 呢？")["status"], "clarify")
        self.assertNotIn("_user_1", json.dumps(green))

    def test_identifiers_and_declared_day_are_respected(self):
        reply = bot.search("那附件 3 呢？", previous="京环发〔2026〕7号附件1")
        self.assertIn("439206073730.docx", reply["answer"])
        self.assertEqual(bot.search("附件3")["status"], "clarify")
        self.assertEqual(bot.search("《售电公司管理办法》第32条", limit=1)["status"], "clarify")
        answer = bot.search("1741号第32条", day="2026-12-12")["answer"]
        self.assertIn("#page=8", answer)
        self.assertIn("尚未施行", answer)
        self.assertIn("14.3", bot.search("湖南省电力中长期市场实施细则第14.3节", day="2026-12-14")["answer"])
        self.assertEqual(bot.search("1741号附件99")["status"], "not_found")

    def test_clause_follow_up_preserves_date_and_edition(self):
        first = "2027-01-05 《售电公司管理办法》第32条"
        reply = bot.search("那第 33 条呢？", previous=first)
        self.assertIn("2027-01-05", reply["answer"])
        self.assertIn("1741号", reply["answer"])
        self.assertIn("至第 9 页", reply["answer"])
        self.assertNotIn("尚未施行", reply["answer"])
        self.assertEqual(bot.search("第33条", previous="1741号第32条和1595号第32条")["status"], "clarify")
        self.assertEqual(bot.search("第33条", previous="京环发〔2026〕7号附件1和附件3")["status"], "clarify")
        self.assertEqual(bot.search(first, day="2026-12-12")["status"], "clarify")
        before = bot.search("第33条", previous="2027-01-05 1741号第32条", day="2026-12-12")
        self.assertIn("尚未施行", before["answer"])
        self.assertEqual(bot.search("2026-12-12 第33条", previous="2027-01-05 1741号第32条"), before)

    def test_official_links_survive_handbook_and_archive_conversion(self):
        reply = bot.search("浙江煤电、气电的最大可调出力什么时候报")
        self.assertIn("浙监能市场〔2026〕2号", reply["answer"])
        self.assertIn("P020260331629394906705.pdf#page=2", reply["answer"])
        archive = bot.evidence({"source": "ecnote", "title": "规则", "url": "https://ecnote.alioc17.cn/doc/BJ-1",
                                "official_references": ["https://www.ndrc.gov.cn/a.pdf", "http://localhost/bill"]}, 0)
        self.assertIn("https://www.ndrc.gov.cn/a.pdf", archive["content"])
        self.assertNotIn("localhost", str(archive))
        self.assertEqual(archive["status"], "related")

    def test_places_and_conversational_wording(self):
        self.assertIn("冀北", bot.search("河北售电偏差怎么算？")["answer"])
        self.assertEqual(bot.search("北京电价", region="上海")["status"], "clarify")
        self.assertEqual(bot.search("绿电抵多少碳排？")["status"], "clarify")
        self.assertIn("江苏", bot.search("那江苏呢？", previous="山东绿电怎么结算？")["results"][0]["title"])
        self.assertIn("江苏", bot.search("江苏 绿电 怎么结算？")["results"][0]["title"])
        self.assertIn("75%", bot.search('<at user_id="ou_id">白露</at> 广西2027年签约量最低多少？')["answer"])

    def test_unrelated_message_never_full_scans_or_reads_project(self):
        with (patch.object(bot.lookup, "project_documents") as private,
              patch.object(bot.lookup, "body_text") as text,
              patch.object(bot.lookup, "user_store") as overlay):
            answer = bot.search("明天吃什么？")
        self.assertEqual(answer["status"], "not_found")
        self.assertEqual(answer["results"], [])
        for f in (private, text, overlay):
            f.assert_not_called()
        row = bot.evidence({"source": "official", "title": "示例", "path": "X:/private",
                            "excerpt": "file:///tmp/secret", "citations": ["[附件](http://localhost/bill)"]}, 0)
        rendered = json.dumps(row, ensure_ascii=False)
        for secret in ("private", "secret", "localhost"):
            self.assertNotIn(secret, rendered)
        self.assertIn("待核", rendered)

    def test_archive_and_inputs(self):
        index = json.loads((bot.KNOWLEDGE / "ecnote/index.json").read_text(encoding="utf-8"))
        registry = json.loads((bot.KNOWLEDGE / "policy_registry.json").read_text(encoding="utf-8"))
        mapped = {id_ for row in registry["documents"] for id_ in row.get("archive_ids", ())}
        reply = bot.search(next(row["id"] for row in index if row["id"] not in mapped))
        self.assertEqual(reply["status"], "related")
        self.assertIn("仅供定位", reply["answer"])
        self.assertNotIn("knowledge/", str(reply))
        for args in ({"day": "2026-02-29"}, {"limit": 0}, {"limit": 6}, {"previous": "a" * 513}):
            with self.assertRaises(ValueError):
                bot.search("北京绿电", **args)

    def test_extra_public_files_block_serving(self):
        with patch.object(Path, "exists", return_value=True), patch.object(bot.subprocess, "check_output",
                                                                         return_value=b"?? private.md"):
            with self.assertRaisesRegex(ValueError, "公共库"):
                bot.check_public_checkout()

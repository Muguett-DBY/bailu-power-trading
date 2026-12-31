import secrets
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx2
from fastapi.testclient import TestClient
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from mcp.client.streamable_http import streamable_http_client

import server


URL = "http://127.0.0.1:8765"
TOKEN = secrets.token_urlsafe()
AUTH = {"Authorization": f"Bearer {TOKEN}"}
QUESTION = {"question": "北京绿电抵碳", "region": "北京"}


class BotApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = cls.enterClassContext(TestClient(server.http_app(TOKEN, URL), base_url=URL))

    def test_auth_and_schema(self):
        with self.assertRaises(ValueError):
            server.http_app("", URL)
        for path in ("/search", "/retrieval", "/mcp", "/openapi.json"):
            self.assertEqual(self.client.post(path).status_code, 401)
            response = self.client.post(path, headers={"Authorization": "Bearer wrong"})
            self.assertEqual(response.status_code, 401)
            self.assertEqual(response.json()["error_code"], 1002)
        schema = self.client.get("/openapi.json", headers=AUTH).json()
        self.assertEqual(list(schema["paths"]), ["/search"])
        operation = schema["paths"]["/search"]["post"]
        self.assertEqual(operation["operationId"], "bailu_search")
        self.assertEqual(operation["security"], [{"BearerAuth": []}])
        self.assertNotIn(TOKEN, str(schema))

    def test_search_and_validation(self):
        resp = self.client.post("/search", headers=AUTH, json=QUESTION)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["results"])
        self.assertIn("https://", resp.json()["answer"])
        for fields in ({"project": "."}, {"limit": 6}, {"day": "2026-02-31"}, {"previous": "x" * 513},
                       {QUESTION["question"]: "private"}):
            response = self.client.post("/search", headers=AUTH, json=QUESTION | fields)
            self.assertEqual(response.status_code, 422)
            self.assertNotIn(QUESTION["question"], response.text)

    @patch.object(server, "search", side_effect=ValueError("private"))
    def test_internal_error_is_not_echoed(self, search):
        dify = {"knowledge_id": "bailu", "query": "规则", "retrieval_setting": {"top_k": 3, "score_threshold": 0}}
        for path, body in (("/search", QUESTION), ("/retrieval", dify)):
            response = self.client.post(path, json=body, headers=AUTH)
            self.assertEqual(response.status_code, 422)
            self.assertNotIn("private", response.text)

    @patch.object(server, "search")
    def test_external_knowledge(self, search):
        body = {"knowledge_id": "bailu", "query": "规则", "retrieval_setting": {"top_k": 20, "score_threshold": 0.6}}
        hit = {"title": "国家规则", "content": "原文与出处", "source": "official", "score": 0.9,
               "status": "matched", "citations": ["官方发布页 https://www.ndrc.gov.cn/notice"]}
        candidate = hit | {"score": 0.6, "status": "related", "source": "handbook"}
        search.return_value = {"status": "matched", "results": [hit, candidate, hit | {"score": 0.5}]}

        def post(**overrides):
            return self.client.post("/retrieval", headers=AUTH, json=body | overrides)
        self.assertEqual(post(knowledge_id="custom").json()["error_code"], 2001)
        self.assertEqual(post(metadata_condition={"conditions": [{"name": "地区"}]}).status_code, 422)
        search.assert_not_called()
        records = post(metadata_condition={"logical_operator": "and", "conditions": []}).json()["records"]
        search.assert_called_once_with("规则", limit=5)
        self.assertEqual(len(records), 2)
        self.assertEqual(records[0]["content"], hit["content"])
        self.assertEqual(records[0]["metadata"]["source"], "official")
        self.assertEqual(records[0]["metadata"]["citations"], hit["citations"])
        self.assertEqual(records[1]["metadata"]["status"], "related")
        for status in ("not_found", "clarify"):
            search.return_value = {"status": status, "results": [hit]}
            self.assertEqual(post().json(), {"records": []})


class McpTransports(unittest.IsolatedAsyncioTestCase):
    async def check_tool(self, transport):
        async with Client(transport, read_timeout_seconds=30) as client:
            tools = (await client.list_tools()).tools
            self.assertEqual([t.name for t in tools], ["bailu_search"])
            self.assertTrue(tools[0].annotations.read_only_hint)
            response = await client.call_tool("bailu_search", QUESTION)
            self.assertFalse(response.is_error, response.content)
            self.assertEqual(response.content[0].text, response.structured_content["answer"])
            self.assertIn("https://", response.content[0].text)
            invalid = await client.call_tool("bailu_search", {"question": "private" * 80})
            self.assertTrue(invalid.is_error)
            self.assertNotIn("private", str(invalid.content))

    async def test_stdio(self):
        await self.check_tool(StdioServerParameters(command=sys.executable, args=[str(Path(server.__file__)), "stdio"]))

    async def test_streamable_http(self):
        app = server.http_app(TOKEN, URL)
        async with app.router.lifespan_context(app):
            async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app), headers=AUTH) as http:
                await self.check_tool(streamable_http_client(URL + "/mcp", http_client=http))
                with patch.object(server, "search", side_effect=ValueError("private")):
                    async with Client(streamable_http_client(URL + "/mcp", http_client=http)) as client:
                        result = await client.call_tool("bailu_search", QUESTION)
                        self.assertTrue(result.is_error)
                        self.assertNotIn("private", str(result.content))

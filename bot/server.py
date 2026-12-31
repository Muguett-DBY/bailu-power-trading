"""Optional read-only chat interfaces. All channels use the same public search."""

import argparse
import hmac
import json
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

from mcp.server import MCPServer
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from pydantic import BaseModel, ConfigDict, Field

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.bot_search import search  # noqa: E402

NAME = "bailu_search"
DESCRIPTION = "查电力交易与碳市场的公开资料。逐次传入问题，保留本轮的来源链接、适用日期和待核说明。"
INVALID = "请提供具体问题，核对地区和交易日（YYYY-MM-DD）。"
Question = Annotated[str, Field(min_length=1, max_length=512, description="当前问题，不要传凭据或客户资料")]
Region = Annotated[str, Field(max_length=24, description="省级地区，例如北京")]
Day = Annotated[str, Field(pattern=r"^(?:[0-9]{4}-[0-9]{2}-[0-9]{2})?$", description="交易日 YYYY-MM-DD")]
Previous = Annotated[str, Field(max_length=512, description="追问时可传同一会话的上一问，不能跨用户或跨群")]
Limit = Annotated[int, Field(ge=1, le=5, description="最多返回几条依据")]


class Query(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: Question
    region: Region = ""
    day: Day = ""
    previous: Previous = ""
    limit: Limit = 3


class Evidence(BaseModel):
    model_config = ConfigDict(extra="allow")
    title: str
    content: str
    source: str
    status: Literal["matched", "related"] = Field(description="本条命中类型。ECNote 和相近主题仅作候选")
    related: bool
    score: float = Field(description="检索排序分数，不代表可信概率")
    citations: list[str]


class Answer(BaseModel):
    model_config = ConfigDict(extra="allow")
    answer: str = Field(description="适合直接回复的文本，含必要的出处和待核提示")
    status: str = Field(description="matched 命中，related 候选，clarify 需追问，not_found 未找到")
    results: list[Evidence]
    issues: list[str]


def make_mcp():
    mcp = MCPServer("bailu_mcp", log_level="WARNING")

    @mcp.tool(
        name=NAME,
        description=DESCRIPTION,
        annotations=ToolAnnotations(read_only_hint=True, destructive_hint=False,
                                    idempotent_hint=True, open_world_hint=False),
    )
    def bailu_search(question: Question, region: Region = "", day: Day = "",
                     previous: Previous = "", limit: Limit = 3) -> CallToolResult:
        try:
            data = search(question, region=region, day=day, previous=previous, limit=limit)
        except ValueError:
            return CallToolResult(content=[TextContent(text=INVALID)], is_error=True)
        return CallToolResult(content=[TextContent(text=data["answer"])], structured_content=data)

    return mcp


class RetrievalSetting(BaseModel):
    model_config = ConfigDict(extra="forbid")
    top_k: int = Field(ge=1)
    score_threshold: float = Field(ge=0, le=1)


class MetadataFilter(BaseModel):
    model_config = ConfigDict(extra="forbid")
    logical_operator: Literal["and", "or"] = "and"
    conditions: list[dict] = Field(default_factory=list)


class Retrieval(BaseModel):
    model_config = ConfigDict(extra="forbid")
    knowledge_id: str
    query: Question
    retrieval_setting: RetrievalSetting
    metadata_condition: MetadataFilter | None = None


def api_routes():
    from fastapi import APIRouter, HTTPException

    router = APIRouter()

    @router.post("/search", operation_id=NAME, description=DESCRIPTION, response_model=Answer)
    def lookup(params: Query):
        try:
            return search(**params.model_dump())
        except ValueError:
            raise HTTPException(status_code=422, detail=INVALID) from None

    return router


def schema(base_url: str, router):
    from fastapi.openapi.utils import get_openapi

    spec = get_openapi(title="Bailu public knowledge", version="1.0", servers=[{"url": base_url}],
                       routes=router.routes)
    spec["components"]["securitySchemes"] = {"BearerAuth": {"type": "http", "scheme": "bearer"}}
    spec["paths"]["/search"]["post"]["security"] = [{"BearerAuth": []}]
    return spec


def http_app(token: str, base_url: str):
    from fastapi import FastAPI
    from fastapi.exceptions import RequestValidationError
    from fastapi.responses import JSONResponse
    from starlette.middleware.trustedhost import TrustedHostMiddleware

    if not token or not token.isascii() or any(c.isspace() for c in token):
        raise ValueError("请设置 BAILU_BOT_TOKEN（不含空白的随机 ASCII 字符串）。")
    mcp = make_mcp()

    @asynccontextmanager
    async def lifespan(app):
        async with mcp.session_manager.run():
            yield

    app = FastAPI(lifespan=lifespan, openapi_url=None)
    router = api_routes()
    app.include_router(router)
    spec = schema(base_url, router)

    @app.get("/openapi.json")
    async def openapi():
        return spec

    def error(status, code, message):
        return JSONResponse({"error_code": code, "error_msg": message}, status_code=status,
                            headers={"WWW-Authenticate": "Bearer"} if status == 401 else None)

    @app.middleware("http")
    async def authenticate(request, call_next):
        auth = request.headers.getlist("authorization")
        if len(auth) != 1 or auth[0][:7].lower() != "bearer ":
            return error(401, 1001, "需要 Bearer 令牌。")
        if not hmac.compare_digest(auth[0][7:].encode(), token.encode()):
            return error(401, 1002, "令牌错误。")
        return await call_next(request)

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, exc):
        # Validation error objects can contain private values and caller-supplied keys.
        allowed = Query.model_fields.keys() | Retrieval.model_fields.keys() | RetrievalSetting.model_fields.keys()
        fields = sorted({name for e in exc.errors() for name in e["loc"] if name in allowed})
        return error(422, 2002, "请按接口说明检查参数 " + ", ".join(fields))

    @app.post("/retrieval", include_in_schema=False)
    def retrieval(params: Retrieval):
        if params.knowledge_id != "bailu":
            return error(404, 2001, "知识库 ID 应为 bailu。")
        if params.metadata_condition and params.metadata_condition.conditions:
            return error(422, 2003, "请关闭元数据筛选。")
        settings = params.retrieval_setting
        try:
            data = search(params.query, limit=min(settings.top_k, 5))
        except ValueError:
            return error(422, 2002, INVALID)
        if data["status"] not in ("matched", "related"):
            return {"records": []}
        return {"records": [
            {"title": item["title"], "content": item["content"], "score": item["score"],
             "metadata": {"source": item["source"], "status": item["status"], "citations": item["citations"]}}
            for item in data["results"] if item["score"] >= settings.score_threshold
        ]}

    app.mount("/", mcp.streamable_http_app(stateless_http=True, json_response=True))
    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("transport", choices=("stdio", "http", "schema"), nargs="?", default="stdio")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--base-url", help="OpenAPI 里发布的服务地址，不改变本机监听地址")
    args = parser.parse_args()
    base_url = args.base_url or f"http://127.0.0.1:{args.port}"
    if args.transport == "schema":
        print(json.dumps(schema(base_url, api_routes()), indent=2))
        return

    from scripts.bot_search import check_public_checkout
    try:
        check_public_checkout()
    except ValueError as err:
        parser.error(str(err))

    if args.transport == "stdio":
        make_mcp().run()
    else:
        import uvicorn

        try:
            app = http_app(os.environ.get("BAILU_BOT_TOKEN", ""), base_url)
        except ValueError as err:
            parser.error(str(err))
        uvicorn.run(app, host="127.0.0.1", port=args.port, access_log=False, proxy_headers=False)


if __name__ == "__main__":
    main()

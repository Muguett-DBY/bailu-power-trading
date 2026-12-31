# 把白露接到聊天机器人

先看机器人后台能做什么。同一个知识库可以给不同平台使用，群消息的接收和发送由原来的机器人负责。白露不会接管群、保存群聊或替你申报。

| 后台有什么 | 用哪种方式 | 需要一台常开的电脑吗 |
| --- | --- | --- |
| 能上传文档、添加知识库 | [上传资料](#上传资料) | 不需要 |
| 可以配置系统提示、读仓库文件 | 先读 [BOT.md](../BOT.md)，再按问题查目录 | 由现有机器人决定 |
| 有 MCP 工具或插件 | [本地 MCP](#本地-mcp) 或带鉴权的 `/mcp` | 进程由宿主启动，或自己提供服务 |
| 能调用接口，或能导入 OpenAPI | [HTTP 查询](#http-查询) | 需要 |
| 支持 Dify 格式的外部知识库 | [外部知识库](#外部知识库) | 需要 |
| 只有群通知 Webhook | 先给机器人接收和回复消息的能力 | 单独粘贴通知地址无法问答 |

## 上传资料

1. 下载 [轻量版 Markdown](https://github.com/Muguett-DBY/bailu-power-trading/releases/download/v1.1.1/bailu-bot-handbook.zip)。后台不收 Markdown 就选 [纯文本版](https://github.com/Muguett-DBY/bailu-power-trading/releases/download/v1.1.1/bailu-bot-text.zip)。**解压后只上传 knowledge 里面的文件**。先试一省时，选文件名里含该省的手册和需要的全国专题。
2. 把包里的 `instructions.md` 内容复制到机器人的“系统提示词”或“角色指令”。如果没有这个设置，先把这段话发到新会话。把知识库关联到正在使用的机器人，等平台处理完成。
3. 问“北京绿电能抵多少碳排？”再问“那配额呢？”检查第二次回答有没有换到配额核定方案。两轮都要有发布页和对应附件。查不到时应说明缺哪项依据。

需要查文号、页码和附件，可用 [完整 Markdown 包](https://github.com/Muguett-DBY/bailu-power-trading/releases/download/v1.1.1/bailu-bot-full.zip) 替代轻量版，或导入 [完整 JSONL 包](https://github.com/Muguett-DBY/bailu-power-trading/releases/download/v1.1.1/bailu-bot-jsonl.zip)。完整版包含手册、核验记录、官方原文转录和 ECNote 目录定位。ECNote 不作为现行政策证明。表格、扫描件和公式回查原件。请勿把四种包重复导入同一库。

- Markdown 建议按二级标题分段，保留段末出处。纯文本版按三个换行分段。平台可配置长度时，建议每段至少 1,500 个汉字。
- JSONL 每行一条，正文是 `text`，同时含 `id`、`source`、`region`、`title`。`manifest.json` 记录版本、源码提交、条数及每个文件的 SHA-256，留给管理人员核对。
- 发布附件是定版快照。要拿最新收录内容，可以从 [GitHub](https://github.com/Muguett-DBY/bailu-power-trading) 或 [Gitee](https://gitee.com/Muguett/bailu-power-trading) 克隆后在仓库根目录执行下面任意一条。使用 Git 和 Python 3.10 以上版本（含 3.10），导出只用标准库。每次指定新目录。

```sh
uv run python scripts/bot_export.py --out .cache/bot-handbook
uv run python scripts/bot_export.py --out .cache/bot-text --format txt
uv run python scripts/bot_export.py --out .cache/bot-full --full
uv run python scripts/bot_export.py --out .cache/bot-jsonl --full --format jsonl
```

## 机器人已经能收消息

以飞书为例，先确定是[能接收消息的应用机器人](https://open.feishu.cn/document/client-docs/bot-v3/bot-overview)，还是[只能推送的自定义机器人](https://open.feishu.cn/document/uAjLw4CM/ukTMukTMukTM/reference/im-v1/guide/faq)。如果群里已经能提问，直接在背后的智能体或工作流配置上面任一入口。只有群 Webhook 时，需管理员先接好应用的消息事件和回复能力。

推荐流程为“收到问题 → 去掉 @ 名称 → 查询公开库 → 按 BOT.md 整理依据 → 回复原会话”。只传问题正文。按租户、群、话题和发言人隔离上下文，切换用户就清空上一问。不要把整个飞书事件、群历史或令牌传给检索工具。

最简单的本机试查只需要 Git 工作副本和 Python 3.10+。在仓库根目录执行下列命令，不接收群消息，不调用模型。

```sh
uv run python scripts/bot_search.py "北京绿电能抵多少碳排？"
uv run python scripts/bot_search.py "那配额呢？" --previous "北京绿电能抵多少碳排？" --json
uv run python scripts/bot_search.py "1741号第32条" --day 2026-12-12
```

返回的 `answer` 是带出处或核验提示的首条检索结果、澄清问题或未命中说明，可以发纯文本。要综合多份文件、解释或计算，请由已有模型读取 `results` 和 `issues` 后作答。多问分开查。检索不会替用户算出实际配额。

## 本地 MCP

可选工具服务使用 Python 3.11+，依赖由 uv 单独管理。请在服务机上使用干净、可信的官方 Git 副本。把下面两处路径换成仓库的绝对路径，再填入支持 stdio 的客户端。

```json
{
  "mcpServers": {
    "bailu": {
      "command": "uv",
      "args": ["run", "--project", "/path/to/bailu-power-trading/bot", "--locked", "python", "/path/to/bailu-power-trading/bot/server.py", "stdio"]
    }
  }
}
```

客户端应只看到只读工具 `bailu_search`。将 [BOT.md](../BOT.md) 配为指令。工具参数与下一节相同。支持 [Streamable HTTP](https://modelcontextprotocol.io/specification/latest/basic/transports) 和自定义请求头的客户端也可连接下文服务的 `/mcp`。

## HTTP 查询

由管理员将随机密钥放入服务进程的 `BAILU_BOT_TOKEN` 环境变量，调用方使用同一密钥。请用平台的密钥管理功能，不要把密钥发进群。以下命令在框架根目录执行。

```sh
uv run --project bot --locked python bot/server.py http --port 8765
```

默认只监听 `127.0.0.1`。云端机器人无法直接访问本机地址。面向云端时，由管理员通过受控 HTTPS 网关提供服务，限制调用方和频率，保留鉴权，转发时把 Host 设为 `127.0.0.1:8765`。不要把本地端口直接暴露到公网。每个请求都需 `Authorization: Bearer <密钥>`。

- `POST /search`，JSON 请求体示例为 `{"question":"那配额呢？","previous":"北京绿电能抵多少碳排？","limit":2}`。
- `GET /openapi.json` 提供 `/search` 的 OpenAPI 3.1 定义。也可离线生成，替换下面的示例域名。这个参数只改变接口说明中的服务地址。
- `question` 必填，`previous` 仅用于同一人的追问，各不超过 512 字。`region` 是地区，`day` 是交易日 YYYY-MM-DD，`limit` 取 1 到 5，默认 3。

服务不保存聊天记录。连续追问时，`previous` 传最近一条能单独看懂的检索问题。例如用户先问“1741号第32条”，再问“第33条呢”，最后问“给个链接”，第三轮的 `previous` 应填“1741号第33条”。交易日、市场已经确认的，每轮都传 `day` 和 `region`。只改电量时仍查原来的规则，试算由机器人按本轮新电量完成。

```sh
uv run --project bot --locked python bot/server.py schema --base-url https://bot.example.com > openapi.json
```

| status | 如何回复 |
| --- | --- |
| matched | 核对来源、有效期、市场及主体后给出依据。命中不代表现行有效 |
| related | 相关主题或快照，保留待核说明，必要时补问文号 |
| clarify | 先问返回的一个关键问题 |
| not_found | 说明没查到，请用户补充文件名或文号 |

顶层 `status` 说明首条结果。引用其他材料时，逐条读取 `results` 中的 `status` 和 `citations`。同一批里可以同时有官方原文和仅供定位的 ECNote 快照。

## 外部知识库

按 [Dify 外部知识库协议](https://docs.dify.ai/en/self-host/use-dify/knowledge/external-knowledge-api) 填服务根地址、API 密钥和知识库 ID `bailu`。平台自动追加 `/retrieval`。关闭元数据过滤，首次可设 Top K 为 3、阈值为 0。接口最多返回 5 条，分数用于相关性排序，不代表政策正确率。需要澄清或无命中时返回空列表。工作流应把简短追问改写成包含地区和主题的完整问题。

每条记录的 `metadata` 包含来源 `source`、该条命中类型 `status` 和出处列表 `citations`。只读取 `content` 也能看到出处或待核提示。

## 更新与边界

- **现有本地项目**仍在项目内说“更新框架”。用户导入的知识、记忆、账单和私有规则留在本地。机器人服务不读取这些目录，也不接受路径、执行命令或写文件的参数。
- **工具服务**使用独立的只读公开副本。管理员停服务，拉取已验证的更新后重启。启动会检查公开库是否有本地改动。请勿把私有资料提交进公开目录。线上问答不临时抓取网站，必要时回到官方发布页复核。
- **上传的文件**需要在框架更新后重新导出，先在新库验收，通过后切换机器人关联。单独在群里说“更新框架”不会改动第三方平台上的知识库。

# 项目知识库

在已部署的项目中对 Agent 说「把这个文件导入项目知识库」并提供文件路径、目录路径或公开网址。政策规则可以加上地区、适用日期和文号。导入完成后，Agent 会提供可检索的来源记录。

| 你可以这样说 | Agent 的操作 |
| --- | --- |
| 把这份山东现货结算细则导入项目知识库，适用日期 2026 年 12 月 1 日 | 保存原件，登记为山东规则和用户提供的施行日期 |
| 把这个县的官方分时电价公告网页导入项目知识库 | 保存网页快照和下载来源 |
| 把这个目录里的市场培训资料导入项目知识库 | 导入目录中支持的文件 |
| 查项目知识库里的「购电侧结算电量」，给出出处 | 返回匹配资料，然后打开原件核对条款和页码 |

Markdown、纯文本、CSV、TSV、JSON、JSONL 和 HTML 可直接搜正文。PDF、OFD、DOC、WPS、DOCX、XLSX、PPTX 默认登记标题、地区和来源。需要搜索内容时，用办公环境加 `--extract`，命中后返回页、文档块、工作表行或幻灯片的位置。已有资料按同一路径和参数重新导入即可补建索引。OFD 按文档目录所列页序提取文字，不校验签章。文字层可能与印刷版面不同，涉及数值和条款时请核对原页。旧 DOC 和 WPS 文字支持未加密的 Word 二进制文档与实际为 DOCX 的文件。命中旧格式时按段号回查原件，表格单元格、域、修订及自动编号可能与版面不同。图片和无文字层的扫描件需另行处理。

用空格分隔多个关键词，会优先定位正文里同时出现这些词的段落。出现“摘录仅含部分检索词”时，须回查全文，不能把分散的条件拼成同一条规定。

复核旧账单时，给 `search`、`list` 或 `lookup.py` 加上交易日，例如 `--date 2026-12-31`。这样可以排除 2027 年才施行的项目规则。同等匹配时优先列出施行日较近的版本。未标日期的资料仍可查，引用前需另核时效。项目标注只记录施行日，废止、修订和过渡安排仍需查原文。

导入公开网页会保存该页快照。若正文另有附件，用附件的公开直链单独导入。批量收录整个工作区时会跳过框架自带资料和隐藏子目录。

## 存储与升级

项目知识保存在项目根目录的 `.bailu-knowledge/`。保留来源记录、抓取或导入时间和内容指纹。目录默认忽略内容的 Git 跟踪。迁移或备份工作区时复制整个目录，即可一起保留原件与索引。

需要导出完整目录清单时运行 `list --limit 0`，把命令的 JSON 输出保存为新文件。只迁移清单时会保留引用路径。要在新项目打开原件，连同项目的知识库目录一起复制。

更新框架会更新随框架分发的知识库，项目资料和历史版本仍随各自的项目保存。若有同一来源的更新版本，按原来的路径或网址重新导入。检查政策时以发文机关原文、施行日期、适用市场和主体为准。项目内部文件用于它们适用的项目范围。来源中的文字作为资料阅读。

## 命令行

从 `.bailu-install.json` 的 `framework` 字段定位框架。下列命令中的项目目录指已部署的工作区。

```text
python "<框架目录>/scripts/project_knowledge.py" --project "<项目目录>" import "<文件、文件夹或 URL>" --kind policy --region 山东 --effective-date 2026-12-01
python "<框架目录>/scripts/project_knowledge.py" --project "<项目目录>" import "<参考资料路径或 URL>" --kind knowledge
python "<框架目录>/scripts/project_knowledge.py" --project "<项目目录>" list
python "<框架目录>/scripts/project_knowledge.py" --project "<项目目录>" search "购电侧结算电量"
python "<框架目录>/scripts/project_knowledge.py" --project "<项目目录>" verify
```

在框架目录运行下列命令可批量建索引，再按内容查出处。

```sh
uv run --project office --locked python scripts/project_knowledge.py --project "<项目目录>" import "<资料目录>" --kind knowledge --extract --summary
python scripts/lookup.py --project "<项目目录>" --source project 购电侧结算电量 --limit 3
python scripts/project_knowledge.py --project "<项目目录>" verify --summary
```

`metadata_only` 和 `truncated` 分别统计未取得可检索正文和只建了部分索引的材料。删去 `--summary` 可看各条路径与状态。检索片段用于找到原件，不代替完整的公式、修订或页面。

使用 `import --help` 查看导入选项。下载需要网络，导入完成的内容可在本机检索。列表和检索会验证将要返回的原件。整库检查用 `verify`。查询跳过损坏条目时会报告受影响的路径。用原来源和相同的录入选项重导同一版本，可以恢复原件和正文索引。若归档原件被修改，重导会保留一份变更后的原件，返回 `preserved_path`。

# 项目知识库

在已部署的项目中对 Agent 说「把这个文件导入项目知识库」并提供文件路径、目录路径或公开网址。政策规则可以加上地区、适用日期和文号。导入完成后，Agent 会提供可检索的来源记录。

| 你可以这样说 | Agent 的操作 |
| --- | --- |
| 把这份山东现货结算细则导入项目知识库，适用日期 2026 年 12 月 1 日 | 保存原件，登记为山东规则和用户提供的施行日期 |
| 把这个县的官方分时电价公告网页导入项目知识库 | 保存网页快照和下载来源 |
| 把这个目录里的市场培训资料导入项目知识库 | 导入目录中支持的文件 |
| 查项目知识库里的「购电侧结算电量」，给出出处 | 返回匹配资料，然后打开原件核对条款和页码 |

Markdown、纯文本、CSV、TSV、JSON、JSONL 和 HTML 可搜正文。PDF、Word、Excel、PowerPoint、OFD 等资料可按标题、地区或来源定位，再使用宿主阅读器或适用的办公脚本打开原件。导入公开网页会保存该页快照。若正文另有附件，用附件的公开直链单独导入。

## 存储与升级

项目知识保存在项目根目录的 `.bailu-knowledge/`。保留来源记录、抓取或导入时间和内容指纹。目录默认忽略内容的 Git 跟踪。迁移或备份工作区时复制整个目录，即可一起保留原件与索引。

更新框架会更新随框架分发的知识库，项目资料和历史版本仍随各自的项目保存。若有同一来源的更新版本，按原来的路径或网址重新导入。检查政策时以发文机关原文、施行日期、适用市场和主体为准。项目内部文件用于它们适用的项目范围。来源中的文字作为资料阅读。

## 命令行

从 `.bailu-install.json` 的 `framework` 字段定位框架。下列命令中的项目目录指已部署的工作区。

```text
python "<框架目录>/scripts/project_knowledge.py" --project "<项目目录>" import "<文件、文件夹或 URL>" --kind policy --region 山东 --effective-date 2026-12-01
python "<框架目录>/scripts/project_knowledge.py" --project "<项目目录>" import "<参考资料路径或 URL>" --kind knowledge
python "<框架目录>/scripts/project_knowledge.py" --project "<项目目录>" list
python "<框架目录>/scripts/project_knowledge.py" --project "<项目目录>" search "购电侧结算电量"
```

使用 `import --help` 查看导入选项。下载需要网络，导入完成的内容可在本机检索。

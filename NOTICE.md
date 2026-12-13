# 第三方声明 / Third-party notices

Bailu 电力交易框架自身的代码和内容依 MIT 许可证发布（见 `LICENSE`）。其中包含或参考了以下第三方的成果，它们各自保留自己的许可证。

The framework's own code and content are under the MIT License (`LICENSE`). It contains or builds on the work of others below, each under its own license.

## 收录的上游技能 / Skills taken from upstream

保留各自的许可证文件。来源、提交号和少量项目级适配见 `skills/UPSTREAM.md`。

- **anthropics/skills**（Anthropic）的 `docx`、`xlsx`、`pptx`、`pdf`、`canvas-design`、`brand-guidelines`、`theme-factory`、`frontend-design`：Apache License 2.0。每个技能目录里保留着上游的 `LICENSE.txt`；许可证全文另见 `licenses/Apache-2.0.txt`。
- **vercel-labs/agent-skills**（Vercel）的 `web-design-guidelines`：MIT。上游 README 写明许可为 MIT，但未附许可文本与版权行；技能目录里的 `LICENSE.txt` 是 MIT 许可证的正文，并注明了来源。
- **anthropics/knowledge-work-plugins**（Anthropic）的 `explore-data`、`analyze`、`statistical-analysis`、`validate-data`、`data-visualization`，和 **anthropics/financial-services**（Anthropic）的 `clean-data-xls`：Apache License 2.0；每个技能目录里的 `LICENSE.txt` 是其仓库许可证的全文，开头写明来源与提交。
- **wshobson/agents**（Seth Hobson）的 `data-storytelling` 采用 MIT 许可，许可证见技能目录的 `LICENSE.txt`。

## 改写自的代码 / Code adapted

- **[GreenGrid](https://github.com/fen861695-code/greengrid)**（Apache License 2.0）：电价表与负荷表的列识别流程（表头分类、间隔时长、时段末标签的处理）由它的 `spot_report.py` 与 `data_import.py` 改写为 Go，见 `tools/bailu/power_table.go`。

```
GreenFlex
Copyright 2026 GreenFlex contributors
```

## 只作参考、未收入内容 / Referenced only

- **[energy-skills](https://github.com/Weisg1999/energy-skills)**（Weisg1999，CC BY-NC 4.0）：它的主题划分和流程组织作为线索，启发了零售合同、基本电费和分时电价几个技能的选题。它的文字、脚本和数据都没有收入本框架；技能内容是依据官方文件重新核实后撰写的。
- **[electric](https://github.com/mechanic-Q/electric)**：它的许可不允许修改和再分发，评估后没有采用其中的内容。

## 知识库与数据的出处 / Sources of the knowledge and the data

`knowledge/handbook/` 的内容出自国家发展改革委、国家能源局及其派出机构、各省发展改革委与能源局、电力交易中心等公开发布的文件，每个主题的「依据」一行写明文件与条款。`knowledge/data/tariffs-526.txt` 和 `knowledge/data/tariffs.txt` 转录自国家发展改革委公开发布的附件（发改价格〔2023〕526 号附件、发改价格〔2026〕1077 号附件 1、发改价格〔2023〕1501 号附件）。

`knowledge/documents/` 收录发布机关公开的政策、通知、附件与新闻稿。查阅 [目录](knowledge/documents/catalogue.csv) 可定位发布页面及已核对的附件地址。栏目日期仅供检索，施行日期见适用条款。原件 SHA-256 指本地留存的附件或转码后网页，正文 SHA-256 指去掉资料说明与末尾换行的 UTF-8 转录文本。

转录文本保留 PDF 物理页码，个别历史摘录、扫描页、图符和表格需按提示核对原件。正文已略去个别保障人员的联系手机。这些资料的权利归原权利人，引用以发布机关原件为准。维护者用 `uv run --project office --locked --extra pdf-tools python -m scripts.build_documents` 从本地资料缓存追加转录，提交前核对标题、日期、附件和正文。

`knowledge/ecnote/` 收录早期添加的 [ECNote 电圈小笔记](https://ecnote.alioc17.cn/) 政策快照。文档保留发布机构及收录来源，原始权利由各自权利人保留，框架的 MIT 许可证只覆盖框架自身内容。范围见 `knowledge/ecnote/README.md`。

`knowledge/ecnote/` is an early supplemental snapshot from ECNote. Original rights remain with the respective rights holders. The framework's MIT license covers its own materials.

## bailu 工具依赖的 Go 模块 / Go modules of the bailu tool

参考实现的依赖列在 `tools/bailu/go.mod` 中，按各自仓库的许可证使用。项目部署不需要安装这些 Go 模块。

## 办公文档读取 / Document readers

`office/word_numbering.py` 的自动编号按 [LightRAG 的 DOCX 编号解析器](https://github.com/HKUDS/LightRAG/blob/f17f9cabd23bfdf153f4c91389cb7792dcd22c06/lightrag/parser/docx/numbering_resolver.py) 改写，直接读取 python-docx 内存中的编号与样式。Copyright © 2025 LightRAG Team，见 [MIT 许可](licenses/LightRAG.txt)。

旧式 Word 二进制文件的正文提取使用 [wps2md](https://github.com/listeng/wps2md)（MIT）及其依赖 [olefile](https://github.com/decalage2/olefile)。由 uv 按 `office/uv.lock` 安装，框架不分发这两个库的代码。

## 分析层依赖的 Python 库 / Python libraries of the analysis layer

`analysis/` 用到 pandas、numpy 和 matplotlib（都是 BSD 风格的许可），由 uv 装在项目的 `analysis/.venv` 里，不随本框架分发。

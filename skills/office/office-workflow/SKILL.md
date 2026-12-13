---
name: office-workflow
description: 核对多份 Excel、PDF、Word 和 PowerPoint 的数据、页码与原文，或用同一份结果生成 Excel 明细、Word 报告和 PowerPoint 简报。适用于跨文件对账、报告生成、原文件留档和交付复核。
---

# 办公文件核对与交付

1. 框架目录见框架 `AGENTS.md` 的位置。单文件的创建、修改或渲染按 `xlsx`、`docx`、`pptx` 或 `pdf` 技能。原件保留，只在项目里写底稿和交付件。
2. 用宿主工具或 `office/read_file.py` 按需读取相关页、行或段落，把文件名和位置随原值记录。脚本用 `uv run --project "<框架>/office" --locked python "<框架>/office/read_file.py" "文件名" --limit 3`，Excel 加 `--formula-cache` 同看公式与已有缓存。缺缓存的格位标作待重算；扫描 PDF 用宿主 OCR 或请用户提供文字层。
3. 月度核对先参照 `office/examples/settlement-spec.json` 确认表名、列名、结算月标签、单位和容差。每份 PDF 对应一月且标签与单值同行时，在框架目录运行 `uv run --project office --locked python office/reconcile.py 总表.xlsx 账单目录 --spec 项目配置.json --output 新路径/核对 --formats xlsx docx pptx`。只选用户要的格式。已知连续账期时加 `--expect-months 2025-01 2025-12`（换成实际首尾月），防止两侧同时漏月。核对表头、标签、数字格式和数值旁的单位，按摘要查异常，交付前复读异常页和代表性格位。模拟案例见 `office/README.md`。
4. 统一到 `YYYY-MM` 和同类量纲，保留原单位。用 Python 标准库 `decimal.Decimal` 或工作表公式逐月逐字段算「账单 − 总表」，以绝对差是否超过同单位容差判定一致或超差。无法定位值的项目仍保留相应文件和位置，按待核或缺项输出。比较要覆盖双方月份的并集。
5. 其他版式按原件逐项提取，重复月份和多值字段先定位再确认。单独生成报告用 `office/report.py`。按 `office/examples/report.json` 填摘要、各表、复核事项和来源，用 `--formats` 选格式，复查交付件。

命令及依赖见 `office/README.md`。已有办公工具可以直接处理；需要仓库的 Python 脚本时用项目内的 uv 环境。

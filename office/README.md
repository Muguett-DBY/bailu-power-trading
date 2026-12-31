# 办公工作流

办公脚本读取带位置的证据，并将核对和交易分析结果变成工作底稿或汇报。用到办公脚本时再用 uv 同步依赖。以下命令在框架目录运行，输入和输出可使用项目内的绝对路径。

```sh
uv sync --project office --locked --cache-dir .cache/uv
uv run --project office --locked --cache-dir .cache/uv python office/read_file.py 总表.xlsx --sheet 月度汇总 --start 2 --limit 10
uv run --project office --locked --cache-dir .cache/uv python office/read_file.py 结算单.pdf --start 3 --limit 2
uv run --project office --locked --cache-dir .cache/uv python office/read_file.py 交易方案.wps --start 15 --limit 5
```

`read_file.py` 按行读 Excel，按页读 PDF 和 OFD，按文档块读 Word，按幻灯片读 PowerPoint。编号从 1 开始。Excel 输出原值、公式、非通用单元格的 `number_formats` 和数组、数据表公式属性。加 `--formula-cache` 可同时查看缓存值和状态。活动页为图表时默认读第一个数据工作表，也可以明确指定 `--sheet`。DOCX 输出保留正文中的插入文字和修订记录。常见的中文章条号、分级序号按原列表连续计算，从中途读取仍保留实际编号。看见“〔图或公式见原件〕”“〔公式见原件〕”或“〔编号见原件〕”时，请打开对应的文档块核对原件，尤其要确认公式里的系数、下标和正负号。未加密的旧 DOC、WPS 文字按段定位并标记表格段。DOCX 和部分 UTF-16 编码的 DOC、WPS 文档可保留显式数字上标，例如 Xi²。表格位置、公式对象、图片、自动编号、域和修订需回到原件核对。旧项目资料重新导入同一原件并加 `--extract` 即可刷新索引，资料编号不变。PowerPoint 输出同时保留演讲者备注。需要最新计算值时，请先重算并保存原工作簿的副本。页内没有文字时，先按物理页导出图片，再用宿主的看图能力或 OCR 核对原件。OFD 按页面清单读取正文，不校验签章。内嵌字体映射、扫描底图和分栏可能让文字层与版面不同，引用前按页对照。

## 技能辅助工具

默认环境包含主读取器和报告所需的依赖。使用技能目录里的辅助脚本时，按任务加入对应的可选组。例如：

```sh
uv run --project office --locked --extra documents python skills/office/pptx/scripts/thumbnail.py deck.pptx
uv run --project office --locked --extra pdf-tools python skills/office/pdf/scripts/convert_pdf_to_images.py input.pdf output --start 2 --limit 2 --max-dim 1800
uv run --project office --locked --extra spreadsheet-tools markitdown data.xlsx
```

`documents` 含 Office XML 检查和图像库，`pdf-tools` 含 PDF 转图、提取、填写及 OCR 库，`spreadsheet-tools` 含表格分析和格式转换库。缩略图、公式重算以及复杂 Word 结构修订需要本机可用的 LibreOffice。上例用 PDFium 逐页导出第 2、3 页，不需要单独安装 Poppler。生成的 PNG 沿用物理页码，输出目录内已有同名文件时会停止。仅在调用 pytesseract 时需要 Tesseract 和对应语言包。

## 核对结算总表

先在一个新目录生成 12 份模拟 PDF 和一张总表，再用一条命令核对全年。使用实际文件时跳过第一步。

```sh
uv run --project office --locked --extra pdf-tools python office/examples/monthly_case.py 模拟
uv run --project office --locked python office/reconcile.py 模拟/总表.xlsx 模拟/结算单 --expect-months 2025-01 2025-12 --output 模拟/交付/核对 --formats xlsx docx pptx
```

预期结果为 23 项相符、1 项超差、0 项缺失。9 月账单第 3 页比 `月度汇总!C10` 多 1,280 元。`核对.json` 记录全部 24 项证据，命令行只给出计数、前 5 个问题和输出路径。默认另写 Excel，末尾单独加 `--formats` 可只写 JSON。输出路径是文件前缀，已有文件保留。

从 [`examples/settlement-spec.json`](examples/settlement-spec.json) 复制一份配置，填实际工作表名、表头行、月份列与账单的结算月标签。对每个字段指定列名、PDF 标签、来源单位、目标单位和容差。单位支持 kWh、MWh、GWh、千瓦时、兆瓦时、元、万元等，PDF 打印的单位优先。容差缺省为零。会计格式 `（1,280.00）元` 按负数处理，底稿保留括号。

每个 PDF 对应一个月。标签与单一数值默认在同一行，同一行可以有多组标签和值，用空格、分号或竖线分开。确认版式为标签与数值分行时，在配置顶层加 `"pdf_next_line": true`。只读同页紧挨着的下一行，遇到另一个已配置标签时保留缺项。表头跨列或多值标签应先确认口径。

可把目录换成多份 PDF 的路径。默认取两边月份的并集。核对全年时加 `--expect-months 2025-01 2025-12`，总表和账单同时漏掉的月份也会列为缺项，范围外的记录保留。差额按账单减总表计算。保留公式与缓存，空缓存或错误缓存按格位报缺项，其余账期继续核对。账期本身取自公式且缺少结果时，单独列出未识别行和公式，不代猜月份。使用缓存前应确认工作簿已重算。Excel 日期型月份按工作簿日期基准读取，文本月份用 `YYYY-MM` 等年在前的格式。

```sh
uv run --project office --locked python office/reconcile.py 总表.xlsx 账单 --spec 本项目配置.json --expect-months 2025-01 2025-12 --output 交付/月度核对
```

脚本用 `Decimal` 换算单位。优先看数值旁的单位、Excel 表头或 PDF 标签（如 `购电量（万千瓦时）`、`结算电量（kW·h）`）。也可识别 Excel 数字格式中的单位，如 `#,##0.00" 万元"`、`0.00万元` 或 `0.00\万\元`，按存储的数字换算，不取显示舍入值。标注冲突、百分比或千倍缩放格式会提示具体位置。只有未识别到单位时才采用配置，复核前请对照原件确认。底稿保留数值来源、原始单位和换算结果。

遇到扫描件、重复月份、多值标签或单位维度不符，先看报错位置，用 `read_file.py` 核对原件，再处理版式或文字层。缺少数据的账期不能按零计。Excel 按一页宽打印并重复表头，普通精度的差额与容差为数值。Word 明细按来源编号追溯。PPT 先展示待复核项的两侧金额或电量，再列逐月差额，完整路径、原值和公式放在对应页备注中。对外分享前请检查备注和明细中的本地路径。

## 输出一般报告

从 [`examples/report.json`](examples/report.json) 填入实际内容。`title` 必填，`summary`、`notes`、`sources` 是文本数组。`tables` 包含 `title`、`columns` 与逐行的 `rows`。`--formats` 可指定一种或多种格式。输出文件需使用新名称。

```sh
uv run --project office --locked --cache-dir .cache/uv python office/report.py office/examples/report.json --output 交付/项目汇报 --formats docx pptx
uv run --project office --locked --cache-dir .cache/uv python -m unittest discover -s office
```

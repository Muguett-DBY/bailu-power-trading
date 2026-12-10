---
name: ecnote-sync
description: 检查并增量更新 ECNote 政策快照。用快照查规则、引用条文或判断某份省级文件是否已收录前，先确认快照是否为最新；需要抓取新增或变更的文档、补回缺失正文、核对站点篇数时使用。
---

# ECNote 快照同步

快照在 `knowledge/ecnote/`：`index.json`、`index.csv`、`docs/<id>.md`。站点会随时新增文件、修订状态，框架只在本地保存快照，因此**每次靠快照支撑结论前先核对一次新旧**。

## 1. 先检查

在框架目录运行：

    python scripts/ecnote_sync.py --check --format json

- `status` 为 `fresh`：快照可用，直接进入业务技能。
- `status` 为 `stale`：有新增或更改，按第 2 步更新后再引用。
- `status` 为 `partial`：上次只补齐了一部分，继续按第 2 步更新，直到报 `fresh`；期间可以正常使用已有条目。
- `status` 为 `local_extra`：本地多于站点，通常是被撤下的文件；照常使用，但在交付中注明快照日期。
- 命令报 `无法读取 ECNote`：网络不可用或被站点限流。不要因此改写结论，按第 4 步降级。

默认 24 小时内复用上次结论，不必每轮联网；用户明确要求「更新快照」「查最新」时加 `--force`。

## 2. 再更新

    python scripts/ecnote_sync.py --update --refresh-meta 20 --max-seconds 180 --format json

- 只追加和刷新，不删除任何本地文件；索引、CSV 与正文一起改写，中途失败不改动快照。
- `added` 是新增篇数，`updated` 是标题、日期或效力状态被改写的篇数，`skipped` 是读不到正文的条目。
- `--limit N` 只补 N 篇，适合先看效果；`--max-seconds N` 到点停下并报告剩余篇数，适合在对话里更新，剩下的下次继续；`--no-repair` 跳过按年度补齐缺失正文。
- 站点分页有偏移上限，缺篇时脚本按年度窗口补齐，并把待抓清单写进 `.sync-pending.json`；之后每次 `--update` 直接从清单续抓，不必再扫年度窗口。
- 同一时间只允许一个同步任务；出现「另一个 ECNote 同步正在进行」时等它结束，不要删锁文件。

## 3. 报告与引用

更新完成后报告：检查时间、站点篇数、本地篇数、新增与改写的篇数及代表性条目。引用新条目时按 `id` 打开 `docs/<id>.md`，说明收录日期，并提醒：快照只用于定位，适用版本、金额与公式以发布机关原文为准。

更新后如需确认整库一致，运行：

    python scripts/knowledge_coverage.py --check --format json

`errors` 非空说明索引、正文或电价表不一致，先修复再交付。

## 4. 读不到站点时

保留现有快照，明确说明「快照停在状态文件记录的检查时间，本次结论基于该版本」，并把需要最新版本的问题列为待核。不要用记忆或推测填补缺失文件，也不要把旧快照当成当日生效规则。

## 5. 批量核对

- 按地区看覆盖：`python scripts/knowledge_coverage.py --region 天津 --format json`
- 单篇质量与官方证据：`python scripts/knowledge_coverage.py --archive-id <ID> --format json`
- 索引与正文不一致时，先跑 `--update` 让脚本重写该篇，再查 `knowledge_coverage`。

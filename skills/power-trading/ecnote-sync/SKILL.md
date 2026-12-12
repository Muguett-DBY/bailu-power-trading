---
name: ecnote-sync
description: 检查并增量更新 ECNote 政策快照。用快照查规则、引用条文或判断某份省级文件是否已收录前，先确认快照是否为最新；需要抓取新增或变更的文档、补回缺失正文、核对站点篇数时使用。
---

# ECNote 快照同步

框架在 `knowledge/ecnote/` 提供内置快照。项目增量写入 `.bailu/ecnote/`。`scripts/lookup.py` 合并检索两处，旧副本缺页时优先选择已补齐的框架正文。引用前先核对一次新旧。

[仓库同步任务](https://github.com/Muguett-DBY/bailu-power-trading/actions/workflows/ecnote-freshness.yml)每天两次增量刷新内置快照。每轮最多抓取 35 篇正文，联网预算为 240 秒。站点篇数未增加时也会轮查最多 4 页历史目录，能发现补登的旧文件。超出本轮预算的条目和分页游标可随缓存续跑。任务仅提交通过完整性检查和专项回归的正文与索引。维护者可以手动运行任务，启用 `dry_run` 时只预览结果。

## 1. 先检查

在框架目录运行下列命令。自动识别不到已部署项目时，附上 `--project <项目根目录>`。

    python scripts/ecnote_sync.py --check --format json

- `status` 为 `fresh`：近期目录与篇数检查一致，可以进入业务技能。生效日期以发布机关的证据为准。
- `status` 为 `stale`：有新增或更改，按第 2 步更新后再引用。
- `status` 为 `partial`：还有待处理条目或上轮写入需要续接，按第 2 步继续更新。
- `status` 为 `local_extra`：本地多于站点，通常是被撤下的文件；照常使用，但在交付中注明快照日期。
- 命令报 `无法读取 ECNote`：网络不可用或被站点限流。不要因此改写结论，按第 4 步降级。

默认 24 小时内复用上次结论。联网检查默认预算 15 秒，可用 `--max-seconds` 调整。用户明确要求「更新快照」「查最新」时加 `--force`。

## 2. 再更新

    python scripts/ecnote_sync.py --update --max-seconds 180 --summary --format json

- 新内容写入项目缓存。单份正文和两份目录先备妥再发布，中途被打断时重复运行 `--update` 可完成上次写入。已撤下的站点条目保留备查。
- `added_count` 是新增或重新取得的正文数，`repaired_count` 是从框架补齐的旧记录数，`updated_count` 是正文或目录更新数，`skipped_count` 是读取失败数。需逐篇 ID 时去掉 `--summary`。默认核对最近 50 项，可用 `--refresh-meta` 调节。
- 站点分页单元号和法律条号按各自含义引用。中断时保留进度，整篇齐备才更新索引。收到限流或访问拒绝时本轮停止联网，明确剩余任务，之后再续取。
- `--limit N` 最多请求 N 份待抓正文。`--max-seconds N` 限制联网阶段，预算用完时留下待抓清单和分页游标，下次继续。`--history-pages N` 分批轮查历史目录，普通更新默认不轮查。`--no-repair` 跳过按年度窗口补查。
- 维护公开仓库的内置快照时，显式指定 `--archive knowledge/ecnote`，同步完成后再校验并提交。
- 同一时间只允许一个同步任务；出现「另一个 ECNote 同步正在进行」时等它结束，不要删锁文件。

## 3. 报告与引用

更新完成后报告：检查时间、站点篇数、本地篇数、新增与改写的篇数及代表性条目。引用新条目时按 `id` 打开 `docs/<id>.md`，说明收录日期，并提醒：快照只用于定位，适用版本、金额与公式以发布机关原文为准。

更新后如需确认整库一致，运行：

    python scripts/knowledge_coverage.py --project <项目根目录> --check --summary --format json

`errors` 非空说明索引、正文或电价表不一致，先修复再交付。

## 4. 读不到站点时

保留现有快照，明确说明「快照停在状态文件记录的检查时间，本次结论基于该版本」，并把需要最新版本的问题列为待核。不要用记忆或推测填补缺失文件，也不要把旧快照当成当日生效规则。

## 5. 批量核对

- 按地区看覆盖：`python scripts/knowledge_coverage.py --project <项目根目录> --region 天津 --format json`
- 单篇质量与官方证据：`python scripts/knowledge_coverage.py --project <项目根目录> --archive-id <ID> --format json`
- 同步中断或缺少正文时，先重新跑 `--update`，再查 `knowledge_coverage`。正文存在但校验仍有错时，按报错核对对应原件与索引。

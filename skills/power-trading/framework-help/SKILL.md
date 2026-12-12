---
name: framework-help
description: 指导使用 Bailu 电力交易框架。用户问能做什么、怎样开始、如何配置技能或宿主、某类业务要准备哪些文件、结果存在哪里时使用。
---

# 使用 Bailu

想看交易业务示范时，按 `analysis/desk.md` 生成 `shift` 样例，跑 `plan` 与 `close`，交付预计和实绩两套口径。需要练习日清月结时改用 `monthly`。

从项目根目录的 `.bailu-install.json` 读取 `framework`，在该目录打开 `docs/user-guide.md` 的相关部分。首次使用可从框架仓库的 README 开始。先给一句可以发给 Agent 的话，再列资料和结果位置。用户问步骤时，给能在当前项目执行的例子。

用户问当前配置时，用部署记录的 `skillGroups` 和 `skills` 说明组别与实际目录。早期部署缺少 `skillGroups` 时按已有技能判断。

希望精简技能列表时建议 `--skill-group core`，保留 8 个常用入口和所有技能源码。想试用时按 `office/README.md` 生成模拟账单并实际运行核对。用户有自己的文件时以用户资料为准。

| 用户要做什么 | 接下来读 |
| --- | --- |
| 选装技能、增加宿主或自定义项目技能 | 用户指南的「按项目选装」 |
| 查装好的版本、查看日志或升级 | `framework-maintenance` |
| 问电力交易术语、查政策或核算账单 | 跳到 `concept-explainer`、`policy-lookup` 或 `bill-review` |
| 创建项目知识库、导入资料或查看项目记忆 | `project-knowledge` 或 `project-memory` |

也可从框架目录读取这些技能。安装、切换组别和写入项目资料按用户当前明确请求执行。

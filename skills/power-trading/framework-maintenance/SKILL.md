---
name: framework-maintenance
description: 检查、升级或查看当前项目中 Bailu 框架的版本与更新记录。用户说更新框架、升级 Bailu、有没有框架新版、现在装的是哪版或上次升级改了什么时使用。
---

# 更新 Bailu 框架

从当前项目根目录的 `.bailu-install.json` 读取 `framework`，相对路径以项目根目录解析。按用户要的结果选择操作。

| 用户要的结果 | 操作 |
| --- | --- |
| 升级当前项目的 Bailu 框架 | 运行下列命令并完成核对。旧版兼容处理也在同一轮完成 |
| 查有没有可用的新版本，或预览新版本变更 | 把命令的 `--update` 换为 `--check-update` |
| 看本机当前版本 | 在框架目录运行 `git describe --tags --exact-match HEAD`。无标签时用 `git rev-parse --short HEAD` |
| 看上次升级改了什么 | 读项目的 `.bailu/update-last.md`。没有成功应用的记录时提供当前框架的 `CHANGELOG.md`，并说明记录范围 |
| 选择项目使用的技能组 | 读 `framework-help` 的配置说明，用当前框架内的 `scripts/deploy.py` 调整本地注册 |

```text
python "<框架目录>/scripts/bootstrap.py" --project "<项目根目录绝对路径>" --update
```

「更新框架」授权本轮升级。Agent 自己执行命令、处理旧版兼容并核对结果。用户只发这一句。

1. 由部署记录找到当前项目和框架。优先运行随项目安装的更新器。缺少入口、新版本要求更新器，或旧版在查找 Git、技能目录改名、临时目录清理时失败，继续下一步。工作树有改动或已分叉时保留现场并报告原因。
2. 从下列官方地址取当前 `bootstrap.py`，单次下载等 15 秒，失败或返回非 Python 内容时换另一个镜像。下载到项目内临时路径，由 Agent 自己用 Python 3.10+ 对原项目运行 `--update`，传入对应的 `--mirror`。已有 Git 路径可传入 `--git`。已知旧更新器不适用时，直接从本步开始。
   - GitHub: <https://raw.githubusercontent.com/Muguett-DBY/bailu-power-trading/main/scripts/bootstrap.py>
   - Gitee: <https://gitee.com/Muguett/bailu-power-trading/raw/main/scripts/bootstrap.py>
3. 对照本轮退出状态、新写入的 `.bailu/update-last.md` 和框架实际 Git 提交。升级到支持部署校验的版本后，确认 `.bailu-install.json` 的 `sourceCommit` 与实际提交一致。旧脚本提前退出、或已写入源码但未记录相同部署提交时，用新版更新器完成核对。按实际情况报告已升级、已是最新版、部署已修复或失败。有实际版本变化时先列「旧版本 → 新版本」，再列来源和主要变化。清理、回滚和备份信息按本轮结果转述。

保留项目规则、技能选择、资料、记忆和业务文件，沿用宿主的权限。官方镜像或宿主操作权限不可用时，报告具体阻塞和已有的恢复状态。

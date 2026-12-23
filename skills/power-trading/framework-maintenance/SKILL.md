---
name: framework-maintenance
description: 检查、升级或查看当前项目中 Bailu 框架的版本与更新记录。用户说更新框架、升级 Bailu、有没有框架新版、现在装的是哪版或上次升级改了什么时使用。
---

# 更新 Bailu 框架

从当前项目根目录的 `.bailu-install.json` 读取 `framework`，相对路径以项目根目录解析。按用户要的结果选择操作。

| 用户要的结果 | 操作 |
| --- | --- |
| 升级当前项目的 Bailu 框架 | 运行下列命令并完成核对。旧版兼容处理也在同一轮完成 |
| 查有没有可用的新版本，或预览新版本变更 | 用 `--check-update`。只核对版本和快进关系，必要时会下载 Git 对象 |
| 看本机当前版本 | 在框架目录运行 `git describe --tags --exact-match HEAD`。无标签时用 `git rev-parse --short HEAD` |
| 看上次升级改了什么 | 读项目的 `.bailu/update-last.md`。没有成功应用的记录时提供当前框架的 `CHANGELOG.md`，并说明记录范围 |
| 选择项目使用的技能组 | 读 `framework-help` 的配置说明，用当前框架内的 `scripts/deploy.py` 调整本地注册 |

```text
python "<框架目录>/scripts/bootstrap.py" --project "<项目根目录绝对路径>" --update
```

「更新框架」授权本轮升级。Agent 自己执行命令、处理旧版兼容并核对结果。用户只发这一句。

1. 由部署记录找到当前项目和框架，记录更新前的源码提交。本地更新器支持 `BAILU_APPLY_PROTOCOL = 1` 时，优先使用它。缺少更新脚本，或脚本缺少该协议（v0.8.2 以前）时，直接进入下一步。旧更新器遇到 Git 定位、技能目录改名或临时目录清理错误时，也进入下一步。框架工作树有改动或已分叉时保留现场并报告原因。
2. 从下列官方地址取当前 `bootstrap.py`，单次下载最多等 15 秒，失败或返回非 Python 内容时换另一个镜像。下载到项目内临时路径，用 Python 3.10+ 对原项目运行 `--update`，传入对应的 `--mirror`。已有 Git 路径可传入 `--git`。
   - GitHub: <https://raw.githubusercontent.com/Muguett-DBY/bailu-power-trading/main/scripts/bootstrap.py>
   - Gitee: <https://gitee.com/Muguett/bailu-power-trading/raw/main/scripts/bootstrap.py>
   - 两个文件入口均不可用时，在项目内的临时目录从官方 GitHub 或 Gitee 仓库执行 `git clone --depth 1 --branch main`，用其中的 `scripts/bootstrap.py` 对原工作区执行相同命令。官方仓库地址见[部署说明](../../../README.md#一句话部署)。
3. 对照本轮退出状态、刚写入的 `.bailu/update-last.md`、`.bailu-install.json` 的 `sourceCommit` 和框架实际 Git 提交。本地旧脚本退出后缺少本轮报告或部署提交与源码不一致时，即使退出码为 0，也回到第 2 步并在同一轮完成请求。按核对结果报告已升级、已是最新版、部署已修复或失败。比较这轮开始和结束时的源码，有版本变化就先列「旧版本 → 新版本」，再列来源和主要变化。清理、回滚和备份信息按本轮结果转述。

4. 升级后在本轮重读框架的 `AGENTS.md`。保留原项目的规则、技能选择、自有知识库、记忆和业务文件。旧版 WorkBuddy 正常启用技能时，核对新增的 `.workbuddy/skills/` 和原目录均在。若项目入口由用户维护，沿用用户配置并说明框架规则所在位置。宿主仍缓存旧技能时，提示重新加载项目。

官方镜像或宿主权限不可用时，报告具体阻塞和已有的恢复状态。

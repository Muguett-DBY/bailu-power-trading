---
name: framework-maintenance
description: 检查、升级或查看当前项目中 Bailu 框架的版本与更新记录。用户说更新框架、升级 Bailu、有没有框架新版、现在装的是哪版或上次升级改了什么时使用。
---

# 更新 Bailu 框架

从当前项目根目录的 `.bailu-install.json` 读取 `framework`，相对路径以项目根目录解析。按用户要的结果选择操作。

| 用户要的结果 | 操作 |
| --- | --- |
| 升级当前项目的 Bailu 框架 | 运行下列命令并等待实际结果 |
| 查有没有可用的新版本，或预览新版本变更 | 把命令的 `--update` 换为 `--check-update` |
| 看本机当前版本 | 在框架目录运行 `git describe --tags --exact-match HEAD`。无标签时用 `git rev-parse --short HEAD` |
| 看上次升级改了什么 | 读项目的 `.bailu/update-last.md`。没有成功应用的记录时提供当前框架的 `CHANGELOG.md`，并说明记录范围 |
| 选择项目使用的技能组 | 读 `framework-help` 的配置说明，用当前框架内的 `scripts/deploy.py` 调整本地注册 |

```text
python "<框架目录>/scripts/bootstrap.py" --project "<项目根目录绝对路径>" --update
```

升级须由用户当前指令授权。早期安装缺少入口，或旧版 WorkBuddy 遇到临时目录清理、技能目录改名错误时，按框架 README 从官方镜像下载最新版脚本，对原项目运行。已有 Git 但宿主找不到时，可传入 `--git` 及本机 Git 可执行文件的绝对路径。

按实际退出状态报告成功、已是最新版或失败。应用新版时先显示脚本给出的「旧版本 → 新版本」，再说明来源和主要变化。沿用脚本确认的版本或提交号。清理、回滚和备份信息按报告转述。

项目导入资料保存在项目根目录的 `.bailu-knowledge/`。保留项目规则、资料、记忆和业务文件，遇到工作树改动或分叉按更新器的实际提示处理。

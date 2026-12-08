---
name: framework-maintenance
description: 当用户说更新框架、升级 Bailu、update the framework、检查框架版本或查询框架更新日志时使用。操作当前电力交易项目中的 Bailu 开源框架。
---

# 更新 Bailu 框架

1. 从当前项目根目录的 `.bailu-install.json` 读取 `framework`。以项目根目录解析相对路径。用支持运行本地命令的宿主和 Python 3.10+。
2. 用户要求「更新框架」时，执行 `python "<框架目录>/scripts/bootstrap.py" --project "<项目根目录绝对路径>" --update` 并等进程结束。只问版本或更新内容时使用 `--check-update`。如果早期安装缺少该入口，按照框架 README 的镜像下载步骤获取最新版脚本，再对原项目执行。
3. 按实际退出状态和输出回复。成功时给出版本或提交、使用的镜像和版本更新日志。已是最新版时直接说明。失败时报告原因和脚本输出的处理结果。系统自带的回滚或备份信息一并转述。

项目导入资料保存在项目根目录的 `.bailu-knowledge/`。保留项目规则、资料、记忆和业务文件，遇到工作树改动或分叉按更新器的实际提示处理。

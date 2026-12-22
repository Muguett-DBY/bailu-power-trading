# 框架修复闭环

用户可以在宿主 Agent 中说「修复这个框架错误」，或「修复这个框架错误，通过测试后提交 GitHub 和 Gitee PR」。遇到工具失败时，Agent 先执行本地可完成的恢复，再判断是否需要改框架源码。

| 现场 | 处理方式 |
| --- | --- |
| 安装缺项、依赖缺失或暂时连不上 | 用部署校验、模块锁定环境、已有重试或镜像恢复，重新执行失败步骤 |
| 业务资料缺少口径、结论缺依据或用户纠正项目事实 | 用业务技能核对资料。取得关键事实后复算，按项目记忆规则保留已确认的纠正 |
| 官方框架可稳定复现的缺陷 | 用可公开的最小样例复现，在独立源码副本中修复，跑相关测试并准备补丁 |
| 测试通过且有发布授权 | 使用宿主已有登录身份向已授权平台提交 PR，记录检测到或新建的地址 |

## 从本地恢复到上游发布

1. 从部署清单确定框架版本和项目根路径。用当前项目资料定位问题，用合成数据复现。对外说明交代预期结果、实际结果、复现步骤、根因和测试结果。
2. 在独立源码副本里修改框架和必要的回归用例。隔离目录用于代码和合成样例。业务原件及项目资料留在各自的业务路径。
3. 执行修复脚本的验证与发布步骤。Git 登录、创建远端分支和 PR 依靠宿主已有的相应权限。用户明确要求提交指定平台的 PR 时，沿用本轮授权。项目已批准的自动提交设置按平台生效。
4. 本地验证通过后重跑失败的业务步骤。按授权提交后，核对上游合并状态。已部署项目按 [框架更新](../README.md#已部署项目升级) 获取正式修复。

## 查看、验证和提交

从 `.bailu-install.json` 获取框架路径，向脚本传入已部署项目的绝对路径。在下面的命令中，`excel-date` 是本次修复的短编号，后续继续同一修复时沿用它。

```text
python "<框架>/scripts/framework_repair.py" --project "<项目>" start excel-date
python "<框架>/scripts/framework_repair.py" --project "<项目>" verify excel-date
python "<框架>/scripts/framework_repair.py" --project "<项目>" status excel-date
python "<框架>/scripts/framework_repair.py" --project "<项目>" status excel-date --remote
```

`start` 返回修复源码目录 `source` 和上游基线 `base_commit`。直接在返回的源码目录修复，也可附加 `--mirror github` 或 `--mirror gitee` 指定首选来源。`verify` 通过后记录测试结果和补丁提交。测试失败时继续编辑同一个源码目录，再次 `verify`。用 `status` 省略编号查看项目的修复设置和记录。

已提交的修复可加 `--remote` 获取 PR 是否仍在审阅、已关闭或已合并，以及平台提供的检查结果。遇到与补丁相关的失败，用同一修复编号继续验证和推送。基线已变化时，在最新官方源码上重做复现和验证。

项目默认采用按次授权。用户明确要求本次提交两站时，可以这样发布。

```text
python "<框架>/scripts/framework_repair.py" --project "<项目>" publish excel-date --title "修复 Excel 账期读取" --summary "自造样例复现日期识别错误，已修复并通过回归" --platform both
```

长期授权由用户明示。可选 `github`、`gitee`、`both` 或 `off`，后续发布省略 `--platform` 时采用这个项目设置。重试提交沿用相同的修复编号和 PR。

```text
python "<框架>/scripts/framework_repair.py" --project "<项目>" configure --auto-publish both
```

## 自动合并与镜像

GitHub 是合并入口。面向 `main` 的所有作者和改动类型都走同一套检查。草稿转为可评审、推送新提交或重新打开 PR 后，重新运行 [Verify framework](../.github/workflows/verify.yml)。首次贡献者可能需要维护者先允许 GitHub 运行检查。请在提交未完成时保持草稿状态。

[自动合并](../.github/workflows/auto-merge.yml) 核对来源仓库、分支和提交 SHA。只有同一次验证的 Windows、Linux 两个任务成功且 GitHub 判定可以干净合并时，才按该 SHA 合并。检查失败、冲突、提交变化或平台权限限制都会保留 PR。测试不能验证所有业务假设，提交前请核对政策原文、适用年度和计算口径。

合并后主分支重新验证，成功后[同步 Gitee](../.github/workflows/gitee-mirror.yml)。Gitee 单独发起的 PR 不触发 GitHub 检查，请在 GitHub 提交相同分支。若验证已通过但合并任务未执行，在 Actions 的 **Merge verified pull requests** 选择 `main`，输入对应 PR 的 **Verify framework** 运行编号。若合并已完成但复检未启动，在 `main` 手动运行 **Verify framework**。

## 结果怎么看

`status <短编号> --remote` 并行核对已提交平台的 PR。匿名 GitHub 读取返回 403 时，可用本机已登录的 `gh` 查询同一条 PR。只有各平台都已合并同一个经过验证的提交，才报告 `merged`。`submitted` 表示已提交，等待平台检查或合并。

命令退出码为 3 表示 `pending`。包括检查仍在运行、平台暂时不可用或远端提交与本地验证记录不一致。退出码 1 表示 `failed`，例如检查失败或 PR 已关闭未合并。先根据 `upstream` 中对应平台的信息处理，避免重复开 PR。

- 原任务报告写明恢复后的交付物、复算结果和未解决的缺项。
- 补丁报告写明修复目录、测试结果，以及各平台的 PR 地址或具体阻塞。
- 未通过验证的修复继续留在独立目录。发布权限或网络恢复后，可沿用通过验证的补丁继续提交。

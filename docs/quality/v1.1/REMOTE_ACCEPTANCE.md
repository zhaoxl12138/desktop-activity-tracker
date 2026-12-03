# DayLens V1.1 远端质量验收记录

2026 年 12 月 3 日完成首轮 GitHub 托管 Windows 验收，原始红色结果和四个探针保留在下文。当前整改依据与后续验收见 [QE11-R01 和 QE11-R02 专项复验](REMEDIATION_R01_R02.md)。PR 保持草稿，分支保护和合并仍待人工批准。

## 专项整改后远端验收

- 整改提交 [`fe8e9c930f0a93ccea74ab1de1a128da98f031b0`](https://github.com/zhaoxl12138/desktop-activity-tracker/commit/fe8e9c930f0a93ccea74ab1de1a128da98f031b0) 仅包含两个实现文件和新增专项测试。原始失败仍见本页的历史 Actions 记录。
- QE11-R01 的确定性重现曾观察到重复列，QE11-R02 重现了绕过路径锁及 WinError 5。最终修复在隔离环境通过 40 项回归和四组各 100 轮并发验证，并通过独立审阅。
- 同一个整改提交上的三次托管 Windows 运行均通过，各收集和通过 1,569 项、0 跳过，10 条契约通过，改动覆盖 48 / 48。均已核对归档摘要，原始基线及门槛保持原样。[运行 1](https://github.com/zhaoxl12138/desktop-activity-tracker/actions/runs/47052580614) · [运行 2](https://github.com/zhaoxl12138/desktop-activity-tracker/actions/runs/47052830264) · [运行 3](https://github.com/zhaoxl12138/desktop-activity-tracker/actions/runs/47053112182)
- 现有 `DL-COMPAT-01` 缺少并发迁移选择器，`DL-REPORT-01` 未覆盖软件统计导出。补充提案、现存边界与详细指标见[专项报告](REMEDIATION_R01_R02.md)。分支保护配置及正式合并仍待人工审批。

## 整改前候选与运行证据

| 项目 | 记录 |
| --- | --- |
| 发布范围 | 21 个质量工程文件。核对了暂存树和工作区内容。业务源码、配置、历史审核、用户数据和构建产物均未进入提交。 |
| 基准 | `main` 的 `19c0e25f60b1ddf967921924e20c1e40e904ff9d`。保留原始基线和阈值。 |
| 候选 | `quality/v1.1` 的 `d2114b5be14d2c2a52f70dbf7e0f565b9561e835`。[草稿 PR #2](https://github.com/zhaoxl12138/desktop-activity-tracker/pull/2) |
| GitHub 实际检出 | PR 合成提交 `d28d5670e00f07f6b4df9ad0d30062ac39de4194`，干净检出。它的树 `873570eaa442415ae10f7109ebbe9b3c3108f6d4` 与已复核候选树一致。 |
| 工作流 | `Windows quality gate` 成功校验路径、Python 归档和两套依赖锁。检测步骤失败，产物归档成功。[Actions 运行](https://github.com/zhaoxl12138/desktop-activity-tracker/actions/runs/47006458380) · [JSON 产物](https://github.com/zhaoxl12138/desktop-activity-tracker/actions/runs/47006458380/artifacts/15672676764) |

下载了本记录引用的五份 JSON 归档，逐份与 GitHub 提供的 SHA-256 比对。候选产物的 ZIP 摘要为 `5af26732f105d5d79c2f39b21e1c2edd032224e79c7c38feef6c9a9a55d4c42d`。归档保留期为 30 天。

### 本地与远端对比

| 指标 | 最终本地验收 | 托管 Windows | 对比 |
| --- | --- | --- | --- |
| 环境 | Windows x64 `10.0.19045` | Windows x64 `10.0.20348` | 均为 Python 3.12.14、SQLite 3.53.1、Qt offscreen、pytest 9.2.0、coverage.py 7.18.0、Ruff 0.15.2、Radon 6.0.1。 |
| 用例 | 1,555 通过 | 1,554 通过，1 失败 | 两次均收集 1,555 项，0 跳过。远端第 `shard-05` 组返回 1。 |
| 应用行覆盖率 | 18,535 / 22,092，83.8991% | 18,543 / 22,092，83.9354% | 远端比本地高 0.0363 个百分点。 |
| 应用分支覆盖率 | 4,446 / 6,206，71.6403% | 4,452 / 6,206，71.7370% | 远端比本地高 0.0967 个百分点。 |
| 依赖关系 | 133 模块、439 条边、4 条既有违规 | 相同 | 无新架构违规。 |
| 核心契约 | 10 条通过 | 10 条通过 | 契约选择器通过，全量套件仍捕获并发迁移失败。 |
| 重复率与依赖公告 | 0.655%，25 个锁定包无公告匹配 | 相同 | 托管执行确认依赖锁可用。 |

远端相对原基线的行覆盖率与分支覆盖率变化分别为 -0.0950 和 -0.3545 个百分点，均在原有门禁容差内。候选本身只修改工程治理文件，增量应用行和分支没有分母，本次仍执行了全项目覆盖率与核心模块对比。失败门禁为 `pytest`。

## 独立远端故障探针

每条探针分支从候选开始，各自只增加一个合成改动。四个草稿 PR 均指向仍无治理工作流的原 `main`，现场复用了候选中的 Windows 检查。全部在取证后关闭，均未合并。

| 探针与候选 SHA | 实际 Actions 与归档 | 核对结果 |
| --- | --- | --- |
| 失败测试，[PR #4](https://github.com/zhaoxl12138/desktop-activity-tracker/pull/4)，`3fc56b0affc54f5e4bc7eb400e212ea01ffa3c15` | [运行](https://github.com/zhaoxl12138/desktop-activity-tracker/actions/runs/47006697333) · [产物](https://github.com/zhaoxl12138/desktop-activity-tracker/actions/runs/47006697333/artifacts/15672612164) | 识别注入的合成断言，触发 `pytest` 与 `DL-AI-01` 契约失败。该运行还出现并发数据库迁移错误。 |
| 架构违规，[PR #5](https://github.com/zhaoxl12138/desktop-activity-tracker/pull/5)，`c471407453dba10ba7f85f9b5c5b6bfe4d6039cf` | [运行](https://github.com/zhaoxl12138/desktop-activity-tracker/actions/runs/47006708096) · [产物](https://github.com/zhaoxl12138/desktop-activity-tracker/actions/runs/47006708096/artifacts/15671218631) | 触发 `repository-upper-layer`，定位到仓储层探针第 1 行。另有探针文件覆盖率失败及真实并发导出测试错误。 |
| 覆盖率退化，[PR #3](https://github.com/zhaoxl12138/desktop-activity-tracker/pull/3)，`4dc92694b8097b4f15555faa388ce50acf217c5d` | [运行](https://github.com/zhaoxl12138/desktop-activity-tracker/actions/runs/47006680947) · [产物](https://github.com/zhaoxl12138/desktop-activity-tracker/actions/runs/47006680947/artifacts/15673516672) | 触发 `changed_coverage`，新增行和分支合计覆盖 0 / 6。该运行还出现并发数据库迁移错误。 |
| 基线改动，[PR #6](https://github.com/zhaoxl12138/desktop-activity-tracker/pull/6)，`69d4de235dc11fa3fe5ddc9178b6c366e55a11a6` | [运行](https://github.com/zhaoxl12138/desktop-activity-tracker/actions/runs/47006712041) · [产物](https://github.com/zhaoxl12138/desktop-activity-tracker/actions/runs/47006712041/artifacts/15671642549) | 仅改变基线空行。远端首次导入摘要校验拒绝该文件，记录 `Initial baseline digest differs from the independently reviewed baseline`，质量工具返回 2，作业失败。 |

## 整改前真实失败与合并建议

- **QE11-R01，P1，并发迁移。** 干净候选和两个探针运行均在 `test_cli_schema_migration_is_safe_when_readers_start_together` 失败。测试以四个线程同步初始化合成 V3 库。`connection_repository.py:359` 先读列清单，`:374` 按该清单执行 `ALTER TABLE`。远端分别出现 `duplicate column name: classification_version` 和 `duplicate column name: engaged_seconds`。证据支持迁移检查与更新之间存在竞争，观察到至少一个调用者失败。真实用户库、实际数据丢失和跨进程影响尚未验证。[候选作业](https://github.com/zhaoxl12138/desktop-activity-tracker/actions/runs/47006458380/job/143912795235)
- **QE11-R02，P2，同目标并发导出。** 架构探针运行中的既有 `test_concurrent_selected_target_exports_are_complete` 在 `software_stats_service.py:89` 的 `os.replace` 返回 `WinError 5`。同一 Windows 目标的并发导出存在已观察到的失败。锁的来源以及不同设备上的复现率待确认。[探针作业](https://github.com/zhaoxl12138/desktop-activity-tracker/actions/runs/47006708096/job/143913667445)

建议保持 PR #2 为草稿。业务缺陷的整改与复验需要单独授权。

## 绕过复核与未验证事项

- 初次导入核对固定的基线文件摘要、提交和 Git 树。已有基线时，`quality_check.py:424` 阻断候选修改，比较取自 Git 基准。覆盖豁免、测试收集下滑、跳过项和缺失契约也有独立检查。阈值跟随已审查的质量工具版本。
- 目前 `main` 没有有效保护。仓库写入者可以绕过 PR，以及在候选治理文件中改动工作流、扫描范围或阈值。未来的合并控制依赖实际启用的分支禁绕过规则、唯一必需检查和基准分支的 CODEOWNERS。普通源代码和测试的逻辑弱化仍需独立审查。[分支保护配置方案](GITHUB_GOVERNANCE.md)
- 整改前的红色检查已确认。缺少强制检查时拒绝合并、红色检查不可合并、合格 PR 获独立审批后可合并、禁止直接推送或强推 `main` 均待配置后验收。正式发布待验证。

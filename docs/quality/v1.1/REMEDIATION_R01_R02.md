# QE11-R01 与 QE11-R02 专项整改及独立复验

整改基准是草稿 [PR #2](https://github.com/zhaoxl12138/desktop-activity-tracker/pull/2) 的 `afbee12f6946435ae46c7962bf1cb9f714464ce6`。修复范围为两个实现文件和一份新增专项测试。原始业务基线 `19c0e25`、质量阈值、既有测试及十条核心契约保留。所有验证使用合成数据、临时数据库及隔离路径。

## 整改前证据

- **QE11-R01，并发迁移。** [候选初次运行](https://github.com/zhaoxl12138/desktop-activity-tracker/actions/runs/47006458380)与[原报告提交复验](https://github.com/zhaoxl12138/desktop-activity-tracker/actions/runs/47008027877)在 V3 合成旧库的并发迁移测试中出现重复列错误。本地测试以屏障确保两个旧实现连接先读到同一份字段清单，再执行加列，确定性触发 `duplicate column name: engaged_seconds`。中间验证还确认了两个进程首次切换 WAL 时会直接报 `database is locked`。
- **QE11-R02，同目标导出。** [原架构探针运行](https://github.com/zhaoxl12138/desktop-activity-tracker/actions/runs/47006708096/job/143913667445)的既有并发导出测试出现 `WinError 5`。本地持有目标路径锁并观察另一线程，第一个事件仍是替换。使用 Win32 句柄阻止已有目标被删除时，旧实现确实收到 `WinError 5`，错误信息只给出了系统拒绝访问。中间压力测试还观察到加入互斥后偶发的短暂 Windows 拒绝替换，因此增加了有界重试。

## 实现与风险边界

- **迁移事务。** `connection_repository.init_db` 在事务外切换 WAL，然后把 `BEGIN IMMEDIATE` 放在新连接的 `executescript` 开头。schema 初始化、版本与字段查询、迁移、运行时索引、触发器和版本标记都在同一事务中。移除了 `_run_migrations` 的内部提交，连接上下文统一提交或回滚。WAL 切换只在短暂的 SQLite 锁竞争时，在配置预算内重试。迁移语句出错会回滚。原有陈旧 WAL 恢复仍在预算之前进行，所以 `busy_timeout_ms` 不是整个初始化调用的墙钟上限。
- **导出发布。** `software_stats_service._atomic_copy_to_target` 先写同目录临时文件并 `fsync`，随后复用 Windows `report_path_lock` 在替换阶段按规范化目标路径串行。互斥沿用 5 秒等待上限，不同目标可并行。Windows 替换错误 5、32、33 在取得锁后最多重试约 0.5 秒，目标持续被占用时返回带路径和关闭占用或检查写权限的错误。原子替换失败时，已有目标保持完整。若第三方同时独占临时文件本身，系统可拒绝最后的删除，原文件仍保持完整。此限制已在合成检查中记录。

## 本地复验

本地候选 `dc510110a2238ac8eb51c5f2767c9c61344fc363`，Git 树 `487644784a3ad714769d4a3fd0750871ef42d507`。修复前确定性抽查为 3 失败。最终专项套件为 40 通过，四个并发场景各连续跑满 100 轮，包括线程迁移、进程迁移、同目标线程导出和同目标进程导出。测试覆盖 V3/V4 旧库、既有 V1/V2 用例、回滚、忙锁恢复、幂等、原始分类及时间统计、不同路径并行、外部占用、写入失败及临时文件清理。

完整本地 `full --base 19c0e25` 在干净 Windows 检出运行，1,569 通过，0 跳过，0 门禁违规，0 未验证。行覆盖率 83.9277%，分支覆盖率 71.6999%，新增和改动应用行及分支覆盖 **48 / 48**，全项目重复率 0.6543%。10 条核心契约通过，原 4 条架构违规保持登记。

独立只读审阅核对了同一候选树与 `afbee12` 的差异，并在单独的 Windows 隔离环境复跑四个相关测试文件，40 项全部通过。独立 `quick` 的 10 条契约也全部通过。审阅未发现新增阻断问题。陈旧 WAL 预处理的独立等待和外部独占临时文件的边界均在基准和候选上复现，已单独说明。

## 远端验收

整改提交 [`fe8e9c930f0a93ccea74ab1de1a128da98f031b0`](https://github.com/zhaoxl12138/desktop-activity-tracker/commit/fe8e9c930f0a93ccea74ab1de1a128da98f031b0) 已推送到 `quality/v1.1`。草稿 PR 的首次同步及两次计划内的重新打开，各触发一个独立运行。三次均在固定 Windows x64、Python 3.12.14、SQLite 3.53.1 上使用原有 PR 门禁入口，运行完整测试、契约、覆盖率、重复率、架构、静态和依赖检查。本地 `full` 另执行合成性能基准。三次运行使用同一整改 Git 树，逐份核对归档 SHA-256、触发提交与干净检出标记。原先的红色记录均保留。

| 次数 | Actions 与报告 | 完整测试 | 行 / 分支覆盖率 | 改动覆盖 | 结论 |
| --- | --- | --- | --- | --- | --- |
| 1 | [运行 47052580614](https://github.com/zhaoxl12138/desktop-activity-tracker/actions/runs/47052580614) · [JSON 归档](https://github.com/zhaoxl12138/desktop-activity-tracker/actions/runs/47052580614/artifacts/15694235309) | 1569 通过，0 失败，0 跳过 | 83.9638% / 71.7965% | 48 / 48 | 通过 |
| 2 | [运行 47052830264](https://github.com/zhaoxl12138/desktop-activity-tracker/actions/runs/47052830264) · [JSON 归档](https://github.com/zhaoxl12138/desktop-activity-tracker/actions/runs/47052830264/artifacts/15693581777) | 1569 通过，0 失败，0 跳过 | 83.9864% / 71.8287% | 48 / 48 | 通过 |
| 3 | [运行 47053112182](https://github.com/zhaoxl12138/desktop-activity-tracker/actions/runs/47053112182) · [JSON 归档](https://github.com/zhaoxl12138/desktop-activity-tracker/actions/runs/47053112182/artifacts/15693512062) | 1569 通过，0 失败，0 跳过 | 83.9367% / 71.7321% | 48 / 48 | 通过 |

三次均为 10 条核心契约通过、0 门禁违规、0 未验证。原有四条架构依赖继续登记，无新增违规。所有结果均在原覆盖率阈值内。

## 契约补充提案

- `DL-COMPAT-01` 当前覆盖 V1/V3 迁移、幂等与旧恢复，现有选择器未覆盖并发入口。建议后续将线程和进程迁移、故障回滚和忙锁恢复列为显式选择器，并把“索引与触发器同事务”写入验证描述。
- `DL-REPORT-01` 约束报告定稿与原文件保护。软件统计 CSV/Markdown 的选定目标导出不在其现有范围内。建议独立评审新增 `DL-EXPORT-01`，验证同路径串行、不同路径并行、占用有界失败、原文件完整及临时文件清理。

治理标准、契约文件及基线保持原样。分支保护、主分支合并及正式发布仍待人工审批。

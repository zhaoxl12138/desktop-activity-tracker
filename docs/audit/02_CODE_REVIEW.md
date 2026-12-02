# 02 代码质量与缺陷清单

## 判定规则

P0–P4 使用任务的严重等级。每条记录单独注明性质与验证状态。静态确认表示代码及调用关系足以支持结论；未覆盖的实际系统、时序或用户数据范围在各记录和 04 中标明。修复成本为粗估，包含相关回归测试，依赖开发者确认方案。安全与性能专项的完整记录分别见 [03 安全](03_SECURITY_REVIEW.md) 和 [05 性能](05_PERFORMANCE_REVIEW.md)。

## 构建、发布、测试与文档

### BLD-01 · P1 · 发布回滚可在恢复旧程序前中断

| 字段 | 内容 |
| --- | --- |
| 性质、所属模块 | 已确认缺陷。Windows 发布与升级。 |
| 文件与行 | tools/build_release.py:68–85、177–185、188–220；tests/test_build_release_script.py:84–102。 |
| 问题与触发条件 | 新版已替换旧版目录且仍运行，等待就绪失败。回滚再次请求安全退出；若候选未写健康状态、状态指向旧 PID 或退出应答超时，退出助手抛错，回滚的后续目录切换和旧程序启动均跳过。 |
| 影响范围 | 正在运行的安装从旧版升级失败时可能停在无记录能力的新版。上一程序目录仍可能保留，恢复需人工介入。 |
| 代码证据 | 异常处理内先调用 _stop_running_gracefully，随后才执行两次 os.replace 并启动上一版，中间缺少二次失败处理。现有回滚测试的替身总能清空 PID。 |
| 修复建议 | 将更新拆成记录在案的预检、停止、切换和恢复状态。候选隔离验证后再切换。对仍在运行且无法确认安全退出的候选保留数据和上一版，并提供可继续的恢复步骤与准确状态。覆盖冷启动和退出失败。 |
| 修复成本、回归风险 | 2–4 人日；高，涉及 Windows 目录占用、watchdog、数据恢复与升级中断。 |
| 置信度、验证状态 | 高；静态确认，隔离替身注入二次退出失败确认跳过目录回滚与旧版启动。真实进程和发布包升级未验证。 |

### BLD-02 · P2 · 源码启动说明漏掉包路径准备

| 字段 | 内容 |
| --- | --- |
| 性质、所属模块 | 已确认缺陷。源码安装与启动说明。 |
| 文件与行 | README.md:43–48；pyproject.toml:35–43；run.bat:1–3。 |
| 问题与触发条件 | 全新快照只按 README 安装 requirements，再从项目根目录调用模块。项目采用 src 布局，requirements 仅列依赖，源码入口无法被解释器发现。 |
| 影响范围 | 新用户及自动化按文档部署源码时启动失败；已有安装或显式配置模块路径的环境可绕过。 |
| 代码证据 | setuptools 仅在安装项目时处理 src 布局，run.bat 显式切到 src。隔离根目录执行 python -E -B -m daylens.main --help 返回 ModuleNotFoundError。 |
| 修复建议 | 提供一致的项目安装或源码启动指令，并在隔离 Windows 环境核对 CLI、GUI 与构建命令；单独声明开发/构建依赖。 |
| 修复成本、回归风险 | 半人日；低。 |
| 置信度、验证状态 | 高；已在临时目录验证入口失败，完整依赖安装和 GUI 未验证。 |

### BLD-03 · P2 · 升级备份失败会留下可被选中的不完整快照

| 字段 | 内容 |
| --- | --- |
| 性质、所属模块 | 已确认缺陷。升级备份与恢复入口。 |
| 文件与行 | tools/build_release.py:147–168、196–200；src/daylens/services/backup_service.py:62–79、181–199。 |
| 问题与触发条件 | 升级先创建最终名称目录，写 SQLite 文件后再复制配置及派生数据。若后续复制失败，目录仍在；恢复侧可把只有 usage.db 的 before-update 目录识别为最近快照。 |
| 影响范围 | 本地恢复副本可能缺失报告、规则、配置或手机记录。升级快照取于旧程序最终退出与刷新以前，需另行验证其恢复时点。 |
| 代码证据 | _backup_runtime 直接写入终态目录且无完成标记。latest_backup 对 before-update 仅检查名称和 usage.db，restore_backup_copy 也仅以该数据库文件作为入口检查。 |
| 修复建议 | 共用采用暂存、验证和同卷发布的备份协议。写入来源、完整性及数据检查点元数据，排除部分完成的快照并验证升级前最后一次安全落盘。 |
| 修复成本、回归风险 | 2–4 人日；中，涉及既有 before-update 备份的识别和升级顺序。 |
| 置信度、验证状态 | 高；静态确认目录发布与恢复判据。真实 I/O 故障和恢复未验证。 |

### TST-01 · P2 · 发布测试容易放过接线与回滚故障

| 字段 | 内容 |
| --- | --- |
| 性质、所属模块 | 已确认测试技术债务。发布测试。 |
| 文件与行 | tests/test_packaging_spec.py:9–17；tests/test_build_release_script.py:20–36、84–102；tools/build_release.py:209–220。 |
| 问题与触发条件 | 文本断言只检查 spec 和脚本包含特定标记；目录切换用例以必成功的退出替身模拟失败回滚。发布路径变为不可达或退出失败时，这些断言仍可能满足。 |
| 影响范围 | 测试结果不足以作为 onedir 产物、配置清单和升级回滚的验收证据。 |
| 代码证据 | 测试使用字符串包含，现有流程用例的 stop 清空 PID，未覆盖二次退出异常。 |
| 修复建议 | 保留快速结构测试的前提下增加合成运行目录下的发布行为断言，核对保留的数据、恢复动作、包内容及失败状态。 |
| 修复成本、回归风险 | 1–2 人日；低，需保证 Windows 环境隔离。 |
| 置信度、验证状态 | 高；静态确认，已有 onedir 文本用例单独通过，发布行为全套未验证。 |

### DOC-01 · P3 · 日报规范与现行 V2 输出契约漂移

| 字段 | 内容 |
| --- | --- |
| 性质、所属模块 | 已确认文档缺陷。日报及验收规范。 |
| 文件与行 | docs/DAILY_REPORT_SPEC.md:73–89、114–122；docs/TEST_PLAN.md:252–262；README.md:24–25；src/daylens/exporter.py:390–409。 |
| 问题与触发条件 | 使用旧日报规格、旧效率评分验收或据此集成报告。现有用户入口统一使用 V2 生成，README 说明报告已改为目标与可信证据结构。旧规格仍以分析工作占比和旧时段结构为依据。 |
| 影响范围 | 文档驱动开发和验收可能继续保护被替代的旧语义，导致新增验收条件和解析器漂移。 |
| 代码证据 | export_markdown 调用 _export_v2，后者组装 V2 模型并渲染；旧效率评分仍在私有辅助函数和直接调用它的测试中。 |
| 修复建议 | 版本化报告规范，提供 V2 合成样例。标记旧规范适用版本，按 ReportJob 验证公开输出。 |
| 修复成本、回归风险 | 半至一人日；低。 |
| 置信度、验证状态 | 高；静态核对文档及调用。完整 GUI 生成流程未验证。 |

## 分类、报表与业务状态

### BIZ-01 · P1 · 分类纠错跨 SQLite 和 JSON 分段提交

| 字段 | 内容 |
| --- | --- |
| 性质、所属模块 | 已确认缺陷。手工分类纠错和规则学习。 |
| 文件与行 | src/daylens/services/classification_correction_service.py:155–179、247–272、284–318。 |
| 问题与触发条件 | 历史行和进程规则已提交，标题覆盖规则在后续 JSON 操作才写入。若进程在两次提交之间退出，历史纠错和未来分类可永久分离。若 JSON 写入失败，按行 ID 和规则键覆盖旧值，补偿期间的并发修改可能被覆盖。 |
| 影响范围 | 手工纠错、分类审计、后续匹配，以及以纠错数据为输入的统计与报告。时长保守校验仍在。 |
| 代码证据 | SQL 事务内记录审计信息后 conn.commit，随后调用 save_override。预先写入的审计内容缺少足以重放标题覆盖的提交状态。_restore_database 未校验现有行版本。JSON 自己的日志可在下次读取时重放，若前次重放中断时 SQL 已补偿，还可能出现相反方向的不一致。见 intelligence_state.py:118–119、classification_state_service.py:31–44、78–87。 |
| 修复建议 | 建立单一事务状态源，或以 SQLite 操作记录保存可恢复、幂等的跨存储意图，补偿按版本判断。覆盖异常退出、重复调用与并发修改。 |
| 修复成本、回归风险 | 3–5 人日；高，涉及现有纠错流程、派生状态与升级。 |
| 置信度、验证状态 | 高；静态确认提交缺口。进程中断及并发分支未动态验证。 |

### BIZ-02 · P2 · 目标变更未使已生成原生报告过期

| 字段 | 内容 |
| --- | --- |
| 性质、所属模块 | 已确认缺陷。目标、原生报告定稿。 |
| 文件与行 | src/daylens/services/report_v2_service.py:45–75、171–178、219–225；report_finalization.py:223–240；src/daylens/gui/pages/reports.py:549–562；services/report_freshness_service.py:8–30。 |
| 问题与触发条件 | 只修改已定稿时段的目标计划或手工完成状态，且会话、报告文件保持原状。定稿的变更检查基于历史会话修订和文件状态，原生报告可保留旧目标内容。页面的摘要检查只处理 AI 依据。 |
| 影响范围 | 已生成的日报、周报、月报中的目标、成果和建议段落与当前业务状态不一致。 |
| 代码证据 | V2 模型读取目标计划和评估；定稿比较 query_completed_history_revision、review 和目标文件，未纳入目标输入。 |
| 修复建议 | 将每个周期的目标计划、分配和确认状态纳入原生指纹；在报告中心展示时效，保留手改正文确认流程。 |
| 修复成本、回归风险 | 2–3 人日；中，涉及历史终稿和候选审批。 |
| 置信度、验证状态 | 高；静态确认，完整 UI 未验证。 |

### BIZ-03 · P2 · 手动生成报告可覆盖同周期手改正文

| 字段 | 内容 |
| --- | --- |
| 性质、所属模块 | 已确认缺陷。报告生成、定稿和本地用户编辑。 |
| 文件与行 | src/daylens/services/reports_service.py:68–70、83–86；src/daylens/gui/pages/reports.py:695–719；src/daylens/exporter.py:390–409；src/daylens/services/report_sections.py:30–37。 |
| 问题与触发条件 | 本地原生报告已被用户编辑，随后从快捷入口或报告中心再次生成同一周期的报告。该入口直接重写目标文件，沿用 AI 附加内容但没有先核对手改正文。 |
| 影响范围 | 手工修改的原生报告正文可能丢失。回收能力依赖之前的独立备份。 |
| 代码证据 | 生成入口指向既有规范路径并经 _export_v2 原子替换。preserve_summary 仅复用旧 AI 段落；定稿已有不同的手改冲突判断可以复用。 |
| 修复建议 | 根据文件身份/摘要拦截覆盖并生成候选，显式确认后替换并保留上一稿。构造自动、手动和 CLI 入口的冲突测试。 |
| 修复成本、回归风险 | 1–3 人日；中，涉及报告快捷入口与稳定文件路径。 |
| 置信度、验证状态 | 高；静态确认。真实用户文件未访问，GUI 未验证。 |

## 安全与性能缺陷索引

| 编号 | 级别 | 模块与问题 | 完整记录 |
| --- | --- | --- | --- |
| SEC-01 | P1 | 手机接收设置自动执行共享 Vault 脚本 | [03 安全审核](03_SECURITY_REVIEW.md) |
| SEC-02 | P1 | 升级后旧云端排除配置失效 | [03 安全审核](03_SECURITY_REVIEW.md) |
| SEC-03 | P2 | 冻结打包收录运行配置目录 | [03 安全审核](03_SECURITY_REVIEW.md) |
| SEC-04 | P2 | 最近标题脱敏残余片段可出现在云端数据 | [03 安全审核](03_SECURITY_REVIEW.md) |
| SEC-05 | P2 | 发布依赖、组件清单和资产许可证证据不足 | [03 安全审核](03_SECURITY_REVIEW.md) |
| BIZ-04 | P2 | 仪表盘历史缓存命中仍重复处理历史 | [05 性能审核](05_PERFORMANCE_REVIEW.md) |
| BIZ-05 | P2 | 单日活动明细需要扫描全表 | [05 性能审核](05_PERFORMANCE_REVIEW.md) |
| BIZ-06 | P2 | 手机归档同步反复读取未变更文件 | [05 性能审核](05_PERFORMANCE_REVIEW.md) |
| DEBT-01 | P3 | 规则和报表层存在反向依赖 | [06 技术债务](06_TECHNICAL_DEBT.md) |
| DEBT-02 | P3 | 遗留报告辅助代码仍由私有断言保护 | [06 技术债务](06_TECHNICAL_DEBT.md) |

## 记录、持久化与启动

### CORE-01 · P1 · CLI 采样累积漂移可使有效会话被排除

| 字段 | 审核结果 |
| --- | --- |
| 所属模块与位置 | CLI 计时、记录和可信汇总，[command_handlers.py:87](../../src/daylens/services/command_handlers.py#L87)、[session_tracker.py:622](../../src/daylens/session_tracker.py#L622)、[session_tracker.py:1245](../../src/daylens/session_tracker.py#L1245)、[stats_repository.py:142](../../src/daylens/repositories/stats_repository.py#L142)、[stats_repository.py:198](../../src/daylens/repositories/stats_repository.py#L198) |
| 类型与问题 | 真实缺陷。CLI 在每次采样和控制台输出完成后睡满一个配置间隔，记录却按间隔常量累加。单次耗时未达到间隙阈值时，漂移会持续累积。 |
| 触发条件 | 使用 CLI start 长时间保持同一应用会话，采样、控制台输出或调度开销累积超过可信汇总的 300 秒容差。以 1 秒间隔和每轮 0.1 秒开销为例，约 3,000 轮产生 300 秒漂移。隔离模拟 3,101 次采样时，墙钟 3,410 秒，原始主动记录 3,101 秒，可信主动时长 0 秒，异常会话 1 条。 |
| 影响范围 | CLI 中生成的合格前台活动可能被可信汇总移入异常会话，影响记录指标与基于可信数据的分析。GUI 使用基于单调时钟的固定目标排程，同类常规开销的累积路径不同。 |
| 代码证据 | CLI 的 finally 调用 time.sleep(sample_interval)，SessionTracker 按 sample_interval 增加 duration_seconds，可信汇总检测 abs(wall_seconds - duration) > 300 后增加异常会话计数，并跳过该会话的可信时长累加。 |
| 修复建议 | 提取并共用固定目标采样调度，测量单调时间差并定义缺样/系统休眠的归属政策，增加端到端长时段和注入耗时测试。 |
| 修复成本与回归风险 | 中，约 2–4 人日。高，间隙、休眠、空闲阈值、报表区间和旧记录兼容需要回归。 |
| 置信度与验证状态 | 高，静态确认并经合成时钟、前台和输入验证。Windows 长时间 CLI 记录和真实开销未验证。 |

### CORE-02 · P2 · 暂停落盘失败后会在下次启动恢复采集

| 字段 | 审核结果 |
| --- | --- |
| 所属模块与位置 | GUI 暂停偏好，[worker.py:123](../../src/daylens/gui/worker.py#L123)、[worker.py:930](../../src/daylens/gui/worker.py#L930)、[main_window.py:960](../../src/daylens/gui/main_window.py#L960)、[recording_preference.py:19](../../src/daylens/services/recording_preference.py#L19) |
| 类型与问题 | 真实缺陷。GUI 先设置当前进程暂停，随后保存偏好。保存失败时仅提示当前已暂停，既未重试也未提示重启会重新开始采集。 |
| 触发条件 | 原偏好为继续采集或首次运行时没有偏好文件，用户点击暂停，原子写入因磁盘/权限问题失败，之后重启 GUI 或由进程守护恢复。 |
| 影响范围 | 暂停在当前进程内有效。新进程可能恢复窗口元数据采集，违反用户对暂停持久性的预期。 |
| 代码证据 | pause 设置两个 Event 后调用 save(True)，异常由 MainWindow 弹窗。is_paused 在偏好文件缺失时返回 False，也会接受上次保存的 paused=False。 |
| 修复建议 | 保持当前进程立即停采。明确提示重启语义并提供可重试的暂停落盘动作，增加磁盘写失败、退出以及守护重启回归。CLI 显式 start 的覆盖语义应独立定义并在文档说明。 |
| 修复成本与回归风险 | 小至中，约 1–3 人日。中，保存失败、恢复按钮和守护重启状态要一起验证。 |
| 置信度与验证状态 | 高，静态确认。真实写入故障与守护重启未验证。 |

### CORE-03 · P2 · 首次保存后同一会话的标题停止落盘

| 字段 | 审核结果 |
| --- | --- |
| 所属模块与位置 | 会话状态机、持久化及按标题订正，[session_tracker.py:889](../../src/daylens/session_tracker.py#L889)、[session_tracker.py:1127](../../src/daylens/session_tracker.py#L1127)、[session_runtime_service.py:25](../../src/daylens/services/session_runtime_service.py#L25)、[session_repository.py:78](../../src/daylens/repositories/session_repository.py#L78)、[classification_correction_service.py:217](../../src/daylens/services/classification_correction_service.py#L217) |
| 类型与问题 | 真实缺陷。同应用同分类中标题变化时 Tracker 会刷新当前标题，但会话首次插入后之后只更新结束时间、计数与少量字段。因此持久化标题取决于第一次落盘的时刻。 |
| 触发条件 | 普通应用/浏览器在同分类会话内切换窗口或页面，变化发生在首轮周期落盘后，未触发独立分类或视频标题切分。 |
| 影响范围 | 历史标题与实时记录不一致。按标题匹配的订正及报表证据可能关联旧标题。 |
| 代码证据 | Tracker 更新 window_title 与 normalized_title；SessionRuntimeStore 对已有 session_id 调用 update_session；SQL SET 列表不含两列。订正使用持久化标题构造匹配键。 |
| 修复建议 | 明确标题字段表示首帧、末帧还是证据集合。对可变快照落盘与订正需求使用同一语义，增设同应用切页、首次 flush 前后和重放测试。 |
| 修复成本与回归风险 | 中，约 2–4 人日。中，浏览器按标题订正和历史归因依赖该语义。 |
| 置信度与验证状态 | 高，静态确认并经内存 SQLite 验证。第二次保存后 Tracker 标题为 Example B，数据库仍为 Example A。真实采样和各报表的受影响比例未验证。 |

### CORE-04 · P2 · 最短会话设置未控制持久化

| 字段 | 审核结果 |
| --- | --- |
| 所属模块与位置 | 会话过滤、配置契约，[config.example.yaml:9](../../config/config.example.yaml#L9)、[session_tracker.py:217](../../src/daylens/session_tracker.py#L217)、[session_tracker.py:1127](../../src/daylens/session_tracker.py#L1127)、[session_tracker.py:1383](../../src/daylens/session_tracker.py#L1383)、[command_handlers.py:69](../../src/daylens/services/command_handlers.py#L69)、[test_recording_worker.py:420](../../tests/test_recording_worker.py#L420) |
| 类型与问题 | 真实缺陷。示例配置承诺低于 min_session_seconds 不写库，GUI 和 CLI 都传入并保存该值，但 Tracker 的 flush 和结束逻辑未按时长判断。 |
| 触发条件 | 配置最短会话大于实际会话时长，随后关闭、切换应用，或让周期 flush 早于阈值。 |
| 影响范围 | 预期被过滤的短记录保存，影响计数、时间线和噪声。CLI 启动时仍展示该配置。 |
| 代码证据 | self.min_session 只在初始化/设置重载被赋值。_maybe_flush 和 _emit_session 调用持久化前均无阈值判断；现有设置测试验证属性赋值。 |
| 修复建议 | 为结束、部分落盘、恢复及注意力校正定义阈值契约并统一执行，增加低于、等于和高于阈值的落库断言。 |
| 修复成本与回归风险 | 中，约 2–3 人日。中，改变历史和报表的短会话分布，需守住时长归属。 |
| 置信度与验证状态 | 高，静态确认并经内存 SQLite 验证。阈值 10 秒时，1 秒会话结束后仍入库。真实录制集成与其他阈值边界未验证。 |

### CORE-05 · P2 · 计数重写可倒退人工或 AI 分类来源

| 字段 | 审核结果 |
| --- | --- |
| 所属模块与位置 | 会话 SQL 写入、历史分类回填，[session_runtime_service.py:25](../../src/daylens/services/session_runtime_service.py#L25)、[session_runtime_service.py:46](../../src/daylens/services/session_runtime_service.py#L46)、[session_repository.py:78](../../src/daylens/repositories/session_repository.py#L78)、[classification_correction_service.py:249](../../src/daylens/services/classification_correction_service.py#L249)、[ai_classification_backfill_service.py:133](../../src/daylens/services/ai_classification_backfill_service.py#L133)、[session_tracker.py:572](../../src/daylens/session_tracker.py#L572) |
| 类型与问题 | 真实缺陷。保存已有会话或重写注意力计数时，使用内存中版本重新推导并覆盖数据库中的 classification_version、classification_policy_version、classification_source。同时不写分类字段，导致分类结果与来源不一致。 |
| 触发条件 | 一条已有会话仍由 Tracker 持有或存在待处理注意力重写，期间被人工订正或 AI 回填，在下一轮计数写入之前已提交分类 SQL。 |
| 影响范围 | 历史证据、分类来源以及依赖来源的判断发生倒退。分类字段仍保留回填结果。 |
| 代码证据 | 人工/AI SQL 分别写入 manual-correction-v1 / ai-high-backfill-v1；随后持久化以 session_id 更新分类版本、策略版本和来源，输入来自旧内存会话。 |
| 修复建议 | 将计数持久化与分类字段更新分成独立的列权限或版本化更新；为人工/AI 回填后的重复 flush、注意力修正及恢复重放建立组合回归。 |
| 修复成本与回归风险 | 中，约 2–4 人日。中，兼容旧 schema、回填事务与状态恢复。 |
| 置信度与验证状态 | 高，静态确认并经内存 SQLite 验证。模拟分类事务已写入人工来源后调用实际 rewrite_session，分类 creative 保留，来源从 manual 变为 local_rule。真实回填并发及进程故障重放未验证。 |

### CORE-06 · P2 · 同目录换库会复用上一数据库的每日备份

| 字段 | 审核结果 |
| --- | --- |
| 所属模块与位置 | 数据库切换、每日备份，[app_paths.py:19](../../src/daylens/app_paths.py#L19)、[settings_service.py:54](../../src/daylens/services/settings_service.py#L54)、[backup_service.py:62](../../src/daylens/services/backup_service.py#L62)、[backup_service.py:100](../../src/daylens/services/backup_service.py#L100)、[main_window.py:1119](../../src/daylens/gui/main_window.py#L1119) |
| 类型与问题 | 真实缺陷。每日备份以数据库父目录和日期作为去重键，只检查通用文件名及标记存在，未核对当前数据库标识。 |
| 触发条件 | 同一天曾自动备份数据库 A，然后通过设置切换至同一父目录下的数据库 B。 |
| 影响范围 | 数据库 B 的首日自动备份未创建，恢复可选中 A 的历史。手工备份采用唯一目录名，可独立补做。 |
| 代码证据 | AppPaths.backups_dir 为 database.parent / backups，daily_backup_exists 仅验证 daily-日期 下的 usage.db 与 backup.json。GUI 直接跳过或服务返回已有备份。 |
| 修复建议 | 去重键绑定数据库稳定标识，标记记录快照来源，恢复 UI 显示标识并兼容旧目录。 |
| 修复成本与回归风险 | 中，约 2–4 人日。中，跨日备份、双位置备份、历史目录兼容需回归。 |
| 置信度与验证状态 | 高，静态确认。双库切换和恢复未验证。 |

### CORE-07 · P2 · Windows 时钟回拨可生成起止倒序的会话

| 字段 | 审核结果 |
| --- | --- |
| 所属模块与位置 | 时钟、记录状态、数据校验，[session_tracker.py:615](../../src/daylens/session_tracker.py#L615)、[session_tracker.py:1245](../../src/daylens/session_tracker.py#L1245)、[measurement.py:48](../../src/daylens/measurement.py#L48)、[worker.py:398](../../src/daylens/gui/worker.py#L398)、[stats_repository.py:120](../../src/daylens/repositories/stats_repository.py#L120) |
| 类型与问题 | 真实缺陷。采样诊断会识别墙钟回拨，但写入路径继续使用回拨后的 datetime.now 更新会话。 |
| 触发条件 | 已打开短时会话时系统本地时间回拨到会话开始之前，然后仍在相同日期、应用和分类记录或结束。 |
| 影响范围 | 记录进入异常会话，可信聚合排除该段，部分历史视图的区间查询失去可用证据。 |
| 代码证据 | Gap 只比较正向阈值；_tick_current 写入 now 作为结束时间；worker 将时钟观测值交给诊断，距上次 tick 的间隔和状态未据此修正；_strict_session_interval 拒绝结束早于起始。 |
| 修复建议 | 基于单调时钟确定观测段和时长，检测墙钟逆跳时按可信时间封段，验证夏令时回拨、手工校时和跨日。 |
| 修复成本与回归风险 | 中，约 2–4 人日。高，报表日期、时间线区间及旧数据库的本地时间语义需要保留。 |
| 置信度与验证状态 | 高，静态确认并经合成时钟验证。从 09:00 回拨至 08:59 后，会话起止倒序且被标记异常。Windows 实际系统时钟回拨未验证。 |

### CORE-08 · P2 · 长历史启动完整扫描位于 GUI 启动关键路径

| 字段 | 审核结果 |
| --- | --- |
| 所属模块与位置 | 启动数据检查、诊断，[gui_bootstrap.py:102](../../src/daylens/services/gui_bootstrap.py#L102)、[gui_bootstrap.py:135](../../src/daylens/services/gui_bootstrap.py#L135)、[bootstrap_runtime_service.py:53](../../src/daylens/services/bootstrap_runtime_service.py#L53)、[data_quality_service.py:43](../../src/daylens/services/data_quality_service.py#L43) |
| 类型与问题 | 技术债务。每次启动先同步扫描完整会话表，整表 fetchall 并建集合、逐条校验，再初始化 GUI 和记录线程。 |
| 触发条件 | 历史会话量较大，或数据库在慢盘/网络盘。 |
| 影响范围 | 首屏与开始记录的时间随历史增长，瞬时内存至少线性增长。实际耗时和内存受数据量与 I/O 约束。 |
| 代码证据 | prepare_runtime_config 无 date_str 调用 inspect_data_quality。后者执行 SELECT ... FROM activity_sessions 并 fetchall，再逐条处理并留存异常明细。 |
| 修复建议 | 启动仅做必要的 schema、可访问性及近期范围探测。将全量检查保留为分页后台诊断，保存可重用的增量水位。 |
| 修复成本与回归风险 | 中，约 2–4 人日。中，需兼顾诊断时效和重入。 |
| 置信度与验证状态 | 高，静态确认复杂度和启动调用关系。启动性能预算及实测未验证。 |

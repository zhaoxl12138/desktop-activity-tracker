# 01 系统架构与模块审核

## 快照与分层

DayLens 1.5.5 是面向单个 Windows 用户的本地桌面应用。技术栈包括 Python（声明 3.10–3.14）、PySide6/Qt、Win32、pynput、pycaw/COM、psutil、SQLite WAL、YAML 及 JSON。PyInstaller 输出 Windows onedir，setuptools 提供 Python wheel 和 CLI；局域网手机接收与云端 AI 处理属于独立的信任边界。

| 层 | 职责及证据 |
| --- | --- |
| 入口与组装 | daylens.main 解析 CLI、转 GUI 或 watchdog，源码兼容包 desktop_activity_tracker 重新暴露 daylens 的包路径。见 src/daylens/main.py:56–91、src/desktop_activity_tracker/__init__.py:1–6。 |
| 系统采集与会话 | Win32 获取前台进程与窗口，输入/音频采集提供活动证据，SessionTracker 区分有效参与、空闲、被动和采样缺口，形成可保存的会话。见 src/daylens/window_detector.py、activity_detector.py、audio_detector.py、session_tracker.py 及 gui/worker.py。 |
| 持久化 | AppPaths 从 DB 路径派生报告、智能分类、手机归档、备份、日志和恢复文件。database.py 兼容门面委托 connection/settings/session/stats repositories。SQLite 存放会话、规则和设置，JSON 保存目标、分类和报告派生状态。见 src/daylens/app_paths.py:15–30、database.py:8–52。 |
| 业务 | classifier 与 category_registry 定义分类，分类纠错协调历史行与派生状态。dashboard、software_stats、trusted_metrics、daily_goal 等服务计算视图；reports_service 调度 exporter、report_v2 和 finalization。CLI 控制台统计另有 reporter 路径。 |
| 展示与任务调度 | MainWindow 管理导航、托盘和周期任务，页面/小部件显示数据或提交作业。后台业务含补报、定稿、备份、仪表盘历史加载、AI 和手机同步。见 src/daylens/gui/main_window.py:110–200，gui/background_task_queue.py:16–46。 |
| 集成与运维 | 手机接收/导入进入本地归档，云端证据服务调用外部 API，导出的 Markdown 可同步 Obsidian。项目脚本覆盖构建、快捷方式、清理、历史分类修复与 Obsidian 重整。 |

~~~mermaid
flowchart LR
  win["Windows 前台窗口、输入、音频"] --> track["分类与会话状态机"]
  track --> jobs["保存队列与会话恢复"]
  jobs --> db[("SQLite WAL")]
  db --> views["可信指标、仪表盘、目标、报告"]
  state[("分类、目标和报告 JSON")] --> views
  phone["手机接收与归档"] --> views
  views --> output["GUI、CLI、Markdown、CSV"]
  output --> vault["Obsidian"]
  db --> evidence["云端证据选择"]
  state --> evidence
  evidence --> ai["外部 AI 服务"]
  ai --> state
~~~

## 线程与生命周期

| 执行上下文 | 生命周期与风险边界 |
| --- | --- |
| Qt 主线程 | QApplication、GUI、托盘、周期和一次性 QTimer、退出协调。启动、就绪、关闭信号与记录能力需要分别断言。见 src/daylens/services/gui_bootstrap.py:122–198、gui/main_window.py:183–200。 |
| 记录线程 | RecordingWorker 是 QThread，生产采样、状态和纠错信号，维护持久化和恢复，属于持续运行的核心链路。CLI start 有单独的采样和退出逻辑。见 src/daylens/gui/worker.py:92–100、services/command_handlers.py:22–171。 |
| 后台作业 | BackgroundTaskQueue 用一个活动 QThread 串行执行排队任务，补报还有独立 worker。单队列降低一些冲突，但仍需跨记录线程、不同作业入口及独立进程验证一致性和退出。 |
| 进程与 I/O | GUI 单实例、同数据库录制互斥、watchdog 子进程和独立手机接收进程。SQLite WAL 允许读取与写入重叠；进程内 Python 锁的作用范围与数据库事务分开。见 services/instance_lock.py、services/watchdog_service.py、repositories/connection_repository.py:147–219。 |

## 耦合、重复与扩展点

- 对 131 个源码文件分析静态 import 图，包含函数内导入，忽略外部模块、动态加载和隐式包加载。检出三个强连通分量，分别有 6、8、4 个模块。记录到静态循环属于结构证据，导入崩溃需要另行验证。
- 六模块分量涵盖 database、classifier、会话/设置/统计 repository、classification_semantics。例子是 stats_repository.py:17 → classification_semantics.py:8 → classifier → database 门面 → stats_repository。版本常量与语义解析宜放入轻量契约层。
- 八模块分量涵盖 exporter、reports_service、report_sections、report_preview_service、report_freshness_service、report_v2_renderer、report_finalization、intelligence_report_schedule。reports_service.py:13 和 exporter.py:390–405 表明导出入口和报告服务初始化形成相互依赖，宜先界定报告模型、渲染、存储及调度职责。
- 四模块分量涵盖 classification_state_service、classification_decisions、intelligence_evidence、intelligence_state。状态 I/O 依赖智能模块实现原子写入，智能模块也依赖状态事务。见 classification_state_service.py:26–28、intelligence_state.py:12–34。
- 主要源码集中在 dashboard_widgets.py（3,455 行）、dashboard_service.py（2,754 行）、main_window.py（1,522 行）、session_tracker.py（1,476 行）、stats_repository.py（1,121 行）。行数用于确定审阅优先级，维护风险来自同一文件内的多项职责及共享契约。
- 迁移通过表与列探测、逐段调整及重建索引。SQLite 表结构、会话度量版本、规则版本和报告证据版本演进频率不同。升级和回滚应使用明确的兼容矩阵，覆盖数据库及同步的文件状态。见 repositories/connection_repository.py:265–421、services/classification_semantics.py:16–39。

## 专项覆盖索引

| 专项 | 本次核查落点 |
| --- | --- |
| 1 架构与模块、3 复杂度、4 耦合重复 | 入口、包边界、依赖环、大模块和双路径治理。参见本报告、02 和 06。 |
| 2 功能正确性、9 数据完整性 | 采集、状态转换、分类、历史口径、报表、手机及恢复。参见 02。 |
| 5 并发、6 异常恢复、7 资源管理 | 线程/进程、读写连接、锁、落盘、备份、退出和回滚。参见 02 和 05。 |
| 8 性能 | 主线程开销、查询、归档、记录与后台任务。参见 05。 |
| 10 安全隐私、11 供应链许可证 | 本地数据、Vault、云端、手机接收、打包输入、依赖治理。参见 03。 |
| 12 测试 | 用例断言、可执行子集、覆盖率与未验证链路。参见 04。 |
| 13 构建发布升级、14 文档 | wheel、onedir、安装/升级与 README、测试计划、报告规范。参见 02、04、08。 |
| 15 AI 生成代码相关风险 | 对遗留、规格与入口漂移、无法覆盖的失败分支按行为取证。快照缺少 Git 元数据，作者归属未验证。参见 02、06。 |

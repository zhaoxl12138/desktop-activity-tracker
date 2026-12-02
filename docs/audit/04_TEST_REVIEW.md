# 04 测试与覆盖率审核

## 已执行检查

| 检查 | 结果 | 解释 |
| --- | --- | --- |
| Python 语法与打包脚本语法 | 通过 | 通过 Python 3.12.14 在内存中编译 283 个 Python 文件与 DayLens.spec。对 131 个源码文件运行 3.10 语法特征解析，无语法错误。3.10 真实解释器和各版本依赖组合未验证。 |
| PowerShell 语法 | 通过 | 仅解析 fix_shortcut.ps1 与 organize_obsidian_reports.ps1，均为 0 个解析错误。 |
| 独立现有测试子集 | 16 通过，0 失败 | 直接执行测试函数，覆盖 test_repo_docs（5）、test_packaging_spec（1）、test_python_compatibility（1）、test_cli_parser（1）、test_console_encoding（2）、test_stage_d_measurement（3）、test_phone_usage（3）。每个需要 tmp_path 的测试使用独立合成临时目录。另有 1 个需要 monkeypatch 的手机用例未纳入直接调用，2 个候选测试模块因缺 PyYAML 未导入。 |
| 独立故障与行为诊断 | 确认 BLD-01、CORE-01/03/04/05/07 | 以替身注入候选无法确认安全退出，记录回滚动作。用合成时钟、前台、输入和内存 SQLite 检查时长、标题、短会话、分类来源及墙钟回拨。采集系统依赖由替身隔离，真实 Qt/Windows、CLI 负载和并发未验证。这些诊断不计入既有用例通过数。 |
| setuptools wheel | 通过 | 在输入快照副本下使用现有 setuptools 84.2.1 直接调用 build_wheel，生成 desktop_activity_tracker-1.5.5-py3-none-any.whl，检查 ZIP 清单和入口元数据。出现 license 表与 classifier 弃用警告。wheel 未安装。 |
| Windows onedir 构建 | 未验证 | 在临时副本执行 tools/build_release.py --stage-only，子进程因缺 PyInstaller 退出 1，未生成 EXE，也未进入 Qt 或凭据验证。 |
| 项目完整 pytest | 未验证 | 已有 Python 运行时无法启动 pytest。PySide6、PyYAML、psutil、pynput、pycaw、comtypes、pywin32 也不在该运行时。本次不安装依赖。 |
| 覆盖率、重复率、安全扫描 | 未验证 | 现有环境未找到 coverage.py、Ruff、Pyright、SonarQube scanner、Semgrep、pip-audit 或 Gitleaks 等工具。快照还缺少 Git 基线，无法界定新增代码。静态 import 图和代码审阅不产生这些工具的指标。 |

在本地构建与测试副本中使用源码、测试、脚本、示例配置和文档。真实数据库、配置、归档、存量发布目录、Windows 凭据和正在运行的进程均置于验证隔离范围外。现有缓存和历史评审记录仅用于定位线索。

## 测试设计评估

| 主题 | 有实质断言的用例证据 | 证据缺口 |
| --- | --- | --- |
| 会话与数据度量 | tests/test_session_tracker_policies.py:1301–1676 覆盖跨边界空闲、暂态区间重写、安全背压；tests/test_stage_d_measurement.py:12–39 断言单调时钟与墙钟倒拨。 | 长时 CLI 固定间隔、暂停连续落盘失败、恢复后再失败的组合需要端到端验证。 |
| DB 迁移与备份 | tests/test_database_migrations.py、test_backup_service.py、test_stage_a_reliability.py 涵盖旧结构、合成数据库、备份与多进程场景。 | Windows 发布包升级与回滚、旧版本样本矩阵、业务行与 JSON/恢复日志的共同检查点尚无本次通过证据。 |
| 云端与隐私 | tests/test_intelligence_client.py、test_intelligence_evidence.py、test_intelligence_budget.py 关注协议、证据和预算。 | test_ai_exclusion_removal.py:19–41 锁定旧应用排除设置的丢弃。应增加旧用户升级后授权连续性断言，并据此更新旧测试。 |
| 业务报表 | tests/test_report_atomic_writes.py:10–46 注入替换失败并校验文件原样；test_report_evidence_fingerprint.py:27–67 校验依据含分类来源。 | 生成、定稿、同步和跨入口并发的整体一致性需验证。仅用私有遗留帮助函数断言无法保护当前对外报告格式。 |
| GUI 与实际 Windows | tests/test_gui_smoke.py、test_gui_shutdown.py、test_day_activity_gui.py 和布局工具覆盖控件及流程。 | 缩放/DPI、锁屏/休眠、前台捕获、WASAPI、真实支撑库与安装包冒烟均未运行。 |
| 打包及发布 | tests/test_packaging_spec.py:9–17 断言 spec 文本。tests/test_build_release_script.py:70–102 使用目录替换和模拟流程验证正常回滚。 | P1 BLD-01 的候选退出失败分支未被该正常回滚用例覆盖。源码入口、干净系统启动、包内文件清单与失败后的持久数据也需断言。 |

共盘点 136 个测试 Python 文件，其中 132 个名称以 test_ 开头。AST 中有 1,195 个命名为 test_ 的函数或方法声明；参数化、导入和收集影响 pytest 的实际数量。docs/TEST_PLAN.md:404–438 含旧用例执行记录，当前发布门禁需绑定本次候选的构建标识及对应结果。

## 发布复测次序

1. 使用项目选定的 Windows 干净环境和锁定依赖运行完整 pytest、分支覆盖率和静态分析，保留环境清单及构建标识。
2. 以合成数据覆盖采样 → 会话 → 落盘 → 统计 → 报告 → 备份 → 升级/回滚，注入数据库锁、超时、磁盘错误、进程退出、休眠和旧版本输入。
3. 从隔离候选包验证 Qt/凭据冒烟，再验证记录器就绪、已暂停状态、便携版路径和历史数据恢复。外部 AI 用可控响应验证字段及授权，手机接收使用隔离设备。
4. 关联 Git 基线执行增量覆盖率和重复率分析，按 80% 和 3% 目标判定，完整覆盖率另作基线。

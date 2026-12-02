# 00 DayLens 全量代码审核总览

本文件保留整改前的审核基线，最新证据见 [整改复验](09_REMEDIATION_VERIFICATION.md)。

**审核日期 2026-12-01 · 版本 1.5.5 · 质量基线 60/100**

**发布结论为待验证，当前不具备发布条件。** 源码审查确认 5 项 P1，其中 SEC-01 为高危安全缺陷。Windows onedir 构建、完整核心回归、增量覆盖率、增量重复率及版本迁移仍缺发布证据。本次未发现 P0。

项目处于 **功能较完整的 Windows Beta 阶段**。已有模块分层、版本化度量、SQLite WAL、备份、看门狗和多类测试；云端授权连续性、数据一致性、升级恢复和发布验收还需要加固。成熟度是基于本快照的工程判断。

## 审核范围

- 输入为当前目录全量源码快照，版本来自 pyproject.toml。目录缺少 .git，无法绑定提交 SHA、识别新增代码、验证分支保护或追溯缺陷引入版本。
- 盘点 131 个应用源码 Python 文件（36,764 行）、136 个测试 Python 文件（33,546 行）、16 个工具/维护 Python 文件及两份 PowerShell 脚本。审查入口包含 GUI、CLI、手机集成、AI、备份恢复、安装升级与辅助工具。
- 对全量文件做静态盘点和语法检查，按 15 个专项沿关键入口审查高风险调用链，抽查测试断言以及 README、主要指南、示例配置和历史设计材料。各专项的深度及缺口见分报告。
- 排除依赖生成内容、缓存、存量 EXE 和历史安装/构建目录、真实配置值、数据库、日志、归档、备份和凭据。验证使用临时快照、合成样本或替身，未触及运行中的程序。
- 共登记 **26 项**，包括 P0 0 项、P1 5 项、P2 18 项、P3 3 项、P4 0 项。总数包含已确认缺陷和有独立证据的技术债务，验证缺口单独标注。

## 独立执行结果

| 检查 | 结果 |
| --- | --- |
| 语法检查 | 283 个 Python 文件、1 份 PyInstaller spec、2 份 PowerShell 脚本均通过对应解析/编译检查。 |
| 已有用例子集 | 16 个通过，覆盖 CLI 解析、编码、文档/打包结构、计时度量与部分手机归档。完整 pytest 未验证。 |
| 构建 | Python wheel 构建通过。Windows onedir 因隔离环境缺少 PyInstaller 未完成。 |
| 故障和性能 | 隔离注入确认候选无法安全退出时跳过回滚。合成采样和内存 SQLite 验证 5 项记录缺陷。SQLite 微基准确认历史哈希开销随规模上升，单日明细查询扫描全表。实际 Windows 操作时延未验证。 |

## 优先修复的 10 项

| 顺序 | 编号 | 等级 | 问题 |
| ---: | --- | :---: | --- |
| 1 | SEC-01 | P1 | 设置页自动执行来自可同步 Obsidian 资料库的外部脚本，缺少来源或完整性验证。 |
| 2 | SEC-02 | P1 | 旧版云端排除策略失效，同时保留此前启用的云功能。 |
| 3 | BLD-01 | P1 | 升级候选无法确认安全退出时，回滚跳过旧程序恢复。 |
| 4 | BIZ-01 | P1 | 分类纠错的 SQLite 提交与 JSON 规则写入分离，崩溃与补偿可使状态分叉。 |
| 5 | CORE-01 | P1 | CLI 采样按固定间隔计数，累积处理开销可使长会话被可信汇总排除。 |
| 6 | BLD-03 | P2 | 失败的升级备份可被当作最近有效快照，恢复副本可能缺数据。 |
| 7 | CORE-05 | P2 | 计数持久化可倒退已提交的人工或 AI 分类来源。 |
| 8 | CORE-02 | P2 | 暂停偏好无法保存时，下一次 GUI 启动可能恢复采集。 |
| 9 | BIZ-03 | P2 | 手动再生成报告可覆盖已编辑的同周期本地正文。 |
| 10 | SEC-03 | P2 | 构建收录整个运行配置目录，增加本机配置随发布包分发的风险。 |

## 待验证事项

- 干净 Windows onedir 构建、Qt 与凭据冒烟、录制就绪、睡眠与恢复、完整 pytest 和核心业务端到端回归。
- 从受支持旧版升级后的 DB 和文件状态一致性、停止和失败回滚、备份恢复、长期运行与资源峰值。
- 确定 Git 基线后，验证新增代码测试覆盖率 ≥80%、新增代码重复率 ≤3%。依赖实际漏洞、发布许可证及资产授权另需证据。
- 真实手机接收端、网络/云服务和本机访问权限未接入验证。当前报告中的相关问题基于源码证据。

## 审核文档

1. [架构与模块](01_ARCHITECTURE_REVIEW.md)
2. [缺陷清单](02_CODE_REVIEW.md)
3. [安全与隐私](03_SECURITY_REVIEW.md)
4. [测试与覆盖率](04_TEST_REVIEW.md)
5. [性能与资源管理](05_PERFORMANCE_REVIEW.md)
6. [技术债务](06_TECHNICAL_DEBT.md)
7. [整改及长期审核机制](07_REMEDIATION_PLAN.md)
8. [质量评分与门禁](08_QUALITY_SCORECARD.md)

本次交付为 9 份审核报告。项目级长期规范、整改、测试增补和环境变更留待人工确认。

## 参照规范

- 以设计、行为、复杂度、测试有效性与文档一致性组织源码审查。 [Google Engineering Practices](https://google.github.io/eng-practices/review/) · [Microsoft Engineering Fundamentals Playbook](https://microsoft.github.io/code-with-engineering-playbook/engineering-fundamentals-checklist/) · [GitLab Code Review Guidelines](https://docs.gitlab.com/development/code_review/)
- 以信任边界、数据最小化、依赖来源和发布取证组织安全审查。 [OWASP Secure Code Review](https://cheatsheetseries.owasp.org/cheatsheets/Secure_Code_Review_Cheat_Sheet.html) · [NIST SSDF SP 800-218](https://csrc.nist.gov/pubs/sp/800/218/final)
- 将新增代码覆盖率和重复率作为独立指标，需有增量定义与真实结果。 [SonarQube Quality Gates](https://docs.sonarsource.com/sonarqube-server/10.8/instance-administration/analysis-functions/quality-gates)

# DayLens 工程与审核标准

## 变更说明

每个变更记录需求、受影响的质量契约、边界与故障路径、测试命令、结果和回滚办法。如果没有直接匹配表内文件，检查调用者、配置、持久化状态、构建输入和公共入口，并说明判断依据。

## 设计与实现

- UI 调用服务，SQLite 访问集中在现有持久化边界。组装代码可装配 UI。跨层调用沿用稳定的职责边界。新增文件内及延迟导入都要检查模块环。
- 采样、持久化、报告与发布变更重点测试重试、进程退出、替换失败、并发编辑、旧数据和回滚。行覆盖率辅助判断，回归用例必须核对可观察业务结果。
- 审核 AI 变更时检查未配置凭据、超时、预算、隐私策略变更及本地降级。网络请求使用可控替身。记录脱敏后的证据、依赖来源与发布清单。
- 用固定合成输入测量性能。记录数据规模、Windows/Python/SQLite 版本及测量分布。历史技术债使用基线追踪，新增退化应在对应变更中处理。

## 审核职责

| 阶段 | 产物 |
| --- | --- |
| 开发 | 需求、契约影响、变更说明、测试证据 |
| 独立审核 | 证据定位、严重度、影响、未验证事项和门禁结论 |
| 整改 | 单独的修复变更、关联问题、复现用例或回归证据 |
| 复验 | 同一问题独立复验、复跑相关门禁、剩余风险和签收人 |

缺陷采用 P0–P4。P0 可能造成严重安全事件、永久数据丢失或系统不可用。P1 涉及核心业务或严重稳定性。P2 是局部缺陷与明显债务。P3 是轻微可维护性问题。P4 是改进建议。P0、P1 和新确认的高危漏洞阻断合并和发布。审核者用文件及行号、触发条件、影响范围、可复现证据与验证状态支撑结论。

## 参考规范

- 以代码健康持续改善和可观察行为作为审核依据。[Google Engineering Practices](https://google.github.io/eng-practices/review/reviewer/standard.html)
- 检查设计、可维护性、自动化证据和职责分工。[Microsoft Engineering Fundamentals Playbook](https://microsoft.github.io/code-with-engineering-playbook/code-reviews/), [GitLab Code Review Guidelines](https://docs.gitlab.com/development/code_review/)
- 检查隐私边界、凭据、信任边界、依赖和发布证据。[OWASP Code Review Guide](https://owasp.org/www-project-code-review-guide/), [NIST SSDF SP 800-218](https://csrc.nist.gov/pubs/sp/800/218/final)
- 将新增代码与历史债务分别衡量，并公开门禁阈值。[SonarQube Quality Gates](https://docs.sonarsource.com/sonarqube-server/quality-standards-administration/managing-quality-gates/introduction-to-quality-gates)

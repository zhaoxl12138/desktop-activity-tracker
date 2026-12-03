---
name: daylens-code-review
description: Independently review DayLens changes or reverify a remediation against its quality contracts, regression evidence, and release gate.
---

# DayLens 独立代码审核

家目录、用户数据和配置应与审核运行隔离。阅读项目根目录的 `STANDARD.md`、`CONTRACTS.md` 和 `QUALITY_GATE.md`，并确定审核提交与比较基准。

1. 确认角色是开发、独立审核、整改或复验。独立审核在单独会话中进行，按授权查看源码与执行检测。发现问题时先交付证据，整改交由后续授权的阶段。
2. 从改动入口追踪调用、状态转换和持久化边界。按契约核对采样时间、旧数据、隐私、报告原稿、安全退出和回滚。检查被移除或弱化的断言、缺少的错误分支以及本机专属场景。
3. 运行 `python tools/quality_check.py diff --base <target-ref>` 或全量审核的 `full`。复验时先验证触发路径与修复证据，再重复相关契约及门禁。用同一提交、隔离输入和对应工具版本比较证据。
4. 每项结论记录编号、严重程度、文件路径和行号、触发条件、影响范围、代码或测试证据及验证状态。区分已确认缺陷、既有债务、风险与建议。P0、P1、新确认高危项或强制检查未验证时，审核结果保留阻断。

输出基准 SHA 和候选 SHA、变更范围、受影响契约、缺陷与风险、测试和远端检查证据、未验证项及合并建议。使用 `通过`、`不通过` 或 `待验证`。候选更新后重新核对差异、检查和人工批准。AI 审核结论与自动化门禁均保留，任何一方的主观评分都无法覆盖失败或缺失的强制检查。

治理文件变更核对基准分支的 `CODEOWNERS` 和实际审批者，复验阈值、范围、工具锁和基线来源的改变。分支保护和远端演练按 [GitHub 分支治理](../../../docs/quality/v1.1/GITHUB_GOVERNANCE.md) 取证。

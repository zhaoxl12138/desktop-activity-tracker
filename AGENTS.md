# DayLens 工程规则

- 开发前阅读 [STANDARD.md](STANDARD.md) 和 [CONTRACTS.md](CONTRACTS.md)。变更说明写出受影响的契约编号、回归测试和运行证据。
- 提交前执行适用的 [质量门禁](QUALITY_GATE.md)。保留历史审核与基线。任何基线变更需要单独审核和可复现数据。
- 测试使用隔离配置、合成数据和本地替身。用户记录、运行配置、报告、密钥与备份留在本机。
- 发布使用 `tools/build_release.py` 的暂存、备份、安全退出和回滚流程。正式部署必须得到授权。
- 独立审核先取证，再给出结论。将整改和复验作为明确的后续阶段，采用 [仓库审核指引](.agents/skills/daylens-code-review/SKILL.md)。

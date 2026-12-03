# DayLens Quality Engineering V1.1 建设与验收报告

## V1.0 独立复核

基准提交为 `19c0e25f60b1ddf967921924e20c1e40e904ff9d`，Git 树为 `3f113569163eab4db46d535b3747ac5bdbadf643`。独立复跑使用干净检出并读取 Git 对象中的工厂配置。V1.0 工具重新计算了相同的 722 项输入指纹 `e3b64a4493aaa290d7e2be0ba4cda92dd7406f00548b373ccd893aeb21c0e077`。版本为 Windows x64 `10.0.19045`、Python 3.12.14、SQLite 3.53.1、pytest 9.2.0、coverage.py 7.18.0、Ruff 0.15.2、Radon 6.0.1 和 PySide6 Essentials 6.12.0。历史 [baseline.json](../baseline.json) 的 SHA-256 保持为 `9725a3d119ea227a86939aa62422597e48ed0b31e36b3fdfc462939f158456b6`。

独立审查发现一次 1,552 项用例报告通过后，Qt 原生进程在清理阶段异常退出，门禁正确阻断，退出码为 3。该次测量的可执行行和分支分母与原基线一致，命中分别少 1 行和 1 个分支。失败运行保留为证据，原有基线和 [历史审核](../../audit/) 保持原样。

| 编号 | 严重度 | 证据与影响 | V1.1 处理 |
| --- | --- | --- | --- |
| QE11-01 | P1 | 远端 `main` 无生效规则或工作流，普通 Git 写入流程缺乏强制质量检查。 | 准备 Windows 工作流、代码所有者清单和原生分支保护方案。远端生效需人工确认。 |
| QE11-02 | P1 | V1.0 的基线选择正确使用比较基准，但工作流、范围和阈值由候选自身提供。未保护治理路径时，修改检查实现会改变判定。见 V1.0 `tools/quality_check.py` 的 `copy_inputs`、`compare` 和 `read_baseline`。 | 标记治理路径、校验基线 Git 树和祖先关系，专项审核覆盖工作流、脚本、规则、依赖锁、测试配置与基线。 |
| QE11-03 | P1 | V1.0 测试运行器在同一解释器积累 Qt 对象。完整用例通过后仍可发生原生退出。见 V1.0 `tools/quality_test_runner.py:137` 和本次复跑记录。 | 全量检测先收集、再分进程执行。核对实际执行清单、每组退出码和覆盖数据，实际失败继续阻断。 |
| QE11-04 | P2 | V1.0 只比较跳过数量，删除契约编号、减少非契约测试或在改动代码中增加覆盖豁免可削弱证据。见 V1.0 `tools/quality_check.py:236` 与 `tools/quality_metrics.py:139`。 | 检测缺失契约、收集数量下降、新跳过、预期失败和改动行覆盖豁免。合法重命名和测试替代仍需独立核对证据。 |
| QE11-05 | P2 | V1.0 使用浮动 Python 3.12，质量轮子只固定版本。托管 Windows 的官方 Action 清单缺少基线 Python 3.12.14 Windows 包。 | 固定公开 Windows x64 3.12.14 运行时归档及摘要，同时校验发布与质量依赖的轮子哈希。 |

### 已登记的四条分层依赖

| 文件及位置 | 目标与依据 |
| --- | --- |
| `src/daylens/repositories/session_repository.py:35` | 导入 `daylens.services.classification_semantics`，仓储层依赖上层的分类语义。 |
| `src/daylens/repositories/stats_repository.py:18` | 导入 `daylens.services.classification_semantics`，同一仓储层规则的既有依赖。 |
| `src/daylens/services/reliability_smoke.py:9` | 导入 `daylens.gui.pages.live_monitor`，服务层依赖 GUI。 |
| `src/daylens/services/reliability_smoke.py:43` | 导入 `daylens.gui.pages.classification_management`，服务层函数内依赖 GUI。 |

四条规则键和行号均与原基线及独立复跑一致。应用代码、业务测试和用户运行目录未纳入 V1.1 修改范围。新增测试验证本阶段的质量工具。

## 本地复验

| 检测 | 结果 |
| --- | --- |
| `19c0e25` 分进程复测 | 1,552 项全部通过，10 个分组退出码均为 0。行覆盖率 83.8991%，分支覆盖率 71.6403%，重复率 0.655%。 |
| V1.1 候选增量门禁 | 1,555 项全部通过，10 个核心契约通过。行覆盖率 83.8946%，分支覆盖率 71.6242%，重复率 0.655%。0 门禁违规，0 项自动检查待验证。 |
| 最终待提交范围复跑 | 1,555 项全部通过，0 跳过。行覆盖率 83.8991%，分支覆盖率 71.6403%，重复率 0.655%。0 门禁违规，0 项自动检查待验证。 |
| 依赖与工作流 | 9 个质量轮子的哈希通过 pip 校验。25 个锁定发布及质量包没有匹配的 PyPI 公告。Windows 工作流 YAML、PowerShell 脚本语法和路径检查通过。 |
| 本地基线改动探针 | 隔离检出中仅改动基线文件空行。1,555 项测试通过，门禁只报告 `baseline_modified`，返回 1。探针结束后文件哈希恢复。 |

同一业务 SHA 的覆盖率变化随分进程执行出现。候选相对 V1.0 基线的行覆盖率下降 0.1358 个百分点，分支覆盖率下降 0.4673 个百分点，均在既有 0.50 个百分点门槛内。分支指标距离门槛较近。首次托管 Windows 实跑需记录同一候选的覆盖值及分组证据，发生阻断时继续核查原因。历史基线及阈值保持原样。

首次导入还固定了原基线 JSON 的摘要。暂存范围以 `19c0e25` 为父提交的 21 个文本文件为限，包括质量工程、文档和验证质量工具的测试。路径核对排除了用户数据库、运行配置和备份。运行时归档的名称、版本和 SHA-256 已与发布者元数据核对。本地下载超时，等待 GitHub Runner 核对归档内容及安装结果。[固定 Windows Python 归档](https://github.com/astral-sh/python-build-standalone/releases/tag/20260825)

## 交付与待验证

- [GitHub 分支治理](GITHUB_GOVERNANCE.md)说明启用顺序、必需检查、专项审核和审批条件。
- [远端验收记录](REMOTE_ACCEPTANCE.md)记录 Actions、独立故障分支、缺失检查和合格变更的验收安排。GitHub Actions 托管运行和分支保护尚未生效。
- 独立审核使用[项目审核流程](../../../.agents/skills/daylens-code-review/SKILL.md)。复验记录固定基准和候选 SHA，保留同行批准及实际门禁证据。

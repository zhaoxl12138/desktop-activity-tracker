# DayLens 持续质量工程

当前基线与 `docs/audit/` 的历史审核并存。使用 [质量门禁](../../QUALITY_GATE.md)、[质量契约](../../CONTRACTS.md) 和 [工程标准](../../STANDARD.md) 评估每个改动。

首次建立基线和故障注入的结果见 [质量工程建设报告](IMPLEMENTATION_REPORT.md)。

## 本地执行

使用 Windows x64、Python 3.12，在 Git 检出根目录创建独立环境。PowerShell 示例如下。

```powershell
python -m venv .venv
$py = '.\.venv\Scripts\python.exe'
& $py -m pip install --require-hashes --only-binary=:all: -r requirements-release-win312.txt
& $py -m pip install --require-hashes --only-binary=:all: -r requirements-quality-win312.txt
& $py -m pip install --no-deps --no-build-isolation -e .
& $py -m pip check
& $py tools/quality_check.py quick
& $py tools/quality_check.py diff --base origin/main --output artifacts/quality/diff.json
& $py tools/quality_check.py full --output artifacts/quality/full.json
& $py tools/quality_check.py release --output artifacts/quality/release.json
```

测试和基准在临时副本运行。测试进程采用空白用户目录、Qt offscreen、禁止外部 DNS 和出站 Python 套接字、限制 SQLite 数据库位置。Windows 凭据测试使用随机的诊断目标。Git 检出从提交对象读取工厂配置，运行目录中的 `config/config.yaml`、数据、个人报告、密钥和日志均排除。依赖公告检查通过 HTTPS 查询 PyPI 的已锁定包名与版本。

## 验收和维护

```powershell
& $py tools/verify_quality_gate.py --output artifacts/quality/acceptance.json
```

验收程序从本地已提交的质量体系创建临时 Git 检出，逐项注入失败后立即恢复，再执行干净的增量门禁。基线、历史审核及正式安装由维护流程保存。

- 每个变更维护受影响的契约与回归证据。更新源码或测试名称时核对选择器。
- 维护者定期查看扫描警告、复杂度和重复区域。清理债务后可以提交独立的基线更新申请，附上旧新报告、阈值差异、理由和独立复验。
- 使用 `full --measure --root <clean-checkout> --output artifacts/quality/candidate.json` 生成候选测量。审核后人工发布 `baseline.json`。记录原基线提交以便从 Git 追溯。CI 会拦截普通改动中的基线替换，批准更新由管理员单独合并并重新核对必需检查。
- 更新 Windows CI 镜像、Python、依赖或检测规则时，先比较同一业务提交在两套环境下的结果。候选跑通后再决定基线是否需要重新核定。

V1.1 的远端配置及验收证据见 [GitHub 分支治理](v1.1/GITHUB_GOVERNANCE.md) 和 [远程验收记录](v1.1/REMOTE_ACCEPTANCE.md)。

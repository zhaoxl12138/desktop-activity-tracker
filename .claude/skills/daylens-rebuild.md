---
name: daylens-rebuild
description: Verify or publish a DayLens candidate through the supported staging, graceful shutdown, backup, and rollback workflow.
---

# DayLens 构建与发布

所有正式发布统一使用仓库根目录的 `tools/build_release.py`。发布候选先使用 Windows x64 / Python 3.12 和 `requirements-release-win312.txt`，执行 `python tools/quality_check.py release`。独立执行 `python tools/build_release.py --stage-only` 仅用于暂存、包内容校验与冒烟。

获得正式部署授权并完成 [发布门禁](../../QUALITY_GATE.md) 后，运行 `python tools/build_release.py`。由脚本负责对运行实例发起安全退出、验证状态、创建备份、交换目录、启动并检查记录就绪。出现停止或备份失败时，保留当前实例和所有恢复材料，查明原因后重试受支持流程。

禁止强制结束记录进程、直接运行 PyInstaller 代替正式构建、删除或手工覆盖活动版本、复制个人配置到发布包，或绕开备份和回滚。恢复使用 `python tools/build_release.py --recover <previous-directory>`，并按脚本输出核对记录就绪和数据。

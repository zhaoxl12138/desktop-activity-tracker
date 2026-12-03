# DayLens GitHub 分支治理

远端 `zhaoxl12138/desktop-activity-tracker` 的默认分支是 `main`。初始检查显示 `main` 为 `19c0e25f60b1ddf967921924e20c1e40e904ff9d`，分支未受保护。公开 API 返回零条生效规则、零个仓库 Ruleset 和零个工作流。配置和结果以写入后重新读取为准。

## 启用顺序

1. 人工确认后提交独立的质量工程变更，推到 `quality/v1.1` 并打开 PR。保留 `19c0e25` 的 Git 历史和基线文件，审查所列治理路径和两个依赖锁。
2. 核对 `Windows quality gate` 的真实 PR 运行与 GitHub 状态来源。GitHub 注册必需检查时选取这个真实检查名并将来源限定为 GitHub Actions，避免不同工作流重用同名作业。治理 PR 由独立审核者对固定候选 SHA 给出结论。
3. 在保护变更获人工确认后，启用 `main` 的 Active 分支 Ruleset。若界面只能采用经典分支保护，落实同等控制并在验收记录写明差异。待治理 PR 进入主分支后确认默认分支上的 `CODEOWNERS` 生效。
4. 通过独立临时分支验证远端门禁。分支保护、审核批准和实际合并分别由授权人员执行。

## 建议设置

| 项目 | 目标 |
| --- | --- |
| 目标分支 | 仅默认分支 `main` |
| PR 合并 | 要求 PR、至少一次独立批准、撤销陈旧批准、最后一次可审查推送由其他人批准、要求解决对话 |
| 治理改动 | 要求代码所有者批准，范围由基准分支的 `.github/CODEOWNERS` 管理 |
| 必需检查 | `Windows quality gate`，来源为 GitHub Actions，严格要求与最新基准同步 |
| 直接更新 | 管理员同样受规则约束，绕过清单为空 |
| Git 历史 | 禁止强制推送和删除 `main` |

当前草案列仓库所有者 `@zhaoxl12138` 为治理路径代码所有者。GitHub 作者无法批准自己的 PR。如果治理 PR 由所有者创建，须先确认仓库已有其他独立、有写权限的候选审核者，并由人工决定治理文件中的所有者安排。本阶段不新增成员、权限或绕过人员。若找不到独立审核者，强制审批与合格合并的验收保持待验证。

经典必需检查可绑定 GitHub Actions 应用来源。治理文件由基准分支上的 CODEOWNERS 保护，覆盖新增工作流、工作流脚本、依赖、测试配置、基线和规则本身。个人仓库仍由管理员掌握规则管理权，管理员修改或停用规则须保留人工授权和审计证据。平台能力、规则可用性和代码所有者限制见官方说明。[Rulesets](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/about-rulesets) · [分支保护](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches) · [CODEOWNERS](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/about-code-owners)

## 生效证据

读取 `main` 的有效规则、检查名及来源、审批与过期规则、管理员适用性和强推设置。记录规则 ID 或配置链接、UTC 时间和 GitHub 返回结果。确认直接更新主分支通过规则被禁止时，优先使用规则详情及审核记录。故障分支始终采用 PR 方式，避免对主分支进行破坏性测试。

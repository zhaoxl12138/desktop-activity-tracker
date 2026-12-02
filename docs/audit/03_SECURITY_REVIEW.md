# DayLens 安全与隐私审核

审核对象为 2026-12-01 当前 Windows 工作区源码快照。结论来自静态调用链、配置结构和现有测试代码。Daylog 接收端、用户数据内容、实际凭据、系统 ACL、云服务和历史发布包均未进入本专项验证。

| 编号 | 等级 | 类型 | 模块 | 结论 |
| --- | --- | --- | --- | --- |
| SEC-01 | P1 | 安全缺陷 | 手机接收端管理 | 设置页从同步数据目录自动执行未经来源验证的外部 PowerShell |
| SEC-02 | P1 | 隐私兼容缺陷 | 云端分类与复盘 | 旧版排除策略失效，先前启用的云发送仍有效 |
| SEC-03 | P2 | 发布隐私缺陷 | Windows 打包 | 构建把工作区运行配置随产物收集 |
| SEC-04 | P2 | 隐私缺陷 | 智能分类近期上下文 | 近期标题预处理留下部分本应脱敏的路径内容 |
| SEC-05 | P2 | 技术债务 | 依赖与第三方资产 | 缺失受控发布依赖基线、物料清单及资产授权依据 |

SEC-01 和 SEC-02 阻断发布。前者的影响以当前 Windows 账户权限和部署策略为限，后者针对已有旧版排除策略且启用了云功能的用户。当前快照未确认 P0。外部接收端安全、依赖漏洞与产物许可合规仍待验证。

## 数据与信任边界

| 边界 | 进入或离开边界的数据 | 现有控制 |
| --- | --- | --- |
| Windows 前台窗口 → 本地 SQLite | 进程名、可执行文件路径、原始与归一化标题及会话时长 | 窗口采集与入库分离，写入使用绑定参数。原始标题和路径按业务要求在本地保留，应视为敏感活动数据。见 [window_detector.py](../../src/daylens/window_detector.py#L31)、[session_repository.py](../../src/daylens/repositories/session_repository.py#L7)。 |
| 智能分类与复盘 → DeepSeek | 应用名、脱敏标题、有限的近期上下文和汇总事实 | 智能增强默认关闭，发送前读取开关及排除策略，凭据使用 Windows Credential Manager。客户端固定 HTTPS 主机，限制载荷与响应大小，校验分类结果，并避免在错误中包含服务商响应正文。见 [intelligence_state.py](../../src/daylens/services/intelligence_state.py#L15)、[intelligence_credentials.py](../../src/daylens/services/intelligence_credentials.py#L16)、[intelligence_client.py](../../src/daylens/services/intelligence_client.py#L25)、[intelligence_report_service.py](../../src/daylens/services/intelligence_report_service.py#L97)。 |
| Daylog → DayLens | 手机日 Markdown 归档以及外部脚本返回的接收端状态 | 归档解析校验结构，设置页状态标签使用纯文本。接收端脚本执行的来源控制存在 SEC-01。见 [phone_usage.py](../../src/daylens/services/phone_usage.py#L40)、[phone_receiver_settings.py](../../src/daylens/gui/widgets/phone_receiver_settings.py#L44)。 |
| 本地活动、合成汇总 → 报告、Obsidian、备份 | 标题、统计、模型摘要、数据库、设置、分类与手机归档 | 原生 Markdown 字段转义，AI 摘要用动态长度代码围栏，CSV 文本单元格处理常见公式前缀。便携备份保留活动和派生数据，第二备份位置可跨磁盘或网络，接收位置的访问控制和保留周期与部署有关。见 [exporter.py](../../src/daylens/exporter.py#L256)、[report_v2_renderer.py](../../src/daylens/services/report_v2_renderer.py#L12)、[report_sections.py](../../src/daylens/services/report_sections.py#L40)、[backup_service.py](../../src/daylens/services/backup_service.py#L111)。 |

## 确认问题

### SEC-01 · P1 · 设置页执行来自 Obsidian 数据目录的脚本

- **所属模块与定位**：Windows 手机接收端管理。[main_window.py:699](../../src/daylens/gui/main_window.py#L699)、[settings.py:348](../../src/daylens/gui/pages/settings.py#L348)、[settings.py:463](../../src/daylens/gui/pages/settings.py#L463)、[phone_receiver_settings.py:97](../../src/daylens/gui/widgets/phone_receiver_settings.py#L97)、[phone_receiver_settings.py:127](../../src/daylens/gui/widgets/phone_receiver_settings.py#L127)、[phone_receiver.py:25](../../src/daylens/services/phone_receiver.py#L25)。
- **问题与触发条件**：Windows 上配置的 Obsidian 路径能解析出归档位置、后台队列可用，且该资料库中存在接收端管理脚本时，打开设置页或正常保存设置即可触发 `Status` 执行。脚本来自外部数据目录，应用未验证签名、固定版本、已批准的完整性或写入权限。
- **影响范围**：能更改该资料库脚本的一方可影响 DayLens 下次执行的脚本内容。影响限于启用该集成的 Windows 用户，以及脚本在相应账户和系统策略下可访问的桌面活动、文件及凭据。未验证任何实际篡改，也未确认提权或互联网可达性。
- **代码证据**：`activate()` 调用 `refresh()`，后者提交 `Status`。`_show_config()` 由现有归档位置向上定位脚本，`_update_actions()` 只判断 `is_file()`。`manage_receiver()` 用 `-ExecutionPolicy RemoteSigned` 执行该路径。Microsoft 说明该策略允许符合条件的未签名本地脚本，无法鉴别本应用信任的 Daylog 发布者。[PowerShell 执行策略](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.core/about/about_execution_policies?view=powershell-5.1)
- **修复建议**：将状态读取改为受限状态接口或纯数据文件。对显式启动使用独立于笔记目录的可信安装位置，验证固定发布者或发行清单中的内容身份。分离 Obsidian 输出与接收端管理授权。
- **修复成本**：中至高，涉及 DayLens 与 Daylog 的集成契约及部署文档。
- **回归风险**：中，现有接收端启动、状态显示和旧资料库配置需要兼容验证。
- **结论置信度**：高。**验证状态**：静态确认调用链与信任边界，实际 Windows 组策略及 Daylog 集成未验证。

### SEC-02 · P1 · 老版本云排除项失效后仍沿用云功能开关

- **所属模块与定位**：智能设置迁移、云端分类与日报复盘。[intelligence_state.py:37](../../src/daylens/services/intelligence_state.py#L37)、[intelligence_state.py:60](../../src/daylens/services/intelligence_state.py#L60)、[intelligence_scheduler.py:73](../../src/daylens/services/intelligence_scheduler.py#L73)、[intelligence_report_service.py:26](../../src/daylens/services/intelligence_report_service.py#L26)、[test_ai_exclusion_removal.py:19](../../tests/test_ai_exclusion_removal.py#L19)、[DeepSeek 指南:15](../deepseek-budget-user-guide.md#L15)。
- **问题与触发条件**：已有 AI 功能开关为开启、仍保留旧字段 `excluded_apps` 或 `excluded_words`、已配置凭据并满足请求条件的安装，在升级后会失去旧排除保护。前者未迁移到 `cloud_excluded_apps`，后者没有等价运行策略。保存设置会清除旧字段。指南仍承诺应用与关键词排除生效。
- **影响范围**：旧规则本来保护的应用或标题可能进入云分类或日报的出站证据。通用格式脱敏仍然执行，但无法替代用户设置的业务名称或关键词过滤。全新安装的默认关闭策略仍有效。
- **代码证据**：`load_settings()` 保留 `enabled` 和分类、复盘开关，专门读取 `cloud_excluded_apps`，跳过两个旧字段。`title_context()` 和出站过滤依赖新字段。旧字段被删除后仍启用的行为有回归测试固化。另有测试覆盖新字段生效，两者验证的是不同版本的策略。
- **修复建议**：加入显式版本迁移并保留旧策略效力。无法等价迁移的关键词应阻止云请求直至用户完成复核，同时保留本地记录。将旧样本配置加入升级回归，并对所有出站调用使用离线传输替身验证排除字段。
- **修复成本**：中，涉及设置迁移、策略共享、摘要续传和旧用户交互。
- **回归风险**：中至高，迁移错误会造成漏拦截，过度拦截会中断现有云分析。
- **结论置信度**：高。**验证状态**：静态确认与现有断言交叉核对，未读取真实设置，也未发送数据。

### SEC-03 · P2 · 构建把工作区运行配置随发布目录收集

- **所属模块与定位**：PyInstaller 发布配置。[DayLens.spec:16](../../DayLens.spec#L16)、[DayLens.spec:46](../../DayLens.spec#L46)、[runtime.py:40](../../src/daylens/runtime.py#L40)、[tools/build_release.py:223](../../tools/build_release.py#L223)、[tests/test_packaging_spec.py:9](../../tests/test_packaging_spec.py#L9)。
- **问题与触发条件**：工作区同时有示例配置与运行所读的 `config/config.yaml`。构建收集整个配置目录，再复制 `dist` 到预发布目录。开发机运行配置或同目录附加文件会随待分发的目录被收集。
- **影响范围**：对外分发时，配置中实际保存的本地路径、环境设置或自定义规则可能泄露，也可能以默认输入影响接收方运行。只核对了本地文件名和构建规则，未打开实际配置内容，未确认存在密钥或对外分发事件。
- **代码证据**：`Analysis(... datas=[('config', 'config'), ('assets', 'assets')])` 后 `COLLECT` 使用 `a.datas`。官方规范确认以目录作为源会把目录内容收集进产物。现有打包规范测试只检查 onedir 结构的源码标记。[PyInstaller Spec 文档](https://pyinstaller.org/en/stable/spec-files.html#adding-data-files)
- **修复建议**：只收集经过审查的默认配置，运行时从发布模板初始化可写用户配置。构建验收增加产物文件白名单，保护现有便携安装和旧版本合法自定义配置。
- **修复成本**：低至中。
- **回归风险**：中，涉及首次启动、缺失默认配置以及项目根路径识别。
- **结论置信度**：高。**验证状态**：静态确认收集行为与源文件存在，未检查历史包内配置内容。

### SEC-04 · P2 · 近期标题脱敏遗漏含空格路径的后半段

- **所属模块与定位**：智能分类与本地 AI 证据。[intelligence_evidence.py:24](../../src/daylens/services/intelligence_evidence.py#L24)、[intelligence_scheduler.py:92](../../src/daylens/services/intelligence_scheduler.py#L92)、[intelligence_scheduler.py:271](../../src/daylens/services/intelligence_scheduler.py#L271)、[intelligence_scheduler.py:315](../../src/daylens/services/intelligence_scheduler.py#L315)、[intelligence_privacy.py:23](../../src/daylens/services/intelligence_privacy.py#L23)、[intelligence_state.py:88](../../src/daylens/services/intelligence_state.py#L88)。
- **问题与触发条件**：近期上下文在同应用、十分钟窗口内附加到云分类请求。记录近期上下文时先以共享过滤器作通过判断，再调用另一套较弱的路径脱敏函数，后者在首个空白字符处停止匹配 Windows 盘符路径。
- **影响范围**：云分类已开启，且符合近期上下文条件时，含空格的 Windows 路径可能留下目录或文件名片段并进入请求。本地复用较弱脱敏函数的证据同样值得按该边界验收。
- **代码证据**：`_record_recent()` 丢弃 `title_context()` 的返回文本，再以 `redact_title()` 写入近期上下文。后者的盘符路径表达式匹配非空白字符。再次出站过滤只能看到残留文本，已被换掉的路径前缀无法恢复。现有近期标题测试覆盖 URL、邮箱和应用范围，当前标题的路径测试使用直接传参，绕开上述预处理。[近期上下文测试](../../tests/test_intelligence_scheduler.py#L178)、[当前标题路径测试](../../tests/test_optimization_regressions.py#L106)
- **修复建议**：对需要持久化或共享的标题使用相同、幂等的脱敏规则。可在近期上下文直接保留共享过滤器返回的规范文本，为盘符路径、UNC、含空格路径和截断边界增加离线断言。
- **修复成本**：低至中。
- **回归风险**：中，标题脱敏变化可能影响近期证据命中和旧模式匹配。
- **结论置信度**：高。**验证状态**：静态确认输入到出站载荷的链路，未发请求。

### SEC-05 · P2 · 发布依赖和第三方资源缺少可审计基线

- **所属模块与定位**：第三方依赖、构建和资源。[requirements.txt:1](../../requirements.txt#L1)、[pyproject.toml:28](../../pyproject.toml#L28)、[tools/build_release.py:245](../../tools/build_release.py#L245)、[DayLens.spec:16](../../DayLens.spec#L16)、[tools/download_icons.py:228](../../tools/download_icons.py#L228)、[tools/extract_icons.py:67](../../tools/extract_icons.py#L67)。
- **问题与触发条件**：项目依赖声明使用最低版本，两个声明入口的依赖列表不同，构建脚本使用当前解释器环境中的 PyInstaller。源码快照未见发布锁文件、产物 SBOM 或第三方资产清单。图标工具从可变 `main` 分支下载文件或从已安装程序提取，产物收集整个 `assets`。
- **影响范围**：在不同构建环境重新求解时可能产生不同版本或许可证组合。缺少版本与来源记录使依赖漏洞覆盖、许可义务和资产授权难以对具体发布版核验。仓库中的 MIT 元数据属于应用本身、不能作为 Qt 或第三方图标的授权证据。
- **代码证据**：`requirements.txt` 额外列出 `pandas`，`pyproject.toml` 未列出，两处缺少传递依赖及哈希约束。`build_release()` 以 `sys.executable -m PyInstaller` 构建，产物校验聚焦文件存在、Windows DLL 污染及运行冒烟。PySide6 的许可取决于发行版、实际模块与使用条款。已确认依赖治理证据缺口，实际许可证冲突未验证。[Qt for Python 发行版本与许可](https://doc.qt.io/qtforpython-6/commercial/index.html)、[Qt Licensing](https://doc.qt.io/qt-6/licensing.html)
- **修复建议**：确立单一依赖来源及验证过的 Windows 发布环境，锁定解析版本与哈希，记录 Python、PyInstaller 和传递包版本，随发布生成 SBOM 和适用通知。为每个发布资源记录来源、固定版本和再分发许可，对无法确认授权的资源另行处理。
- **修复成本**：中，资产授权盘点可能需要额外时间。
- **回归风险**：低至中，统一声明和固定依赖后需要验证 Qt、音频及 pywin32 打包兼容性。
- **结论置信度**：高（基线缺口）。**验证状态**：静态确认，实际发布产物依赖漏洞、许可义务履行和图标再分发授权未验证。

## 未验证事项

- **Daylog 接收端**：HTTP/TLS、监听范围、配对密钥生成与文件 ACL、请求重放、请求体上限、输入鉴权与轮换均属外部组件。DayLens 源码仅能确认预期请求头、配对文件位置及外部程序调用，实际部署的网络控制需要核查 Daylog 当前版本。[接收端设置](../../src/daylens/gui/widgets/phone_receiver_settings.py#L59)、[部署说明](../iphone-screen-time-deployment.md#L3)
- **本机和外部目的地**：未读真实 SQLite、历史明文报告、备份、日志、设置内容或 Windows 凭据。操作系统 ACL、静态加密、网络备份、Obsidian 同步权限、留存策略及隐私合规均未验证。记录会包含工作内容线索，交付资产验收应使用合成数据。
- **第三方漏洞和许可证**：未运行依赖漏洞、密钥扫描或许可证扫描，不据此给出 CVE、密钥泄露或授权合规结论。可按候选发布产物收集的包版本做专项核验，并补充含 Git 历史的密钥检查。
- **报告展示**：报告预览组件实现目录约束、资源阻断和外部链接确认。当前报告中心正常入口使用系统关联程序打开 Markdown，外部阅读器的渲染、资源策略由其自身决定。[预览服务](../../src/daylens/services/report_preview_service.py#L33)、[预览控件](../../src/daylens/gui/widgets/report_preview.py#L37)、[系统打开入口](../../src/daylens/services/reports_service.py#L292)
- **模型输出**：分类键、证据 ID、长度、类型和部分数字限制具有代码控制。分类结果可影响未来自动归类，摘要中缺乏语义依据的判断仍需单独测量。未调用服务商、未对真实凭据或企业活动记录做实测。[分类校验](../../src/daylens/services/intelligence_client.py#L147)、[摘要校验](../../src/daylens/services/intelligence_reviews.py#L145)

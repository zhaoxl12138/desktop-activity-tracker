# iPhone 屏幕使用时间

DayLens 可以读取 Daylog 导出的 iPhone 屏幕使用时间。在 Daylog 配好接收端后，将 DayLens 设置里的 Obsidian 输出路径指向该库。手机归档应位于库内的 `时间追踪/手机屏幕使用时间/YYYY/YYYY-MM/YYYY-MM-DD.md`。

在「设置中心 → Windows 手机接收端」可查看本机默认端口（8765）的运行状态并复制 iPhone 发送地址。手机使用时间页也提供直达入口。

请从你信任的 Daylog 发布渠道安装和启动接收端。Daylog 的部署指南包含配对、端口和开机启动设置。完成部署后，在 DayLens 刷新状态，并将地址填入 iPhone 快捷指令。使用自定义端口时，以接收端显示的地址为准。

可在 Windows 任务计划程序的根目录注册名为 DayLens Daylog iPhone Receiver 的任务，允许当前账户按需运行。任务的程序及脚本应安装在受信任的本机目录，Daylog 资料库仅作为归档目标。注册后可在设置页点击「启动已注册接收端」。打开设置页或刷新状态只读取本机接收状态。

## 每天 23:58 发送当天记录

iPhone 每天 23:58 立即运行「发送屏幕时间」，读取「今天」的 App 使用时长。JSON 的 `date` 使用当前日期，格式为 `yyyy-MM-dd`。`text` 使用合并后的 App 列表，每个 App 保留自己的时长。可选字段 `coverage` 填 `snapshot`。

## DayLens 本地副本

Windows 接收端把快照写入 Daylog。DayLens 启动和小时日报刷新时会补查，次日 00:05 起检查昨晚的档案，数据晚到时每 5 分钟重试。点「数据统计 → 手机使用时间 → 刷新」可立即请求同步。

同步沿用设置中的 Obsidian 输出路径来定位 Daylog，并按日期复制 Markdown 到 DayLens 数据库旁的 `iphone-screen-time/YYYY/YYYY-MM/`。榜单始终读取本地副本。Daylog 暂时不可访问时，已复制的日期仍可查看。换电脑时，把这个目录和 DayLens 的数据库一起迁移即可保留历史榜单。

单日可查看任意已有可读记录的日期。近 7 天和近 30 天包含今天，统计范围内每个可读日期文件各计一次，并显示实际参与统计的天数。每个 App 单独累计。配对密钥通过私有文件迁移，轮换方式见 Daylog 部署说明。

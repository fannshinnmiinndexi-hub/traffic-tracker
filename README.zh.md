# TrafficTracker

[English](README.md) | 中文

<p>
  <a href="https://github.com/fannshinnmiinndexi-hub/traffic-tracker/releases/latest"><img alt="版本 1.1" src="https://img.shields.io/badge/version-1.1-d97757?style=flat-square"></a>
  <img alt="Windows 10 和 11 x64，免安装" src="https://img.shields.io/badge/Windows-10%20%7C%2011%20x64%2C%20portable-3b82c4?style=flat-square">
  <img alt="数据只在本地，无遥测" src="https://img.shields.io/badge/data-local%20only%2C%20no%20telemetry-3a9f6b?style=flat-square">
  <img alt="33 项测试" src="https://img.shields.io/badge/tests-33%20passing-3a9f6b?style=flat-square">
  <a href="LICENSE"><img alt="MIT 许可" src="https://img.shields.io/badge/license-MIT-7a7870?style=flat-square"></a>
</p>

免安装、数据留在本地的 Windows 网络流量统计工具，面向 Windows 10/11 x64。查看每个应用、每个网站今天或最近 30 天用了多少流量，任何数据都不会离开你的电脑。

<img alt="总览页：下载和上传速度、今日已用流量、被追踪的应用、流量历史图，以及用量最多的应用" src="docs/images/overview.png">

<table>
<tr><td><img alt="网站页：经由 Clash Verge 统计的每个网站的流量，以及路由和用量最多的应用" src="docs/images/sites.png"></td><td><img alt="单个应用的详情：它一天内的流量，以及远程地址、端口和协议" src="docs/images/app-detail.png"></td></tr>
<tr><td align="center">网站（经由 Clash Verge）</td><td align="center">单个应用详情</td></tr>
</table>

截图使用虚构的示例数据（示例应用、`.example` 网站和文档专用地址段），不是真实电脑的流量。

## 运行

从[最新版本](https://github.com/fannshinnmiinndexi-hub/traffic-tracker/releases/latest)下载 `TrafficTracker-v1.1.exe` 并打开；或者用 `tools\build.py` 自己构建到 `dist\`（每次构建的文件名都带版本号；同一个数据文件夹只允许运行一个实例，请先退出正在运行的旧版本）。不需要 Python、.NET、驱动或安装程序。可执行文件自带独立的 Python/Tk 运行环境，运行时解压到临时文件夹。

程序接受 `--tray` 参数，以隐藏窗口、只留通知区域图标的方式采集数据。单文件 IExpress 可执行文件需要它的启动包装：`"C:\path\to\TrafficTracker-v1.1.exe" /Q "/C:TrackerRuntime.exe boot.py --tray"`。IExpress 不接受直接写 `TrafficTracker.exe --tray`。如果无法创建托盘图标，窗口会保持可见。对同一个数据文件夹再次启动时会静默退出，绝不会再开一个采集器或 ETW 会话。要打开正在运行的窗口，点托盘图标即可。

网卡监测以普通用户身份即可运行。要按应用采集 TCP/UDP 流量，请点击 **Enable app tracking**，或右键可执行文件选择**以管理员身份运行**。Windows 会弹出常规的管理员确认对话框。程序不安装任何服务或开机任务。

程序一打开就开始采集。首次运行之前的历史数据无法找回。默认情况下关闭窗口后仍在托盘中采集。点托盘图标重新打开；用 **Settings → Exit TrafficTracker** 或 Ctrl+Q 完全退出。

## 统计功能

- 总上传/下载速度，每秒采样一次。
- 每个观测到的网卡的上传/下载字节数，持久保存。
- 实时（最近 60 秒）、最近一小时、今天、昨天、最近 7 天和最近 30 天。
- 按可执行文件归组应用，尽量显示应用图标和路径，显示占比，支持按数值排序和搜索。
- 每个应用的历史图表、各个进程身份、远程 IPv4/IPv6 端点、端口以及 TCP/UDP 分项。
- 自动选择默认路由所在网卡，也可以自选一个或多个网卡。
- CSV 导出（Ctrl+E）、暂停采集、可选的公网 IP 过滤、7–365 天可调的保留期、诊断信息和滚动的本地日志。

## 网站（经由 Clash Verge）

**Sites** 页按网站显示流量（例如 youtube.com，以及它的各个主机、应用和路由），时间段与上面相同。它每秒一次通过 Clash Verge 核心（mihomo）的本地控制管道 `\\.\pipe\verge-mihomo` 读取数据；不需要改任何 Clash Verge 设置，也不需要管理员权限。在 TUN 模式下，所有应用的流量都经过 Clash；只开系统代理时，不走代理的应用就看不到。代理链中 Clash 自己的中转跳（"Inner" 连接）不计入，因为它们重复计算了经由它们路由的网站的字节。连接关闭前一刻传输的字节，从 Clash 的总计中取出，分给刚关闭的连接；如果没有这样的连接，就显示为 `(short connections)`。网站历史从 1.1 版开始记录。网站总量和应用总量测量的是不同层次，请不要相加。如果 Clash Verge 没有运行，页面会提示，等它启动后自动恢复追踪。

## 测量边界

网卡卡片测量的是 Windows 接口计数器。应用行测量的是 **所有接口**上 ETW 的 TCP/UDP 收发字节操作，与网卡选择无关。这两种来源测量的是不同的网络层次，不能相加，也不应指望它们一致。ICMP 和链路层开销不归到应用。重传/复制事件不计入应用统计。

VPN、代理和本地隧道可能把加密流量归到隧道程序名下，并隐藏最终目的地。把隧道网卡和物理网卡合在一起统计，可能重复计算同一份流量。自动选择使用当前的 IPv4 默认路由；只用 IPv6 的用户请明确选择一个网卡。比较历史数据时，如果默认路由变过，请选择一个具体的网卡。

在 Applications 页，目的地是远程 IP、端口和传输协议，而不是网站名或网址（网站见 Sites 页）。不做反向 DNS 解析，也不抓取数据包内容。应用流量默认不含回环地址。「只看公网」过滤只影响之后的应用采集，不改变网卡总量和已记录的历史。

历史按分钟存储；「最近一小时」从那一分钟的开头算起。今天/昨天按 Windows 本地日历计算。没有观测到的图表区间留空。暂停采集、睡眠、调整时钟以及程序关闭期间都会留下空缺。ETW 丢失、解码错误和目的地溢出会在诊断信息中显示。无法识别或已退出的进程会明确标为未识别，而不会归给之后使用同一 PID 的新进程。

## 数据

这个版本带有 `dist\portable.flag`，所以数据保存在可执行文件旁边的 `dist\TrafficTracker-data` 中：

- `traffic.sqlite3`：WAL 模式的 SQLite 历史数据。
- `settings.json`：本地偏好设置。
- `TrafficTracker.log`：滚动的诊断日志。

没有 `portable.flag` 时，改用 `%LOCALAPPDATA%\TrafficTracker`。数据位置由可执行文件的路径决定，即使从 `C:\Windows\System32` 启动也一样。请把可执行文件放在可写入的文件夹里。构建不会动 `portable.flag` 和 `TrafficTracker-data`。备份或移动整个数据文件夹前，请先退出程序。程序不做任何网络上传或遥测。`%LOCALAPPDATA%\TrafficTracker` 中已有的历史不会自动迁移。

## 登录 Windows 时启动

选择其中一种方式。TrafficTracker 不会自己创建开机启动项。

**启动文件夹快捷方式（只统计网卡总量）：**按 Win+R，输入 `shell:startup`，在里面新建一个快捷方式。把**目标**设为 `"C:\path\to\TrafficTracker-v1.1.exe" /Q "/C:TrackerRuntime.exe boot.py --tray"`。注销再登录，检查托盘。这种普通用户启动方式不会请求管理员权限；应用追踪处于关闭状态，界面会说明网卡总量仍在统计。

**任务计划程序（应用追踪）：**打开任务计划程序 → **创建任务**。在**常规**中命名为 `TrafficTracker`，选择**只在用户登录时运行**，并勾选**使用最高权限运行**。在**触发器**中为你的账号添加**登录时**。在**操作**中选择**启动程序**。在**程序或脚本**中填 `TrafficTracker-v1.1.exe` 的完整路径，在**添加参数**中填 `/Q "/C:TrackerRuntime.exe boot.py --tray"`。保存任务。下次登录时它会以提升的权限启动，不弹 UAC 提示，并开启应用追踪。创建任务时 Windows 可能会要求输入凭据。两种方式只用其一，以免重复启动。

## 只读 JSON 报告

装好 Python 3.12 后，在本项目中运行 `python tools\report.py`，或 `python tools\report.py --data-dir "C:\path\to\TrafficTracker-data" --days 14`。`--data-dir` 默认是本项目 `dist` 旁边的免安装数据文件夹；`--days` 增加一个按日历天数计算的时间段（1–365）。脚本以 SQLite `mode=ro` 打开 `traffic.sqlite3`，即使 TrafficTracker 正在以 WAL 模式写入也可以。它把 JSON 输出到标准输出，不对数据库做任何修改。

报告包括每个网卡以及**当前** IPv4 默认路由网卡在今天、昨天、最近 7 天、最近 30 天和指定天数内的上传、下载和总字节数。还包括今天和最近 7 天用量前 15 的应用，以及存储的时间跨度。如果该时间段内默认路由变过，这一列反映的是**现在**的默认网卡；需要稳定的历史数据，请选择一个具体的网卡。应用总量覆盖所有接口，遵循上面的测量边界。

## 构建和验证

离线构建使用 Python 3.12 x64、psutil 7.2.2 以及 Windows 自带的 IExpress/MakeCab。Pillow 只用于开发时的图标和截图辅助脚本，不随程序发布。

```powershell
python -m unittest discover -s tests -v
python src\main.py --data-dir build\smoke --headless-seconds 4 --report build\smoke.json
python src\main.py --data-dir build\ui --ui-test build\ui.json
python tools\build.py
```

`dist\build-manifest.json` 记录可执行文件的大小和 SHA-256。运行时的许可声明在 `THIRD_PARTY_NOTICES.txt` 中。实际验证情况和尚存的平台限制见 `VALIDATION.md`（英文）。

实现：`src/etw.py` 管理一个独占的实时 ETW 会话，解码负载中的 PID 以及 TCP/UDP IPv4/IPv6 事件前缀；`collector.py` 采样网卡计数器并写入按分钟汇总的数据；`model.py` 负责 SQLite 持久化和查询；`ui.py` 绘制桌面界面；`winhelpers.py` 对接 Windows 托盘、图标和权限提升。采集和数据库写入在工作线程上运行。待处理端点和实时图表占用的内存有上限。

微软 API 参考：

- https://learn.microsoft.com/en-us/windows/win32/api/evntrace/ns-evntrace-event_trace_logfilew
- https://learn.microsoft.com/en-us/windows/win32/api/evntrace/nf-evntrace-opentracew
- https://learn.microsoft.com/en-us/windows/win32/etw/tcpip
- https://learn.microsoft.com/en-us/windows/win32/etw/udpip

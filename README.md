# LAN Print & Scan

[English quick start](docs/quick-start-en.md)

**给不能直接连局域网的老式 USB 打印机加一个网络打印入口。** 打印机不需要 Wi‑Fi 或网口，只用 USB 连到 Linux 小板；小板和电脑在同一局域网，电脑通过 CUPS 的 IPP 队列打印。即使路由器断开公网，驱动准备好以后仍可打印。支持 SANE 的扫描仪或一体机也可以在板卡上扫描。Python 工具默认只预览；加 `--apply` 才新建打印队列。

> **作者实测：** 作者本人已在 Orange Pi Zero 2W（Ubuntu 22.04）上，用 CUPS 和 USB 连接的 HP LaserJet Pro MFP M126a 跑通了 **Windows 同局域网无公网打印**。这是原先的真机部署记录，不代表这个安装器已在该板复跑；首版安装器使用合成设备做自动测试，实体扫描尚未验证。

## 能用在哪

- **板卡系统**：Python 3.10+ 的 Linux，且系统能运行 CUPS／SANE。Debian、Ubuntu、Armbian 的 apt＋systemd 环境可以用附带的系统依赖安装脚本；其他发行版需按自己系统安装组件。仅能运行 MicroPython 或没有这些系统组件的板卡不适用。
- **打印（主线是老式 USB 设备）**：CUPS 可见的 USB 设备＋已安装且可匹配的驱动，或用户指定的 IPP Everywhere 端点。驱动缺失、匹配不唯一、多台设备未指定时，工具停止而不是猜。部分老设备需要厂商驱动；新版本 CUPS 对传统驱动的支持可能变化。
- **扫描**：需要 SANE 后端能识别设备。支持本机单页 PNG，其他电脑可通过已配置好的 SSH 触发并下载文件；**不**提供 Windows 原生扫描设备发现、不开放扫描 Web 服务，也不替你启用 SSH。多功能一体机的打印和扫描是两项独立验收。
- **离线**：依赖和驱动**准备好以后**，打印与扫描不需要互联网。第一次安装软件可能需要联网或已有的离线软件源；脚本不重配 Wi‑Fi、不替你改网关或防火墙。

```mermaid
flowchart LR
    PC["Windows / 其他电脑"] <-->|同一可信局域网| R["路由器｜无需连接公网"]
    R <-->|Wi-Fi / Ethernet| B["Linux 小板｜CUPS + SANE"]
    B <-->|USB| D["打印机 / 扫描仪 / 多功能一体机"]
```

## 1. 一条命令预览或配置

在板卡上下载或拷贝本仓库，进入目录。**先检查**：

```bash
python3 lan_print_scan.py probe
python3 lan_print_scan.py setup
```

仅在 Debian/Ubuntu/Armbian 类系统、接受安装依赖并启动 CUPS 的情况下，可以一次完成。先插上打印机，再执行：

```bash
sudo bash bootstrap.sh --install-deps --apply --share-lan
```

HP 传统 USB 机型可在 `--install-deps` 后加 `--hp` 安装 hpcups／hpaio 软件包；不自动安装 HP 专有插件。已装好 CUPS 和 SANE 可以直接：

```bash
sudo python3 lan_print_scan.py setup --apply --share-lan
```

- `--share-lan` 明确开启 CUPS 的同网段共享，**也可能让服务器中原先已标为共享的队列可被发现**。只在可信网络使用，不做路由器端口转发。不要在生产打印服务器上与其他管理者同时配置。省略此参数时只创建不共享的本机队列。
- 默认名称 `lan-printer`，可指定 `--queue office-printer`。已有同名／同设备队列不会被覆盖或重设；其驱动和共享仍以原设置为准。每次改动只创建一条新队列，不自动打测试页。
- 有多台 USB 打印机时先运行 `probe`，再加 `--printer 2`。USB 驱动未能自动匹配时，用 `python3 lan_print_scan.py models --filter M126` 查看已安装的驱动 ID，然后按设备文档用 `--model '复制这里的真实驱动ID'`。搜不到时先确认驱动包或查看 `models --filter M125`（部分 HP 驱动用系列名）。若发行版要求管理员权限才能列出 CUPS 设备或驱动，可用 `sudo` 重跑打印预览；扫描仍需用实际扫描的普通用户验证。
- 已知支持 IPP Everywhere 的设备可绕过 USB 自动选择：`sudo python3 lan_print_scan.py setup --ipp-uri ipp://printer.local/ipp/print --apply --share-lan`。`printer.local` 是示例，必须换成设备的真实端点；传统 LPD／厂商协议不走这个分支。
- 如果实际需要一体机的扫描部分也被发现，可加 `--require-scanner`；该参数只检查 SANE 是否发现至少一个可用设备，**不**证明设备实际扫得出来。

## 2. Windows 连接打印队列

1. 让电脑和板卡连接同一可信局域网。浏览器打开 `http://printbox.local:631`，把 `printbox.local` 换成板卡实际主机名或局域网地址。
2. 在 Windows 的打印机设置里添加打印机，选手动添加并填写 `http://printbox.local:631/printers/lan-printer`。驱动列表如有 **Microsoft IPP Class Driver** 可先试它；具体入口随 Windows 版本不同。
3. 从 Windows 打印一页简单文本验收。长期使用建议在路由器为板卡做 DHCP 地址保留。

## 3. 扫描一页

以有扫描设备权限的普通 Linux 用户在板卡上执行：

```bash
python3 lan_print_scan.py probe
python3 lan_print_scan.py scan --output page.png
```

多台扫描设备时加 `--scanner 2`。输出文件若已存在，程序会拒绝覆盖。若在电脑上操作且**已有**可信的 SSH 服务，可在同一目录路径已知时执行（用户名、主机名和目录是示例）：

```bash
ssh operator@printbox.local "python3 ~/lan-print-scan/lan_print_scan.py scan --output page.png"
scp operator@printbox.local:page.png ./page.png
```

## 排查与撤销

| 问题 | 先查什么 |
|---|---|
| 找不到 USB 打印机 | 检查 USB 数据线、电源、`lpinfo -v` 和 CUPS 是否运行。设备若被厂商后端或 ipp-usb 托管，不能假定会出现在 USB 模式里。 |
| 找不到驱动或队列打印失败 | 看 `lpinfo -m`、CUPS 作业错误；有的型号需要发行版驱动包或厂商驱动。不要把驱动缺失当成网络问题。 |
| Windows 找不到共享打印机 | 先用直接 IPP 地址，不依赖自动发现；确认 TCP 631 可从可信网段访问、路由器没隔离 Wi‑Fi 客户端。不要把端口转发到公网。 |
| 识别不到扫描设备 | 在运行扫描的同一个普通用户下运行 `scanimage -L`，确认后端、USB 权限和设备状态。不要用全局 `chmod 777` 处理权限。 |
| 配置时提示共享未完成 | 先检查队列是否已创建以及 CUPS 当前共享策略；工具不会偷偷用下一次运行覆盖这条队列。 |

只在确认队列是你刚建的、没有待处理作业时，用 `sudo lpadmin -h localhost -x lan-printer` 移除它。全局共享开关会影响其他队列，须在确认没有其他用户依赖后才单独调整。

## 开发与验证

```bash
python3 -m unittest discover -s tests -v
python3 lan_print_scan.py --help
bash -n bootstrap.sh
```

自动测试使用合成 CUPS／SANE 响应，不发印、不扫真机。欢迎反馈型号、系统版本与成功步骤；提交日志前请去掉序列号、真实地址和文档内容。

参考：[OpenPrinting 打印机共享](https://openprinting.github.io/cups/doc/sharing.html) · [CUPS lpadmin](https://openprinting.github.io/cups/doc/man-lpadmin.html) · [SANE scanimage](https://manpages.debian.org/bookworm/sane-utils/scanimage.1.en.html)

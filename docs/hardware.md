# 硬件支持

本项目适用于搭载 RK3528 SoC 和 UWE5621DS 无线模块的 ZTE Cloud Computer W132D。适配范围以型号及硬件配置为准。

## 功能范围

| 功能 | 当前适配范围 |
|---|---|
| 存储 | eMMC，包含 HS400 Enhanced Strobe 配置 |
| 网络 | 10/100 Mbps 有线网络和 UWE5621DS Wi-Fi，有线 MAC 地址由 SoC OTP 数据派生 |
| USB | USB 2.0 外设与 Rockchip USB 下载模式 |
| 蓝牙 | 原生 HCI、BlueZ、BLE 遥控按键 |
| 红外 | NEC 0x22 遥控键表 |
| 模拟音频 | RK3528 DAC 3.5 mm 输出、ES7202 麦克风输入 |
| HDMI | 1080p、2K、4K UHD 视频输出，以及热插拔、音频和 CEC |
| 图形与视频 | Lima GPU 驱动及 RKVDEC H.264 / HEVC 解码，应用须支持相应的加速接口 |
| 系统管理 | 温度管理、DVFS、看门狗、pstore 和面板指示灯 |
| 待机 | 软件待机，期间系统与网络服务继续运行 |

## HDMI 分辨率

| 分辨率 | 实机验证情况 |
|---|---|
| 1920 × 1080（1080p） | 已验证 60 Hz 输出 |
| 2560 × 1440（2K） | 已验证视频输出 |
| 3840 × 2160（4K UHD） | 已验证视频输出 |

实际可用的刷新率和显示时序取决于显示设备的 EDID、连接链路及驱动支持。HDMI 输出验证仅涵盖显示输出，视频解码与桌面渲染性能需分别评估。

当前输出格式为 8 位 RGB。驱动像素时钟表包含 1080p60 的 148.5 MHz、常见 1440p60 时序的 241.5 MHz，以及 4K30 和 4K60 分别对应的 297 MHz 和 594 MHz。时钟表还包含 PC 显示时序使用的 234.59、304.25、497.75、533.25 和 586 MHz。驱动仅接受像素时钟已列入表中的时序，CVT 和 CVT-RB 等时序的可用性须按具体模式确认。

RGB 输出的像素时钟超过 340 MHz 时，显示设备须声明支持 SCDC 和扰码，且 EDID 声明的最高 TMDS 速率须高于 340 MHz 并满足所选模式的要求。EDID 未声明最高速率时，候选模式的像素时钟上限为 340 MHz。驱动会过滤不符合条件的模式，由 DRM 或桌面环境选择其他可用模式。PLL 锁定失败会中止输出初始化，且不会自动切换至较低分辨率。后续重试会重新检查锁定状态并配置失效的时钟。

PHY 采用 Rockchip `develop-6.1` 中 RK3528 的完整分档参数，VOP 为 Esmart0 配置 4K 行缓冲。实现来源见[厂商 PHY 驱动](https://github.com/rockchip-linux/kernel/blob/develop-6.1/drivers/phy/rockchip/phy-rockchip-inno-hdmi-phy.c)和[厂商 VOP 驱动](https://github.com/rockchip-linux/kernel/blob/develop-6.1/drivers/gpu/drm/rockchip/rockchip_vop2_reg.c)。

## 已知限制

- 当前不支持 HDCP、CVBS 和系统挂起（suspend）。
- HDMI 当前不支持 YCbCr 4:2:0、10 位色深或 HDR 输出协商。要求使用 YCbCr 4:2:0 的模式不可用。
- BLE 遥控器桥接仅适用于兼容协议的设备。
- 公开镜像可接收原始语音帧。使用语音识别功能须自行配置解码组件和应用。
- 刷写包为 Linux amd64、Linux arm64 和 macOS arm64 提供配套工具。Windows 须自行准备兼容工具，其 USB 刷写流程尚待实机验证。
- fnOS 为独立实验镜像，不适用本项目的 Armbian 内核 APT 升级流程。

## 无线驱动与固件

UWE5621DS 的 Wi-Fi 和蓝牙通过 `uwe5621ds_bsp_sdio` 共用 SDIO 传输，分别使用 `sprdwl_ng` 和 `sprdbt_tty` 模块。Marlin3E 固件和 W132D 无线校准文件位于 `/lib/firmware/uwe5621ds/`。

Wi-Fi 的 NAPI/GRO 批量接收默认关闭。实机对比时可在 `/etc/modprobe.d/w132d-wifi.conf` 写入 `options sprdwl_ng rx_gro=1` 后重启，并读取 `/sys/module/sprdwl_ng/parameters/rx_gro` 确认本次配置。基线使用 `rx_gro=0`。两组应使用相同的内核、固件和 AP，对比 2.4 GHz 与 5 GHz 的上下行吞吐、负载下延迟和 CPU 占用，并检查蓝牙共存。

驱动与固件来源见 [SOURCES.json](../userpatches/extensions/w132d/drivers/SOURCES.json) 和 [config/sources.json](../config/sources.json)。

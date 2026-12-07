# 日常使用

首次启动和账户设置见[安装指南](install.md)。本项目提供无桌面环境的最小化系统镜像。

## 网络与蓝牙

建议通过有线网络完成首次登录。使用以下命令检查网络接口地址和无线设备状态。

```sh
ip -br address
rfkill list
bluetoothctl show
```

最小化镜像使用 systemd-networkd 管理网络，配置文件保存在 `/etc/netplan/`。Wi-Fi 和蓝牙依赖内核驱动及 `w132d-wireless.service`。系统使用 BlueZ 管理蓝牙设备，可通过 `bluetoothctl` 配对普通外设。

## BLE 遥控器

`w132d-ble-remote.service` 将兼容的语音遥控器注册为输入设备。执行以下命令打开配对窗口，默认有效期为十分钟。

```sh
sudo w132d-ble-pair
```

按住遥控器的配对组合键约五秒，直至指示灯快速闪烁。命令执行后会显示实时日志。按 `Ctrl-C` 可退出日志查看，配对窗口在有效期内继续开放。已绑定的设备通常会自动重新连接。

如需替换现有绑定，请执行以下命令。

```sh
sudo w132d-ble-pair --force
```

遥控器按键处理与语音解码分别实现。公开镜像可接收原始语音帧。使用语音识别功能须自行配置解码组件和应用。

## 音频

ALSA 默认使用 3.5 mm 接口播放，使用 ES7202 麦克风输入录音。执行以下命令可列出声卡。

```sh
aplay -l
arecord -l
```

播放 HDMI 音频时，请在应用中选择对应声卡。板载播放声卡名为 `rk3528acodec`，录音声卡名为 `rockchippdmmica`。建议按声卡名称配置，以免声卡编号变化影响设备选择。

可通过 `alsamixer` 调整音量和输入增益，再执行以下命令保存设置。

```sh
sudo alsactl store
```

需要排查耳机或麦克风时，运行 `w132d-audio-test`，按提示收听左右声道并录音。

## 电源与软件待机

按下红外或 BLE 遥控器的电源键后，设备进入软件待机，关闭 HDMI 输出和绿色电源灯，并向支持 CEC 的电视发送待机命令。再次按下电源键可恢复正常工作。

软件待机期间，系统及网络服务继续运行。设备当前不支持系统挂起（suspend）。正常关机请执行以下命令。

```sh
sudo poweroff
```

## 指示灯

| 电源灯 | 含义 |
|---|---|
| 绿色常亮 | 正常运行 |
| 绿色慢闪 | 至少一个 systemd 服务失败 |
| 红色常亮 | 启动或关机阶段 |
| 红色慢闪 | 温度告警，默认阈值 85°C |

出现异常指示状态时，请查看 `systemctl --failed` 的输出及内核日志。

## 服务与配置

| 服务 | 用途 |
|---|---|
| `w132d-wireless` | 加载 Wi-Fi / 蓝牙驱动 |
| `w132d-ble-remote` | BLE 遥控器配对、重连与按键桥接 |
| `w132d-ir-keymap` | 加载红外键表 |
| `w132d-led-status` | 指示灯状态 |
| `w132d-soft-standby` | 遥控电源键和软件待机 |

以下命令以 BLE 遥控器服务为例，查询服务状态和日志。

```sh
systemctl status w132d-ble-remote.service
journalctl -b -u w132d-ble-remote.service
```

板级 `/etc` 配置由 dpkg 管理，升级时会保留管理员的修改。请使用 `sudo systemctl edit <unit>` 创建服务覆盖配置。`/usr/lib/systemd/system/` 下的软件包文件会随升级替换。管理员禁用的板级服务在升级后仍保持禁用。

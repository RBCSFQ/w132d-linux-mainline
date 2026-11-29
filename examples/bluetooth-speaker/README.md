# 用 W132D 把 USB 音箱变成蓝牙音箱

手机或电脑通过经典蓝牙 A2DP 把音频发给 W132D，W132D 将声音送到 USB 音箱。多台设备可以保持连接，最后开始播放的设备接管音箱。实机验证过 JBL Pebbles 上的 iPhone → MacBook → iPhone 切换。

本目录是手工安装的应用示例。只修改本目录的推送或 PR 会跳过自动构建。

## 准备音箱

在运行 Debian trixie 的 W132D 上插入 USB 音箱，安装依赖并确认本地播放有声。

```sh
sudo apt update
sudo apt install bluez bluez-alsa-utils alsa-utils python3-dbus python3-gi
aplay -l
speaker-test -D 'plughw:CARD=Pebbles,DEV=0' -c 2 -t sine -l 1
```

`Pebbles` 是 JBL Pebbles 在 ALSA 中的声卡名。使用其他 USB 音箱时，根据 `aplay -l` 的结果替换测试命令和脚本中 `--pcm` 参数的 `CARD` 与 `DEV`。使用声卡名可以避开重启后声卡编号变化的问题。

## 安装切换服务

把本目录的文件复制到 W132D，在该目录下运行以下命令。Debian trixie 的 BlueALSA 服务默认启用 A2DP Sink。

```sh
sudo install -D -m 0755 w132d-bluealsa-switch /usr/local/libexec/w132d-bluealsa-switch
sudo install -D -m 0644 20-takeover.conf /etc/systemd/system/bluealsa-aplay.service.d/20-takeover.conf
sudo systemctl daemon-reload
sudo systemctl enable --now bluetooth.service bluealsa.service
sudo systemctl enable bluealsa-aplay.service
sudo systemctl restart bluealsa-aplay.service
bluetoothctl show
```

在 `bluetoothctl show` 的输出中确认有 `Audio Sink`。

## 配对和切换

首次配对时，临时停止镜像自带的 BLE 遥控器服务，再进入交互式蓝牙控制台。

```sh
sudo systemctl stop w132d-ble-remote.service
sudo bluetoothctl
```

在 `bluetoothctl` 中打开配对窗口。可用 `system-alias "JBL Pebble"` 设置手机上看到的蓝牙名称。

```text
power on
agent DisplayYesNo
default-agent
pairable on
discoverable on
```

保持终端打开，从手机和电脑的系统蓝牙设置中分别选择 W132D，按提示确认。需要信任已配对设备时，可用 `devices Paired` 查地址，再运行 `trust` 加设备地址。配对结束后，输入 `discoverable off`、`pairable off` 和 `quit`，然后恢复遥控器服务。

```sh
sudo systemctl start w132d-ble-remote.service
bluetoothctl devices Connected
```

先让一台设备播放，接着在另一台设备上点播放。切换脚本通过 D-Bus 监听 BlueALSA 音频流和 BlueZ 媒体播放器的状态。切换时先关闭旧的播放进程，释放 USB 声卡，再启动只接收新设备音频的 `bluealsa-aplay`。如果上一台设备仍在向 W132D 播放并提供了媒体控制，脚本会尝试暂停它。

W132D 重启后，服务会等待 A2DP 接收端就绪，再依次尝试回连已配对、受信任的音频设备。若手机或电脑当时不在附近，可稍后从它的已配对设备列表手动连接。给新设备配对时，再按上面的步骤开启可发现模式。

### 始终可发现（可选）

希望 W132D 一直出现在附近的蓝牙设备列表中时，退出配对控制台后执行以下命令。`0` 表示可发现模式无超时，BlueZ 会保存这个设置。首次配对新设备时还需开启配对窗口。

```sh
sudo bluetoothctl discoverable-timeout 0
sudo bluetoothctl discoverable on
```

## 音量和排查

如果声音太小，查看并调整 USB 音箱的硬件音量。确认音量合适后可保存设置。

```sh
amixer -c Pebbles sget PCM
sudo amixer -c Pebbles sset PCM 60% unmute
sudo alsactl store Pebbles
```

播放期间可查看蓝牙音频流和接管日志。日志中的 `Routing ... to JBL Pebbles` 会显示当前接管的设备地址。

```sh
sudo bluealsa-cli -v list-pcms
sudo journalctl -b -u bluealsa-aplay.service --no-pager -n 30
```

## 移除

删除本示例安装的两个文件并重新启动播放服务，即可恢复先前的播放配置。

```sh
sudo rm -f /etc/systemd/system/bluealsa-aplay.service.d/20-takeover.conf
sudo rm -f /usr/local/libexec/w132d-bluealsa-switch
sudo systemctl daemon-reload
sudo systemctl restart bluealsa-aplay.service
```

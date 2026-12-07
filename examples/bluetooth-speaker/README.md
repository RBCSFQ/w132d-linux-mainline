# 通过 W132D 向 USB 音箱播放蓝牙音频

W132D 通过经典蓝牙 A2DP 接收手机或计算机的音频，并通过 USB 音箱播放。多台设备可同时保持连接，播放服务会将输出切换至最近开始播放的设备。该流程已使用 JBL Pebbles 验证从 iPhone 切换至 MacBook，再切回 iPhone。

本目录提供可手动部署的应用示例。仅修改本目录的推送和 Pull Request 会跳过自动构建。

## 准备音箱

将 USB 音箱连接至运行 Debian trixie 的 W132D。安装依赖后，测试 USB 音箱能否正常播放。

```sh
sudo apt update
sudo apt install bluez bluez-alsa-utils alsa-utils python3-dbus python3-gi
aplay -l
speaker-test -D 'plughw:CARD=Pebbles,DEV=0' -c 2 -t sine -l 1
```

`Pebbles` 是 JBL Pebbles 在 ALSA 中的声卡名称。若使用其他 USB 音箱，请根据 `aplay -l` 的输出，调整测试命令及脚本 `--pcm` 参数中的 `CARD` 和 `DEV`。使用声卡名称可避免重启后的编号变化影响设备选择。

## 安装切换服务

将本目录中的文件复制至 W132D，并在复制后的目录中执行以下命令。Debian trixie 的 BlueALSA 服务默认启用 A2DP Sink。

```sh
sudo install -D -m 0755 w132d-bluealsa-switch /usr/local/libexec/w132d-bluealsa-switch
sudo install -D -m 0644 20-takeover.conf /etc/systemd/system/bluealsa-aplay.service.d/20-takeover.conf
sudo systemctl daemon-reload
sudo systemctl enable --now bluetooth.service bluealsa.service
sudo systemctl enable bluealsa-aplay.service
sudo systemctl restart bluealsa-aplay.service
bluetoothctl show
```

确认 `bluetoothctl show` 的输出包含 `Audio Sink`。

## 配对和切换

首次配对前，请临时停止系统自带的 BLE 遥控器服务，并进入交互式蓝牙控制台。

```sh
sudo systemctl stop w132d-ble-remote.service
sudo bluetoothctl
```

在 `bluetoothctl` 中打开配对窗口。可使用 `system-alias "JBL Pebble"` 设置对外显示的蓝牙设备名称。

```text
power on
agent DisplayYesNo
default-agent
pairable on
discoverable on
```

保持终端开启，分别在手机和计算机的蓝牙设置中选择 W132D，并按提示确认。若需将已配对设备设为受信任设备，可通过 `devices Paired` 查询其地址，再运行 `trust <设备地址>`。完成配对后，依次输入 `discoverable off`、`pairable off` 和 `quit`，随后恢复遥控器服务。

```sh
sudo systemctl start w132d-ble-remote.service
bluetoothctl devices Connected
```

先在一台设备上播放音频，再在另一台设备上开始播放。切换脚本通过 D-Bus 监听 BlueALSA 音频流和 BlueZ 媒体播放器状态。切换时，脚本先停止当前播放进程并释放 USB 声卡，再启动新的 `bluealsa-aplay` 进程接收新设备的音频。若上一台设备仍在向 W132D 播放且支持媒体控制，脚本会尝试暂停该设备的播放。

W132D 重启后，服务会等待 A2DP 接收端就绪，再依次尝试连接已配对且受信任的音频设备。若手机或计算机不在连接范围内，可稍后通过该设备的配对列表手动连接。配对新设备时，按上述步骤开启可发现模式。

### 始终可发现（可选）

若需让 W132D 持续处于可发现状态，请退出配对控制台后执行以下命令。将超时设为 `0` 表示可发现状态不会自动结束，BlueZ 会保存该设置。首次配对新设备时仍须打开配对窗口。

```sh
sudo bluetoothctl discoverable-timeout 0
sudo bluetoothctl discoverable on
```

## 音量和排查

若播放音量偏低，可检查并调整 USB 音箱的硬件音量。确认音量合适后，可保存设置。

```sh
amixer -c Pebbles sget PCM
sudo amixer -c Pebbles sset PCM 60% unmute
sudo alsactl store Pebbles
```

播放期间，可检查蓝牙音频流及设备切换日志。`Routing ... to JBL Pebbles` 日志条目中包含当前播放设备的地址。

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

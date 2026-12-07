# W132D USB 刷写包

本刷写包适用于搭载 RK3528 和 UWE5621DS 的 ZTE W132D。刷写会替换系统和分区表。请提前备份数据，并保存原厂系统的恢复文件。

## 准备

主机须安装 Python 3.9 或更高版本。刷写包包含适用于 Linux amd64、Linux arm64 和 macOS arm64 的 `rkdeveloptool`。请根据同一 Release 的 `SHA256SUMS` 核验 `w132d-flash.zip` 的摘要，再完整解压刷写包。

| 文件 | 用途 |
|---|---|
| `flash-manifest.json` | 版本、布局、保留区间、组件大小和摘要 |
| `image-head.bin`、`image-system.bin` | 按设备保留区间拆分的镜像 |
| `loader.bin` | 随包提供的 USB loader |
| `flash.sh`、`flash.ps1`、`flash.py` | 刷写脚本 |
| `tools/<platform>/` | 平台工具、来源记录、许可证和源码 |

在解压目录执行以下命令检查刷写文件。

```sh
chmod +x flash.sh tools/*/rkdeveloptool
./flash.sh --dry-run
```

输出 `FLASH_DRY_RUN_OK` 表示离线文件检查通过。

## 刷写

1. 断开设备电源，按住机身上的 Reset 针孔按键。
2. 保持按住该按键，接通电源并用 USB 数据线将设备直接连接至计算机，约五秒后松开。刷写期间，计算机仅连接一台 Rockchip 设备。
3. 按主机平台执行下方的刷写命令。阅读提示并确认后，输入 `yes`。

```sh
# Linux
sudo ./flash.sh
# macOS
./flash.sh
```

脚本先显示文件检查结果，再确认设备使用 RK3528，识别 Loader 或 MaskROM 模式，加载随包提供的 loader 并等待存储就绪。核对容量后，脚本按清单写入数据并完整回读校验，保留 vendor storage / RKSS 区间。写入阶段显示 `rkdeveloptool` 的进度百分比，回读进度按已通过校验的数据量更新。出现 `FLASH_OK` 后设备会自动重启。首次启动期间，请保持供电并完成分区扩容和账户初始化。

加载 loader 后，设备在 USB 列表中仍可能显示为 `Maskrom`。脚本通过实际访问存储并核对容量判断设备是否就绪。

命令超时、写入失败或回读失败时，脚本会停止且设备不会自动重启。超时或中断后，设备可能已写入部分数据。请检查连接和供电，再重新进入下载模式，使用原完整刷写包重试。分段镜像须通过配套脚本刷写。

## 只读回读

```sh
sudo ./flash.sh --verify-only
```

该选项仅执行已写入数据的回读校验，须在随包提供的 loader 已于设备上运行时使用。

## Windows

Windows 主机须安装 Python 3.9 或更高版本、Rockchip USB 驱动，并自行准备兼容的命令行程序 `rkdeveloptool.exe`。Windows 刷写流程尚待实机验证。

```powershell
powershell -ExecutionPolicy Bypass -File flash.ps1 --dry-run --tool C:\Tools\rkdeveloptool.exe
powershell -ExecutionPolicy Bypass -File flash.ps1 --tool C:\Tools\rkdeveloptool.exe
```

`--tool` 参数须指定命令行程序 `rkdeveloptool.exe`。

完整的安装及故障排查说明见[项目文档](https://github.com/zte-cloud-computer/w132d-armbian#文档)。各版本的源码归档包含对应的文档。

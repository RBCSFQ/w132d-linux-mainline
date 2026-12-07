# ZTE W132D Linux

本项目为 ZTE Cloud Computer W132D 提供 Debian trixie 最小化系统。系统采用 Linux 稳定版内核和 Armbian 构建框架，并提供板级驱动、USB 刷写包及签名 APT 软件源。

本项目适用于搭载 **RK3528 和 UWE5621DS** 的 W132D。功能范围与已知限制见[硬件支持](docs/hardware.md)。

## 下载与安装

从 [Latest Release](https://github.com/zte-cloud-computer/w132d-armbian/releases/latest) 下载 `w132d-flash.zip` 和 `SHA256SUMS`。核对文件摘要并解压刷写包后，按照[安装指南](docs/install.md)进入 USB 下载模式并执行刷写。

刷写包包含适用于 Linux amd64、Linux arm64 和 macOS arm64 的 `rkdeveloptool`。运行刷写脚本需要 Python 3.9 或更高版本。刷写前请备份数据，该操作会替换系统和分区表。

## 更新

仍使用旧仓库地址的设备应先按 [APT 地址迁移](docs/upgrades.md#apt-地址迁移)更新配置。

新安装的系统默认使用签名的 **stable** APT 源。执行以下命令安装更新。

```sh
sudo apt update
sudo apt upgrade
sudo reboot
```

stable 通道提供完整镜像及配套软件包。experimental 通道跟踪 `main` 分支，须显式启用。通道切换和版本回退方法见[升级与通道](docs/upgrades.md)。

自动化流程跟踪 Linux、Armbian 和 U-Boot 的上游正式版本。每次构建均锁定具体提交，通过发布检查的上游更新进入 stable 通道。

## 文档

| 文档                               | 内容                             |
| ---------------------------------- | -------------------------------- |
| [安装与首次启动](docs/install.md)  | 下载、刷写、首次登录             |
| [日常使用](docs/usage.md)          | 音频、遥控器、软件待机、服务管理 |
| [升级与通道](docs/upgrades.md)     | APT 更新、experimental、版本回退 |
| [恢复与故障排查](docs/recovery.md) | USB 刷写故障、启动日志、系统恢复 |
| [硬件支持](docs/hardware.md)       | 适用设备、功能范围、已知限制     |
| [源码构建](docs/build.md)          | 构建环境、锁定输入、产物         |
| [维护与发布](docs/maintenance.md)  | 仓库配置、自动更新、发布与重试   |

## 源码结构

| 目录                            | 内容                                      |
| ------------------------------- | ----------------------------------------- |
| `config/`                       | 上游快照、来源摘要、构建与布局参数        |
| `userpatches/kernel/w132d/`     | Linux 板级补丁                            |
| `userpatches/extensions/w132d/` | 本地驱动、设备树、设备树绑定和 Armbian 扩展 |
| `userpatches/u-boot/w132d/`     | U-Boot 板级补丁                           |
| `userpatches/overlay/bsp-cli/`  | 板级配置、服务、运行工具及 APT 配置       |
| `vendor/rkdeveloptool/`         | 刷写工具源码                              |
| `tools/`                        | 统一构建与发布入口 `tools/w132d`          |
| `tests/`                        | 自动化测试                                |

## 许可与来源

项目工具和脚本采用 [MIT 许可证](LICENSE)。内核、驱动、U-Boot、rkdeveloptool、libusb 和其他外部二进制文件分别遵循各自的许可证。

来源记录分别见[驱动](userpatches/extensions/w132d/drivers/SOURCES.json)、[刷写工具](vendor/rkdeveloptool/SOURCE.json)及[固件和 rkbin](config/sources.json)的配置文件。各版本随附构建清单和对应源码。

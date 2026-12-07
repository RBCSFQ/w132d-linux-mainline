# 安装与首次启动

本指南适用于搭载 RK3528 和 UWE5621DS 的 ZTE W132D。安装会替换操作系统、分区表和引导器。请提前备份个人数据，并单独保存原厂系统的恢复文件。

## 准备

从 [Latest Release](https://github.com/zte-cloud-computer/w132d-armbian/releases/latest) 下载同一版本的 `w132d-flash.zip` 和 `SHA256SUMS`。使用以下命令计算刷写包的 SHA256 摘要，并与清单中的对应记录核对。

```sh
# Linux
sha256sum w132d-flash.zip
# macOS
shasum -a 256 w132d-flash.zip
```

确认摘要一致后，完整解压刷写包。准备稳定电源、支持数据传输的 USB 线和有线网络。主机须安装 Python 3.9 或更高版本。刷写包包含适用于 Linux amd64、Linux arm64 和 macOS arm64 的 `rkdeveloptool`。

## 刷写

在解压目录中执行以下命令检查刷写文件。

```sh
chmod +x flash.sh tools/*/rkdeveloptool
./flash.sh --dry-run
```

输出 `FLASH_DRY_RUN_OK` 表示刷写包文件、布局和工具摘要均通过离线检查。

1. 断开设备电源，按住机身上的 Reset 针孔按键。
2. 保持按住该按键，接通电源并用 USB 数据线将设备直接连接至计算机，约五秒后松开。刷写期间，计算机仅连接一台 Rockchip 设备。
3. 按主机平台执行下方的刷写命令。阅读提示并确认后，输入 `yes`。

```sh
# Linux
sudo ./flash.sh
# macOS
./flash.sh
```

刷写脚本会检查包内文件及设备型号，识别 Loader 或 MaskROM 模式，加载随包提供的 loader，并等待存储就绪。核对容量后，脚本按清单写入数据并完整回读校验。写入阶段显示 `rkdeveloptool` 的进度百分比，回读阶段显示校验进度条。出现 `FLASH_OK` 后设备会自动重启。命令超时或失败时，请按[恢复指南](recovery.md)排查。

加载 loader 后，USB 设备列表仍可能显示 `Maskrom`。脚本以实际读取的存储信息为准。

刷写保留设备的 vendor storage / RKSS 区间，其他系统数据会被替换。

## 首次启动

首次启动时，系统会生成 SSH 密钥并扩展根分区，请在此期间保持供电。从路由器查询设备 IP 地址后，使用 `ssh root@<设备IP>` 登录。初始密码为 `1234`，首次登录时须修改密码并创建普通用户。也可通过本地控制台完成初始化。

账户初始化完成后，可开放远程访问。日常管理请使用普通用户登录，并通过 `sudo` 执行需要管理员权限的命令。

若镜像仍预置旧 GitHub Pages 地址，请先按 [APT 地址迁移](upgrades.md#apt-地址迁移)更新软件源配置。

登录后执行以下命令更新系统。

```sh
sudo apt update
sudo apt upgrade
sudo reboot
```

镜像采用 GPT 分区表，包含独立的 FAT 启动分区和 ext4 根分区。首次启动时，系统会根据存储容量自动扩展根分区。有线 MAC 地址由 SoC OTP 数据派生，可能与机身标签所示地址不同。

音频、遥控器及待机设置见[日常使用](usage.md)，后续更新见[升级与通道](upgrades.md)。

## Windows

Windows 主机须安装 Python 3.9 或更高版本、Rockchip USB 驱动，并自行准备兼容的命令行程序 `rkdeveloptool.exe`。Windows 刷写流程尚待实机验证。

```powershell
powershell -ExecutionPolicy Bypass -File flash.ps1 --dry-run --tool C:\Tools\rkdeveloptool.exe
powershell -ExecutionPolicy Bypass -File flash.ps1 --tool C:\Tools\rkdeveloptool.exe
```

在 Windows 上，进入下载模式及确认刷写的操作相同。`--tool` 参数须指定命令行程序 `rkdeveloptool.exe`。

## 旧系统迁移

如需将 `0eae771` 对应的旧实验镜像迁移至 `v20261128.46139506727.1`，可参考[原地升级记录](legacy-upgrade.md)。该流程仅适用于指定的软件包版本及分区布局，请在执行前核对。

其他旧镜像仍建议使用完整刷写包重新安装，再恢复应用和个人配置。

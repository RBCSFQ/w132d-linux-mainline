# 升级与通道

新安装的系统默认使用签名的 stable APT 源。升级前，请备份应用数据和配置，并保留已确认可用的完整刷写包。

## APT 地址迁移

项目仓库现名为 `w132d-armbian`。使用更名前的镜像安装或恢复的设备，若仍使用旧 GitHub Pages 地址，请在设备上执行以下命令。地址更新会保留现有的通道选择和签名配置。

```sh
sudo sed -i 's#^URIs: https://zte-cloud-computer\.github\.io/w132d-linux-mainline/*[[:blank:]]*$#URIs: https://zte-cloud-computer.github.io/w132d-armbian#' \
  /etc/apt/sources.list.d/w132d*.sources
sudo apt update
```

如果 `w132d.sources` 使用早期 Release `apt` 源（`Suites: ./`），请按[旧系统迁移](install.md#旧系统迁移)中适用的路径升级。

## 日常升级

```sh
sudo apt update
sudo apt upgrade
sudo reboot
```

项目源提供内核、DTB、headers、libc-dev、U-Boot 和 BSP 更新。用户空间软件由 Debian 源更新。APT 升级通过软件包安装更新，保留现有分区布局。

内核包依赖版本完全相同的 DTB 包。镜像预置 APT 公钥和优先级规则，以便安装项目源中的配套软件包。请保留这些规则，避免混用其他来源的板级内核或 DTB。

使用以下命令查询已安装的项目软件包。

```sh
dpkg-query -W 'linux-*edge-rockchip64' 'linux-u-boot-w132d-edge' 'armbian-bsp-cli-w132d-edge'
```

## 选择通道

| 通道 | 内容 | 默认启用 |
|---|---|---|
| stable | 正式镜像及配套软件包 | 是 |
| experimental | 基于 `main` 分支构建的内核包，按需提供完整镜像 | 否 |

执行以下命令启用 experimental 通道并安装更新。

```sh
sudo w132d-channel experimental
sudo apt upgrade
sudo reboot
```

通道切换命令会更新 APT 索引。experimental 主要发布内核包，镜像、U-Boot 和 BSP 的供应情况以各版本为准。实验镜像默认使用 stable 通道，须显式切换后才会持续接收 `main` 分支的更新。

## 返回 stable

```sh
sudo w132d-channel stable
sudo apt upgrade
```

切回 stable 后，已安装的实验软件包会保留，直到有可用的正式更新。如需立即安装 stable 通道中的版本，请执行以下命令。

```sh
sudo w132d-channel stable --downgrade
sudo reboot
```

该命令仅为已安装的项目软件包选择 stable 版本。继续前请核对 APT 列出的变更。通道切换不包含应用或数据的回退。若手动修改过软件源或优先级规则，并收到规则不唯一的提示，请先检查相关配置。

## 配置保留与迁移

板级配置保存在 `/etc`。升级时，dpkg 按配置文件管理规则保留管理员的修改。服务配置方式见[日常使用](usage.md#服务与配置)。

对于 `0eae771` 对应的旧实验镜像，请使用[原地升级流程](legacy-upgrade.md)安装新内核、DTB 和 BSP，并保留原分区及 U-Boot。其他起始版本的处理方式见[旧系统迁移](install.md#旧系统迁移)。fnOS 仅提供完整镜像更新。

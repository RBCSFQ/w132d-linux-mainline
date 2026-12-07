# 源码构建

在仓库根目录通过 `tools/w132d` 执行构建。构建框架和下载缓存保存在 `cache/`，构建产物保存在 `out/<version>/`。

## 环境

系统镜像可在 Linux amd64 或 arm64 主机上构建。主机须具备 Git、Python 3.12 或更高版本、Docker、sudo，以及 `device-tree-compiler`、`gdisk` 和 `fdisk`。其余依赖由 Armbian 安装。

请至少预留 35 GiB 磁盘空间。构建完整镜像需要可用的 loop 设备。在 amd64 主机上，Armbian 会配置用于运行 ARM64 程序的 binfmt 和 QEMU。macOS 仅用于原生构建刷写工具。

## 锁定来源

使用仓库预设的来源快照时，执行以下命令。

```sh
tools/w132d fetch --download
```

如需解析 Linux、Armbian 和 U-Boot 的最新正式版本，使用 `--latest`。

```sh
tools/w132d fetch --latest --download
```

两种方式均会生成 `out/manifest.json`，其中记录上游标签与提交、固件摘要、板级输入摘要和构建版本。修改构建输入后须重新执行 `fetch`。

默认生成 experimental 版本。`config/sources.json` 是显式快照，自动发布使用 `--latest` 跟踪三个上游的最新正式版。

`tools/w132d fetch --latest --debian <代号>` 按指定 Debian 代号选用 Armbian 已正式支持的构建框架。`--follow-debian-stable` 从 Debian 的签名仓库元数据探测稳定版，并在 Armbian 提供对应正式镜像和支持分支后写入 `manifest.json`。这个选项需要 `gpgv` 和 `debian-archive-keyring`。

## 构建目标

```sh
# Kernel packages (default)
tools/w132d build

# Complete Armbian image and packages
tools/w132d build image

# Individual board packages
tools/w132d build uboot
tools/w132d build bsp
```

| 目标 | 主要产物 |
|---|---|
| `kernel` | 内核、DTB、headers、libc-dev 软件包 |
| `image` | `w132d.img`、完整软件包集合、用户空间包清单 |
| `uboot` | U-Boot 软件包 |
| `bsp` | 板级配置、服务和固件软件包 |

完整镜像采用 Armbian 的 GPT 布局和首次启动扩容机制。本地构建生成 `w132d.img`，完整发布流程生成安装所需的 `w132d-flash.zip`。发布配置见[维护与发布](maintenance.md)。

公开构建仅使用 Git 跟踪的板级文件。新增的驱动或配置须先纳入版本管理。`userpatches/customize-image.sh` 和 `userpatches/overlay/local/` 保留供本地使用。封装发布产物时，源码须已提交，且工作区须保持干净并与构建清单一致。

## 构建检查

本地和 CI 使用相同的检查命令。

```sh
docker build -t w132d-check -f tools/docker/Dockerfile .
docker run --rm -v "$PWD:/work" w132d-check tools/w132d verify static
docker run --rm -v "$PWD:/work" w132d-check tools/w132d verify tests
docker run --rm -v "$PWD:/work" w132d-check tools/w132d verify patches --jobs 4
```

`patches` 检查使用当前锁定清单，验证补丁能否严格应用，编译板级无线与音频驱动及 DTB，并校验设备树绑定。检查输出位于 `cache/verify/<version>/`。重新检查同一版本前，须移走或删除原输出目录。

使用以下命令检查完整软件包集合及镜像。

```sh
version=$(python3 -c 'import json; print(json.load(open("out/manifest.json"))["version"])')
tools/w132d verify debs --directory "out/$version/debs" --full
tools/w132d verify image --image "out/$version/w132d.img"
```

`--full` 适用于完整镜像的软件包集合。仅构建内核时可省略该选项。CI 使用 actionlint 检查 GitHub Actions 工作流语法。

## 刷写工具

安装 C/C++ 编译器、CMake、pkg-config、autoconf、automake 和 libtool 后，执行以下构建命令。

```sh
tools/w132d build flash-tools
```

构建产物位于 `out/flash-tools/<platform>/`。支持在 Linux amd64、Linux arm64 和 macOS arm64 上原生构建。构建过程按固定版本下载 libusb 并校验摘要。Linux 工具采用静态链接，macOS 工具静态链接 libusb 并使用 ad hoc 签名。

## fnOS 实验镜像

fnOS 独立于 Armbian 正式发布。可手动运行 `Manual fnOS image` 工作流，并提供官方 Rockchip 基础镜像的 URL 和已核验的 SHA256 摘要。本地构建使用以下命令。

```sh
tools/w132d fetch --latest --channel experimental
tools/w132d build fnos --base-image /path/to/rockchip_1253.img.xz --base-sha256 "$FNOS_BASE_SHA256"
```

执行前将基础镜像摘要赋给 `FNOS_BASE_SHA256`。辅助构建器和平台模板的提交固定在 `config/sources.json`，产物记录基础镜像和项目包摘要。

fnOS 通过替换文件安装内核，更新通过完整镜像提供。本项目的内核 APT 升级流程仅适用于具备完整 Armbian BSP 包管理状态的系统。

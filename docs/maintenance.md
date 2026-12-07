# 维护与发布

本项目通过 Armbian userpatches 和目录式扩展维护 W132D 的板级支持。构建及发布命令统一由 `tools/w132d` 提供。补丁、设备树及本地驱动的位置见[源码结构](../README.md#源码结构)。

## 仓库初始化

1. 将 GitHub Pages 的构建来源设为 **GitHub Actions**，并允许向 GitHub Actions Environment `github-pages` 部署。
2. 配置 GitHub Actions Secret `APT_SIGNING_KEY` 和 GitHub Actions Variable `APT_SIGNING_FINGERPRINT`，确保其与 BSP 附带的 APT 公钥匹配。私钥仅用于发布任务。
3. 核对 `config/sources.json` 中的仓库 URL 和 BSP 中的 APT 软件源配置。仓库地址变更时须同步更新这些配置。
4. 在 `main` 分支手动运行 `W132D build and release`，选择 `channel=stable`。仅首次发布时设置 `initialize_repository=true`。

首次 stable 发布会生成完整镜像、刷写包、软件包和签名 APT 仓库。`initialize_repository` 仅用于尚未部署初始 Pages 状态的仓库。

仓库更名或迁移 Pages 时，请确认新地址仍提供 `state.json`、`dists/` 和 `pool/`，并使用原签名密钥发布。若新地址缺少历史产物，须先从原 Pages 快照恢复。已安装设备的地址切换步骤见 [APT 地址迁移](upgrades.md#apt-地址迁移)。

构建镜像时使用本地生成的项目软件包，首次构建无需预先部署项目 APT 仓库。根文件系统完成最后一次 APT 操作后，构建流程会恢复软件源配置。成品镜像默认启用 stable，禁用 experimental。

## 发布触发

| 触发 | 构建与发布行为 |
|---|---|
| Pull Request | 根据变更运行测试或完整构建，并报告 `W132D CI` 结果 |
| 推送至 `main` | 发布 experimental 内核包 |
| 每六小时 | 检查上游来源和构建输入，检测到更新时构建完整 stable 镜像及配套软件包 |
| 每日北京时间 10:43 | 启用 Debian 稳定版跟踪时检查新版本并按条件生成候选产物，否则执行常规 stable 检查 |
| 手动 `kernel` / `image` | 默认使用 experimental 通道，选择 stable 时构建完整镜像 |
| 手动 fnOS | 生成独立实验产物 |

只修改 `tests/` 的 Pull Request 运行静态检查和测试，跳过内核编译。只修改 Markdown 或 `examples/` 的 Pull Request 直接报告检查结果。这些变更推送至 `main` 时均跳过发布工作流。若配置合并所需的状态检查，可选择汇总测试和编译结果的 `W132D CI`。

stable 仅从 `main` 分支的锁定提交发布，发布任务串行执行。常规定时发布根据上游来源和构建输入判断是否需要构建，Markdown 和 `tests/` 仍记录在完整清单中。

## 来源与版本

Linux 跟踪 kernel.org 的稳定版本，支持跨内核系列更新。Armbian 根据 Debian 代号从官方下载索引选择正式的最小化镜像，并锁定对应稳定分支的提交。U-Boot 跟踪官方镜像仓库中的最新 `vYYYY.MM` 或维护版本标签。三项来源均写入构建清单，其中任意一项更新均可触发 stable 候选构建。

`config/sources.json` 保存手动构建使用的来源快照。固件、rkbin 和 libusb 的提交及摘要由维护者更新。DDR 来源单独锁定提交。

包版本为北京时间 `YYYYMMDD.<run_id>.<attempt>`，experimental 追加 `~experimental`。Release 标签以 `v` 开头，实验标签中的 `~` 替换为 `-`。内核包精确依赖同版本 DTB。

## 板级维护约定

- 通过 `userpatches/extensions/w132d/` 接入本地驱动、设备树及其绑定。Linux 和 U-Boot 均构建自锁定的提交。
- 内核补丁集中存放于 `userpatches/kernel/w132d/`。已合入上游的实现使用上游版本。
- BSP 管理项目配置、服务和固定来源的固件。`/etc` 下的配置文件遵循 dpkg 的 conffile 规则，服务升级时保留管理员设置的禁用状态。
- Armbian 原生配置负责 CPU 调频及镜像布局，构建框架负责 GPT 分区和根分区扩容。
- 维护输入摘要参与内核、BSP 和 U-Boot 缓存，来源变化应通过更新清单生效。
- 私钥、账户数据和本机配置不进入公开 overlay 或源码归档。

引导器布局和 vendor storage / RKSS 保留区间由 `config/sources.json` 统一定义。修改布局、下载键或 BL31 启动交互时，应同时检查构建、镜像和刷写端的约束。

WCN 固件的许可元数据记录在 `config/sources.json`，现有固定来源未提供独立许可证文件。更新外部二进制时保留来源和许可信息，项目 MIT 许可不覆盖这些组件。

## 发布与重试

发布流程依次锁定来源、执行检查、构建软件包与镜像、封装候选产物、上传 Release 附件、签名并部署 APT 仓库，最后更新 Latest 标记。stable 发布须包含完整镜像和配套软件包。

Release 附件上传后保持不可变。重试时只能复用内容一致的附件，并使用原锁定提交。APT 发布流程会阻止旧任务覆盖新版本，也会阻止上游版本回退。

| 故障 | 处理 |
|---|---|
| 上游 API 或下载失败 | 恢复连接后重试，错误不能当作无更新 |
| 补丁、编译、包或镜像检查失败 | 修复来源与实现，重新生成清单和候选 |
| 签名失败 | 核对密钥和公钥指纹 |
| Pages 容量或部署失败 | 修复容量或部署设置，复用已封装候选重试 |
| APT 已部署，Latest 更新失败 | 确认 Pages `state.json` 后重试发布任务 |

在 GitHub Actions 中选择 **Re-run failed jobs** 可复用 `verified-candidate` 产物。重新运行全部任务会生成新的运行尝试编号和候选版本。

仓库更名后，已有候选产物的 `manifest.json` 仍记录原 Pages 地址。要生成预置新地址的完整镜像，请在更新 APT 配置后，从 `main` 分支手动运行一次 `channel=stable` 构建。

## 产物与保留

完整发布提供刷写包、项目软件包、`SHA256SUMS`、构建清单、用户空间软件包清单及对应源码。检查报告随各版本的构建产物保存。

Pages 为 Trixie 保留原有 `dists/stable`、`dists/experimental`。其他 Debian 版本使用带代号的通道，例如 `dists/forky-stable` 和 `dists/forky-experimental`。每个 Debian 版本各保留最近三个 stable、两个 experimental 包集合，以及前一份 By-Hash 索引。`pool/` 按内容摘要存储软件包，整个站点的部署上限为 900 MiB。完整镜像对应的刷写包、源码和历史版本保存在 Releases。

手动运行工作流时，将 `debian` 设为 `upstream-stable` 可检查 Debian 的最新稳定版本。将仓库的 GitHub Actions Variable `W132D_FOLLOW_DEBIAN_STABLE` 设为 `true` 后，如果 Armbian 已正式支持新的 Debian 稳定版本，每日任务会生成包含 Debian 代号和输入摘要的 `verified-candidate` 产物。该候选产物绑定具体的 `main` 提交。每六小时运行的常规发布任务继续跟踪当前配置中的 Debian 代号。

完成候选产物的实机验证后，更新 `config/sources.json` 的 `build.release` 和对应的 `armbian` 源码快照，即可将新代号纳入常规构建及 Latest 发布流程。在上游仍提供所需构建输入的前提下，可显式指定旧 Debian 代号，继续更新其 APT 通道。

本地构建及检查命令见[源码构建](build.md)。修改驱动或引导时，应编译对应的内核或 U-Boot。修改 BSP 或存储布局时，应检查完整镜像。对刷写工具的修改应覆盖所有受支持平台。设备兼容范围见[硬件支持](hardware.md)。

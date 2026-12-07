# 旧实验镜像原地升级

本文记录从指定旧实验镜像迁移至 stable 的手动流程。该流程安装新内核、配套 DTB、BSP 及所需的新依赖，并保留原分区、文件系统 UUID 和 U-Boot。

升级前建议使用 RKDevTool 进行备份。

实机验证覆盖下表中的版本组合及迁移结果。实测时，离线文件由另一台 Linux 主机根据设备的软件包状态准备。本文将依赖解析和下载放在待升级设备上执行，安装阶段仍为离线操作。本文所列命令已完成静态审阅，整理后的完整流程尚待在另一台设备上复验。

## 适用范围

| 项目 | 已验证的起点或目标 |
|---|---|
| 硬件与系统 | RK3528 / UWE5621DS，arm64，Debian trixie |
| 旧项目提交 | `0eae771` |
| 旧内核 | `7.2.5-edge-rockchip64` |
| 旧 image、DTB、BSP 包版本 | `26.11.0-trunk.20260911.15` |
| 目标 Release | `v20261128.46139506727.1` |
| 目标项目提交 | `9922e1e085a4dd86eca1a18135db12e5c04a92b4` |
| 目标 image、DTB、BSP 包版本 | `20261128.46139506727.1` |
| 目标内核 | `7.3.6-edge-rockchip64` |

原系统在 `/dev/mmcblk0` 上使用三个分区，每个扇区为 512 字节。p1 从扇区 16384 开始，长度为 8192 个扇区。p2 从扇区 24576 开始，长度为 1048576 个扇区，以 FAT 格式挂载至 `/boot`。p3 从扇区 1073152 开始，以 ext4 格式挂载至 `/`。

实机验证仅覆盖上述起始版本和分区布局。请使用表中指定的 Release。对于其他起始版本或分区布局，以及 fnOS，须另行验证迁移流程。

本流程升级以下三个项目软件包，并安装所缺少的依赖。

- `linux-image-edge-rockchip64`
- `linux-dtb-edge-rockchip64`
- `armbian-bsp-cli-w132d-edge`

应用、容器及其数据目录沿用原系统。安装期间请暂停全系统升级、应用更新、镜像拉取和整盘刷写。原有 U-Boot 已能启动目标内核，迁移时予以保留。后续如需更新 U-Boot，请单独评估将引导器写入引导区的操作。

## 准备维护连接

接通有线网络后，在保持 Wi-Fi 连接的情况下，通过设备的有线 IP 地址建立独立的 SSH 会话，以确认现有防火墙允许该连接。记录有线地址并保存本指南。安装和重启期间，请使用不依赖待升级设备上的代理、隧道或其他应用的管理连接。

以下准备和安装命令均在**待升级设备的 root Bash** 中执行。准备阶段需要网络连接。安装阶段使用本地软件包，由 systemd 独立执行。

先执行以下命令核对设备的起始状态。

```bash
uname -r
dpkg-query -W -f='${binary:Package}\t${Version}\n' \
  linux-image-edge-rockchip64 linux-dtb-edge-rockchip64 armbian-bsp-cli-w132d-edge
findmnt --target /
findmnt --target /boot
lsblk -o NAME,START,SIZE,FSTYPE,MOUNTPOINTS /dev/mmcblk0
dpkg --audit
df -h / /boot
```

起始版本和分区布局须与上表一致，且 `dpkg --audit` 应无输出。安装文件、参考文件和新内核需要在 `/` 预留至少 2 GiB 空间，在 `/boot` 预留至少 220 MiB 空间。准备完成后至安装结束前，请暂停其他软件包的安装、卸载及更新。

## 下载固定版本

使用新的工作目录。命令生成的文件均在待升级设备上本地保存。

```bash
set -euo pipefail
WORK=/root/w132d-upgrade
VERSION=20261128.46139506727.1
URL="https://github.com/zte-cloud-computer/w132d-armbian/releases/download/v$VERSION"
mkdir "$WORK"
mkdir -p "$WORK"/{release,payload,reference,cache/partial,lists/partial,offline-lists/partial,empty.d}
cd "$WORK/release"
curl --fail --location "$URL/SHA256SUMS" -o SHA256SUMS
for name in manifest.json packages.json \
  "linux-image-edge-rockchip64_${VERSION}_arm64.deb" \
  "linux-dtb-edge-rockchip64_${VERSION}_arm64.deb" \
  "armbian-bsp-cli-w132d-edge_${VERSION}_arm64.deb"; do
  curl --fail --location "$URL/$name" -o "$name"
done
sha256sum --check --ignore-missing SHA256SUMS
python3 - <<'PY'
import json
from pathlib import Path
manifest = json.loads(Path('manifest.json').read_text())
assert manifest['version'] == '20261128.46139506727.1'
assert manifest['channel'] == 'stable'
assert manifest['project_commit'] == '9922e1e085a4dd86eca1a18135db12e5c04a92b4'
assert manifest['linux']['tag'] == 'v7.3.6'
PY
```

所有已下载文件均须通过校验。`--ignore-missing` 只跳过清单中本流程未下载的其他 Release 附件。

## 解析并下载依赖

为准备阶段配置独立的 APT 软件源、索引和缓存目录。APT 根据待升级设备的实际 dpkg 状态解析依赖，并保留现有 APT 配置。

```bash
cat > "$WORK/debian.sources" <<'EOF'
Types: deb
URIs: https://deb.debian.org/debian
Suites: trixie trixie-updates
Components: main
Architectures: arm64
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg

Types: deb
URIs: https://security.debian.org/debian-security
Suites: trixie-security
Components: main
Architectures: arm64
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg
EOF
touch "$WORK/empty.list" "$WORK/empty.preferences"
cat > "$WORK/prepare.conf" <<EOF
Dir::Etc::parts "$WORK/empty.d";
Dir::Etc::main "$WORK/empty.conf";
Dir::Etc::sourcelist "$WORK/debian.sources";
Dir::Etc::sourceparts "$WORK/empty.d";
Dir::Etc::preferences "$WORK/empty.preferences";
Dir::Etc::preferencesparts "$WORK/empty.d";
Dir::State::lists "$WORK/lists";
Dir::Cache::archives "$WORK/cache";
Dir::Cache::pkgcache "";
Dir::Cache::srcpkgcache "";
Acquire::Languages "none";
EOF
cp /var/lib/dpkg/status "$WORK/status-before"
PREP=(env APT_CONFIG="$WORK/prepare.conf" apt-get --no-install-recommends --no-remove)
"${PREP[@]}" update
"${PREP[@]}" --simulate install "$WORK"/release/*.deb | tee "$WORK/prepare-plan.txt"
```

**下载前须审阅模拟结果。** 本次事务应仅升级上述三个项目软件包，并安装缺少的依赖。实测事务为 **升级 3 个、新装 11 个、删除 0 个软件包**。其他设备的依赖状态可能不同，须逐项核对事务内容。

确认事务内容符合上述范围后，执行以下准备命令。

```bash
"${PREP[@]}" --download-only --yes install "$WORK"/release/*.deb
cp "$WORK"/release/*.deb "$WORK/payload/"
find "$WORK/cache" -maxdepth 1 -type f -name '*.deb' -exec cp -t "$WORK/payload" {} +
for deb in "$WORK"/release/*.deb; do
  dpkg-deb --extract "$deb" "$WORK/reference"
done
cp "$WORK/prepare.conf" "$WORK/offline.conf"
sed -i \
  -e "s|$WORK/debian.sources|$WORK/empty.list|" \
  -e "s|$WORK/lists|$WORK/offline-lists|" \
  "$WORK/offline.conf"
```

`reference/` 保存从已校验发布包中解出的参考文件。下载阶段，APT 通过 Debian 签名索引核验依赖包。离线阶段通过本地文件摘要检查安装文件的完整性。

## 建立离线安装入口

执行以下完整代码块以创建安装脚本。脚本会检查初始状态及安装文件，临时阻止遵循 `policy-rc.d` 的软件包服务操作，并在安装后校验启动文件。安装保留原有 extlinux 参数和引导区，重启由管理员手动执行。

```bash
cat > "$WORK/install.sh" <<'SH'
#!/bin/bash
set -Eeuo pipefail
BASE=$(cd -- "$(dirname -- "$0")" && pwd)
STATE="$BASE/state"
VERSION=20261128.46139506727.1
KERNEL=7.3.6-edge-rockchip64
OLD_VERSION=26.11.0-trunk.20260911.15
PACKAGES=(linux-image-edge-rockchip64 linux-dtb-edge-rockchip64 armbian-bsp-cli-w132d-edge)
UNITS=(w132d-wireless w132d-ble-remote w132d-ir-keymap w132d-led-status w132d-soft-standby)

[[ $EUID == 0 && $(uname -m) == aarch64 ]]
[[ $(uname -r) == 7.2.5-edge-rockchip64 ]]
[[ $(findmnt -n -o SOURCE /) == /dev/mmcblk0p3 ]]
[[ $(findmnt -n -o SOURCE /boot) == /dev/mmcblk0p2 ]]
[[ $(findmnt -n -o FSTYPE /boot) == vfat ]]
[[ $(cat /sys/class/block/mmcblk0p1/start) == 16384 ]]
[[ $(cat /sys/class/block/mmcblk0p1/size) == 8192 ]]
[[ $(cat /sys/class/block/mmcblk0p2/start) == 24576 ]]
[[ $(cat /sys/class/block/mmcblk0p2/size) == 1048576 ]]
[[ $(cat /sys/class/block/mmcblk0p3/start) == 1073152 ]]
for package in "${PACKAGES[@]}"; do
  [[ $(dpkg-query -W -f='${Version}' "$package") == "$OLD_VERSION" ]]
done
for unit in "${UNITS[@]}"; do
  [[ $(systemctl is-enabled "$unit.service") == enabled ]]
done
[[ -z $(dpkg --audit) ]]
cmp /var/lib/dpkg/status "$BASE/status-before"
cd "$BASE"
sha256sum --check FILES.SHA256
mkdir "$STATE"
exec > >(tee -a "$STATE/install.log") 2>&1
trap 'echo "安装失败，行号：$LINENO；请检查日志，设备未自动重启。"' ERR
cp /boot/extlinux/extlinux.conf "$STATE/extlinux.conf"
findmnt -n -o UUID / > "$STATE/root-uuid-before"
dd if=/dev/mmcblk0 bs=512 count=24576 status=none | sha256sum > "$STATE/boot-prefix-before.sha256"
systemctl stop apt-daily.timer apt-daily-upgrade.timer
for unit in apt-daily.service apt-daily-upgrade.service; do
  if systemctl is-active --quiet "$unit"; then
    echo "$unit 仍在运行，本次没有安装软件包。"
    exit 1
  fi
done

# APT 的 --no-download 仍要求缓存中已有全部 deb；模拟安装不能验证这一点。
cp "$BASE"/payload/*.deb "$BASE/cache/"
APT=(env APT_CONFIG="$BASE/offline.conf" apt-get --no-download --no-remove
  --no-install-recommends -o Dpkg::Options::=--force-confold)
DEBS=("$BASE"/payload/*.deb)
"${APT[@]}" --simulate install "${DEBS[@]}" | tee "$STATE/offline-plan.txt"

POLICY=/usr/sbin/policy-rc.d
HAD_POLICY=no
if [[ -e "$POLICY" || -L "$POLICY" ]]; then
  cp -a "$POLICY" "$STATE/policy-rc.d.original"
  HAD_POLICY=yes
fi
cleanup() {
  local rc=$?
  rm -f "$POLICY"
  if [[ $HAD_POLICY == yes ]]; then
    cp -a "$STATE/policy-rc.d.original" "$POLICY"
  fi
  if [[ $rc != 0 ]]; then
    echo "安装未完成；先检查 $STATE/install.log，不要直接重跑或重启。"
  fi
  exit "$rc"
}
trap cleanup EXIT
rm -f "$POLICY"
printf '#!/bin/sh\nexit 101\n' > "$POLICY"
chmod 755 "$POLICY"
export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l

# 只移除指向旧 /etc unit 的启用链接，不停止正在运行的服务。
for unit in "${UNITS[@]}"; do
  link="/etc/systemd/system/multi-user.target.wants/$unit.service"
  if [[ -L "$link" && $(readlink "$link") == "/etc/systemd/system/$unit.service" ]]; then
    rm "$link"
  fi
done
"${APT[@]}" --yes install "${DEBS[@]}"

# 恢复固定版本的源、pin 和公钥，再把 BSP 内置的地址切到改名后的 Pages。
for path in etc/apt/sources.list.d/w132d.sources \
  etc/apt/sources.list.d/w132d-experimental.sources \
  etc/apt/preferences.d/w132d-kernel \
  usr/share/keyrings/w132d-archive-keyring.gpg; do
  install -D -m 0644 "$BASE/reference/$path" "/$path"
done
sed -i 's#^URIs: .*#URIs: https://zte-cloud-computer.github.io/w132d-armbian#' \
  /etc/apt/sources.list.d/w132d{,-experimental}.sources
for unit in "${UNITS[@]}"; do
  [[ -f "/usr/lib/systemd/system/$unit.service" ]]
  systemctl enable --force "$unit.service"
done
systemctl daemon-reload
cp "$STATE/extlinux.conf" /boot/extlinux/extlinux.conf

cmp /boot/Image "$BASE/reference/boot/vmlinuz-$KERNEL"
cmp /boot/dtb/rockchip/rk3528-w132d.dtb \
  "$BASE/reference/boot/dtb-$KERNEL/rockchip/rk3528-w132d.dtb"
[[ -d "/lib/modules/$KERNEL" ]]
lsinitramfs "/boot/initrd.img-$KERNEL" > "$STATE/initramfs-files.txt"
grep -Fq "$KERNEL" "$STATE/initramfs-files.txt"
python3 - "$KERNEL" <<'PY'
import hashlib
from pathlib import Path
import sys
with Path('/boot/uInitrd').open('rb') as stream:
    assert stream.read(4) == bytes.fromhex('27051956'), 'uInitrd 格式不符'
    stream.seek(64)
    wrapped = hashlib.file_digest(stream, 'sha256').hexdigest()
with Path('/boot/initrd.img-' + sys.argv[1]).open('rb') as stream:
    assert wrapped == hashlib.file_digest(stream, 'sha256').hexdigest(), 'initramfs 不匹配'
PY
for package in "${PACKAGES[@]}"; do
  [[ $(dpkg-query -W -f='${Version}' "$package") == "$VERSION" ]]
done
[[ -z $(dpkg --audit) ]]
findmnt -n -o UUID / > "$STATE/root-uuid-after"
cmp "$STATE/root-uuid-before" "$STATE/root-uuid-after"
dd if=/dev/mmcblk0 bs=512 count=24576 status=none | sha256sum > "$STATE/boot-prefix-after.sha256"
cmp "$STATE/boot-prefix-before.sha256" "$STATE/boot-prefix-after.sha256"
sync
printf 'version=%s\nkernel=%s\n' "$VERSION" "$KERNEL" > "$STATE/SUCCESS"
echo '安装和启动文件检查完成。请确认任务成功后手动重启。'
SH
```

与实测起始状态一致，此脚本要求五个板级服务原本均处于 `enabled` 状态。若其中有服务已被管理员禁用，请先按现有服务策略调整迁移流程。

记录本次安装文件的摘要，并再次模拟离线安装。

```bash
cd "$WORK"
find payload reference -type f -print0 | sort -z | xargs -0 sha256sum > FILES.SHA256
sha256sum install.sh offline.conf status-before >> FILES.SHA256
sha256sum --check FILES.SHA256
cp "$WORK"/payload/*.deb "$WORK/cache/"
env APT_CONFIG="$WORK/offline.conf" apt-get \
  --no-download --no-remove --no-install-recommends --simulate \
  install "$WORK"/payload/*.deb
```

确认离线事务仍只涉及三个项目包及新增依赖。本地材料中的 `status-before`、事务日志和配置状态仅用于本机迁移审阅。

## 执行安装

确认有线 SSH 会话仍然可用后，通过以下命令提交独立的 systemd 任务。

```bash
systemd-run --unit=w132d-legacy-upgrade \
  --property=Type=oneshot --property=RemainAfterExit=yes \
  --property=TimeoutStartSec=infinity \
  /bin/bash /root/w132d-upgrade/install.sh
```

任务提交后由 systemd 管理，终端断开时仍会继续执行。使用以下命令查询日志和最终结果。

```bash
journalctl -u w132d-legacy-upgrade -b --no-pager -n 100
systemctl show w132d-legacy-upgrade -p Result -p ExecMainStatus
cat /root/w132d-upgrade/state/SUCCESS
dpkg --audit
```

只有 `Result=success`、`ExecMainStatus=0`、存在正确版本的 `SUCCESS` 且 `dpkg --audit` 无输出时，才手动执行 `reboot`。重启前 `uname -r` 仍显示旧内核是正常现象。

脚本退出时会恢复原有的 `policy-rc.d`。此机制只约束遵循该策略的软件包维护脚本，安装期间 SSH 连接仍可能中断。APT 定时任务在安装期间暂停，重启后按原有启用状态恢复。

安装失败时，请先检查日志及软件包状态，再决定恢复方式。重新执行脚本或使用 `apt --fix-broken install` 前，须确认实际的软件包状态及预期变更。若 `state/` 已存在，脚本会中止以保留首次执行记录，请保留该目录用于排查。

实测中，APT 缓存未填充时，离线事务模拟通过，但实际安装报错 `Internal Error, Pathname to install is not absolute`。上述流程会将所有 `.deb` 文件复制至 APT 配置指定的 `cache/` 目录。此步骤为实际安装所必需，安装是否成功应以执行结果为准。

## 重启后验收

通过设备的有线 IP 地址重新登录，执行以下命令核验升级结果。

```bash
uname -r
dpkg-query -W -f='${binary:Package}\t${Version}\t${Status}\n' \
  linux-image-edge-rockchip64 linux-dtb-edge-rockchip64 armbian-bsp-cli-w132d-edge
dpkg --audit
systemctl --failed --no-pager
apt update
apt-cache policy linux-image-edge-rockchip64 linux-dtb-edge-rockchip64 \
  armbian-bsp-cli-w132d-edge linux-u-boot-w132d-edge
```

内核版本应为 `7.3.6-edge-rockchip64`。三个项目软件包的版本均应为 `20261128.46139506727.1`，状态均应为 `install ok installed`。`dpkg --audit` 应无输出。请逐项检查失败的服务，并验证已部署应用的实际请求及数据访问。

APT 应能正常读取 W132D stable 源，experimental 源应保持禁用。项目 stable 包的优先级应为 990，其他来源的同类板级内核应受 APT 优先级规则限制。若其他配置文件仍声明旧项目源或覆盖这些规则，请逐项修正相应条目。

迁移完成后，待升级列表中仍可能包含本次操作范围之外的软件包，例如 U-Boot。请完成业务验收后再安排日常系统更新。判断 U-Boot 实际是否已更新时，应核验引导区，软件包版本仅供参考。

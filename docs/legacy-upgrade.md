# 旧实验镜像原地升级

本文记录从旧实验镜像迁移到 stable 的手工路径。升级沿用原分区、文件系统 UUID 和 U-Boot，安装新内核、配套 DTB、BSP 及其新增依赖。

升级前建议使用 RKDevTool 进行备份。

实机验证覆盖下表中的版本组合和迁移结果。原操作在另一台 Linux 上根据设备的包状态准备离线材料；本文将材料准备整理为直接在待升级设备上解析、下载依赖，后续安装仍离线执行。本文命令经过静态审阅，整理后的整套步骤尚未在另一台设备上重跑。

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

原系统使用 `/dev/mmcblk0` 的三分区布局：p1 从扇区 16384 开始，长度 8192 扇区；p2 从扇区 24576 开始，长度 1048576 扇区，挂载为 FAT `/boot`；p3 从扇区 1073152 开始，挂载为 ext4 `/`。扇区大小为 512 字节。

其他起始版本、分区布局和 fnOS 不属于本次实测范围。本文固定上述 Release，不能直接替换成 Latest 或其他包版本。

本流程只升级以下三个项目包及缺少的依赖：

- `linux-image-edge-rockchip64`
- `linux-dtb-edge-rockchip64`
- `armbian-bsp-cli-w132d-edge`

应用、容器及其数据目录沿用原系统。安装期间不执行全系统升级、应用更新、镜像拉取或整盘刷写。旧 U-Boot 已能启动目标内核，本次保留；更新 U-Boot 软件包和实际写入引导区是不同操作，后者应单独评估。

## 准备维护连接

接通有线网络，确认设备有线地址能够通过 SSH 登录，并确认现有防火墙允许该连接。不要通过关闭 Wi-Fi 来验证，也不要假设新接入的有线接口已经放行。记录地址并保留本操作单，安装和重启期间不要依赖设备上运行的代理、隧道或其他应用来继续操作。

以下准备和安装命令均在**待升级设备的 root Bash** 中执行。准备阶段需要联网；安装阶段使用本地软件包，交给 systemd 独立执行。

先查看起始状态：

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

起始版本和布局须与上表一致，`dpkg --audit` 应无输出。为安装材料、解包参考文件和新内核留出空间：`/` 至少 2 GiB，`/boot` 至少 220 MiB。准备完成到安装之间，不再安装、卸载或更新其他软件包。

## 下载固定版本

使用新的工作目录；命令中涉及的文件均保存在设备本地，不需要提交仓库。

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

所有已下载文件均须通过校验。`--ignore-missing` 只跳过清单中本流程未下载的其他发布附件。

## 解析并下载依赖

为准备阶段建立独立的 APT 源、索引和缓存目录。仍读取设备真实的 dpkg 状态，避免按另一台机器的包状态解析依赖；不改写设备现有 APT 配置。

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

**先审阅模拟结果，再执行下载。** 事务应只升级上述三个项目包，并安装缺少的依赖；不应删除软件包，也不应升级其他已安装包。已完成的迁移事务为 **3 个升级、11 个新装、0 个删除**；另一台设备已有的依赖可能不同，不能只比较包数。

确认事务符合范围后：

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

`reference/` 是由已校验的发布包解出的参考文件，不会直接覆盖系统。APT 下载阶段通过 Debian 签名索引核验依赖包；之后的离线步骤使用本地文件摘要检查材料是否变化。

## 建立离线安装入口

将以下完整代码块写入安装脚本。它检查起点和材料，暂时阻止遵循 `policy-rc.d` 的软件包服务操作，安装后校验启动文件，保留原 extlinux 参数及引导区，且不会自动重启。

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

此入口限定五个板级服务原本均为 enabled，与实测起点一致；如果自行禁用过其中某项，须先按自己的服务策略调整流程，不能为了通过检查重新启用它。

固定本次安装所用材料，再做一次离线依赖模拟：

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

确认有线 SSH 仍然可用后，提交独立的 systemd 任务：

```bash
systemd-run --unit=w132d-legacy-upgrade \
  --property=Type=oneshot --property=RemainAfterExit=yes \
  --property=TimeoutStartSec=infinity \
  /bin/bash /root/w132d-upgrade/install.sh
```

提交后终端断开不会取消任务。查看日志和最终结果：

```bash
journalctl -u w132d-legacy-upgrade -b --no-pager -n 100
systemctl show w132d-legacy-upgrade -p Result -p ExecMainStatus
cat /root/w132d-upgrade/state/SUCCESS
dpkg --audit
```

只有 `Result=success`、`ExecMainStatus=0`、存在正确版本的 `SUCCESS` 且 `dpkg --audit` 无输出时，才手动执行 `reboot`。重启前 `uname -r` 仍显示旧内核是正常现象。

脚本退出时恢复原来的 `policy-rc.d`。这只能约束遵循该机制的软件包维护脚本，不能保证连接始终不中断。APT 定时任务在安装期间暂停，重启后按原有 enabled 状态恢复。

安装失败时先检查日志和软件包状态，不直接重复执行，不盲目运行 `apt --fix-broken install`。`state/` 已存在时脚本会停止，避免覆盖第一次执行的记录。不要仅为重跑而删除该目录。

实测中遇到过 `Internal Error, Pathname to install is not absolute`：离线事务模拟通过，但实际安装因 APT 缓存未填充而停止。上面的流程已将全部 deb 显式复制到配置对应的 `cache/`，不能省略该步骤，也不能以模拟成功代替实际安装结果。

## 重启后验收

使用有线地址重新登录并执行：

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

内核应为 `7.3.6-edge-rockchip64`，三个项目包均为 `20261128.46139506727.1` 且状态为 `install ok installed`。`dpkg --audit` 应无输出；失败的服务逐项检查，并按自己部署的应用验证实际请求和数据访问。

APT 应能正常读取 W132D stable，experimental 保持禁用。项目 stable 包优先级应为 990，其他来源的同类板级内核受 pin 限制。原有其他配置文件如果重复声明旧项目源或覆盖这些规则，需要逐项清理，不能删除整个 APT 配置目录。

出现待升级的软件包不代表本次迁移失败。特别是 U-Boot，此流程保留旧版本，它仍可能出现在待升级列表中。先完成业务验收，再单独安排日常系统更新；软件包版本也不能单独证明盘上的 U-Boot 已经被更新。

#!/bin/sh
# Quoted hooks are expanded later by mmdebstrap and the target chroot.
# shellcheck disable=SC2016
set -eu

# rpi-incusd-zabbly / Debian Trixie / arm64 / ZFS.
# Input: one absolute, real, writable, empty target directory.
# The builder prepares dependencies and native arm64 execution first.
# This recipe owns packages, system configuration and native package operations.
# The builder-side common cleanup owns approved identity/state cleanup.
# It never creates an image, archives the result or mounts host kernel materials.
# The caller must wait for successful completion before validation or archiving.

usage()
{
    cat <<'EOF'
Usage:
  recipe.sh TARGET_ROOT
  recipe.sh --help

Build the rpi-incusd-zabbly Debian Trixie arm64 rootfs in TARGET_ROOT.
Run as root with mmdebstrap and Debian archive keys already installed.
TARGET_ROOT must be an absolute, real, writable, empty directory.
The recipe accepts no other arguments and does not install builder dependencies.

Success means that mmdebstrap, target-kernel/ZFS checks and final cleanup passed.
The caller owns the build directory, archive, logs and failure recovery.
A failed target directory must not be reused as a successful rootfs.
EOF
}

die()
{
    printf '[RPI-INCUSD-ZABBLY][ERR] %s\n' "${1:-unknown error}" >&2
    exit "${2:-1}"
}

need_cmd()
{
    command -v "$1" >/dev/null 2>&1 ||
        die "required command not found: $1" 90
}

if [ "$#" -eq 1 ]; then
    case "$1" in -h|--help) usage; exit 0 ;; esac
fi
[ "$#" -eq 1 ] || die 'expected exactly one TARGET_ROOT argument; see --help' 2
TARGET_ROOT=$1
case "${TARGET_ROOT}" in
    /*) : ;;
    *) die 'TARGET_ROOT must be an absolute path' 2 ;;
esac
while [ "${TARGET_ROOT}" != / ] && [ "${TARGET_ROOT%/}" != "${TARGET_ROOT}" ]; do
    TARGET_ROOT=${TARGET_ROOT%/}
done

need_cmd id
need_cmd realpath
need_cmd find
need_cmd cat
need_cmd install
need_cmd rm
need_cmd python3
need_cmd chroot
need_cmd awk
need_cmd mktemp

# Builder-side common implementation; never installed in the target.
RECIPE_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
ROOTFS_CLEANUP=$(realpath -e -- "$RECIPE_DIR/../../../../scripts/rootfs-cleanup.py")
export ROOTFS_CLEANUP
ZABBLY_KEY="$RECIPE_DIR/zabbly.asc"
[ -s "$ZABBLY_KEY" ] || die "missing Zabbly signing key" 90
export ZABBLY_KEY

[ "$(id -u)" -eq 0 ] || die 'this recipe must run as root' 1

if [ -L "${TARGET_ROOT}" ] || [ ! -d "${TARGET_ROOT}" ] || [ ! -w "${TARGET_ROOT}" ]; then
    die 'TARGET_ROOT must be a real writable directory' 5
fi
# Preserve trailing newlines in a legal directory name while canonicalizing.
TARGET_RESOLVED=$(realpath -e -- "${TARGET_ROOT}" && printf '.') ||
    die 'cannot resolve TARGET_ROOT' 5
TARGET_ROOT=${TARGET_RESOLVED%?}
TARGET_ROOT=${TARGET_ROOT%"
"}
[ "${TARGET_ROOT}" != / ] || die 'TARGET_ROOT must not resolve to /' 5
TARGET_CONTENTS=$(find "${TARGET_ROOT}" -mindepth 1 -maxdepth 1 -printf x) ||
    die 'cannot inspect TARGET_ROOT' 5
[ -z "${TARGET_CONTENTS}" ] || die 'TARGET_ROOT must be empty, including hidden entries' 5
unset TARGET_CONTENTS TARGET_RESOLVED

# Grant mutation only for this newly validated, exclusive build tree.
ROOTFS_CLEANUP_LEASE=$(mktemp /tmp/rootfs-cleanup-lease.XXXXXXXX)
trap 'rm -f -- "$ROOTFS_CLEANUP_LEASE"' 0
printf '%s' "$TARGET_ROOT" > "$ROOTFS_CLEANUP_LEASE"
export ROOTFS_CLEANUP_LEASE

# Keep mmdebstrap in the foreground. POSIX sh waits for that command before
# executing a signal trap, so the recipe cannot exit while its build still runs.
# The caller must not remove the target while mmdebstrap is still writing.
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

set -x
export DEBIAN_FRONTEND=noninteractive
printf '[RPI-INCUSD-ZABBLY 1/3] Checking builder prerequisites\n'
need_cmd mmdebstrap
need_cmd apt-get
apt-get --version
[ "$(dpkg --print-architecture)" = arm64 ] || die 'native arm64 builder required' 95

# Target packages: keep this list in the recipe, one package per line.
PACKAGES='init
systemd
systemd-sysv
dbus
netbase
iproute2
curl
sudo
tzdata
locales
dialog
apt-utils
ca-certificates
autofs
nfs-common
ifupdown
systemd-timesyncd
zstd
xz-utils
lz4
bzip2
gzip
iputils-ping
procps
ethtool
xfsprogs
btrfs-progs
bcache-tools
smartmontools
mdadm
lvm2
thin-provisioning-tools
ceph-common
nbd-client
open-iscsi
systemd-zram-generator
busybox-static
rsync
rsyslog
openssh-server
incus-base
apparmor
apparmor-utils
linux-image-arm64
linux-headers-arm64
firmware-misc-nonfree
dpkg-dev
dracut
dracut-network
i2c-tools
zfsutils-linux
zfs-dkms
zfs-zed'

printf '[RPI-INCUSD-ZABBLY 2/3] 运行 mmdebstrap：%s\n' "${TARGET_ROOT}"

mmdebstrap \
  --mode=root \
  --format=directory \
  --architectures=arm64 \
  --variant=minbase \
  --components=main,contrib,non-free,non-free-firmware \
  --include="${PACKAGES}" \
  --setup-hook='
    set -eux
    # [APT/ZFS] Persistent source-family admission, before package selection.
    install -D -o 0 -g 0 -m 0644 /dev/stdin "$1/etc/apt/preferences.d/05_zfs-series" <<EOF
# Admit OpenZFS 2.4.x maintenance releases.
Package: src:zfs-linux:any
Pin: source-version 2.4.*
Pin-Priority: 100

# Reject unapproved OpenZFS release series.
Package: src:zfs-linux:any
Pin: version *
Pin-Priority: -1
EOF
    install -D -o 0 -g 0 -m 0644 /dev/stdin "$1/etc/apt/preferences.d/99_backports-policy" <<EOF
# Reject unapproved Backports packages.
Package: *
Pin: release n=trixie-backports
Pin-Priority: -1
EOF
  ' \
  --setup-hook='
    set -eux
    # [INCUS] Scoped Zabbly 6.0 LTS repository; key copied from the reviewed recipe.
    install -D -o 0 -g 0 -m 0644 "$ZABBLY_KEY" "$1/etc/apt/keyrings/zabbly.asc"
    # mmdebstrap initially invokes host APT outside the target chroot.
    # Embed the reviewed key for bootstrap so no host keyring path is needed.
    {
        cat <<EOF
Enabled: yes
Types: deb
URIs: https://pkgs.zabbly.com/incus/lts-6.0
Suites: trixie
Components: main
Architectures: arm64
Signed-By:
EOF
        sed -e "s/^$/./" -e "s/^/ /" "$ZABBLY_KEY"
    } > "$1/etc/apt/sources.list.d/zabbly-incus-lts-6.0.sources"
    chmod 0644 "$1/etc/apt/sources.list.d/zabbly-incus-lts-6.0.sources"
    install -D -o 0 -g 0 -m 0644 /dev/stdin "$1/etc/apt/preferences.d/zabbly-incus" <<EOF
Package: incus-base incus-client
Pin: origin pkgs.zabbly.com
Pin-Priority: 700

Package: *
Pin: origin pkgs.zabbly.com
Pin-Priority: -1
EOF
  ' \
  --setup-hook='
    set -eux
    # [BUILD] Temporary service-start policy; removed by recipe finalization after mmdebstrap.
    # Block service starts during image build (postinst)
    install -D -o 0 -g 0 -m 0755 /dev/stdin "$1/usr/sbin/policy-rc.d" <<EOF
#!/bin/sh
exit 101
EOF
  ' \
  --setup-hook='
    set -eux
    # [SECURITY] access control / hardening
    install -D -o 0 -g 0 -m 0440 /dev/stdin "$1/etc/sudoers.d/00-sudo-nopasswd" <<EOF
%sudo ALL=(ALL:ALL) NOPASSWD:ALL
EOF

    install -D -o 0 -g 0 -m 0644 /dev/stdin "$1/etc/ssh/sshd_config.d/override.conf" <<EOF
PermitRootLogin no
KbdInteractiveAuthentication no
PasswordAuthentication no
#UsePAM no
EOF
  ' \
  --setup-hook='
    set -eux
    # Kernel modules / initramfs boot path
    install -D -o 0 -g 0 -m 0644 /dev/stdin "$1/etc/modules-load.d/nbd.conf" <<EOF
nbd
EOF

    install -D -o 0 -g 0 -m 0644 /dev/stdin "$1/etc/modules-load.d/overlay.conf" <<EOF
overlay
EOF

    install -D -o 0 -g 0 -m 0644 /dev/stdin "$1/etc/modules-load.d/usbip.conf" <<EOF
usbip_core
usbip_host
vhci_hcd
EOF

    install -D -o 0 -g 0 -m 0644 /dev/stdin "$1/etc/modprobe.d/99-nbd-max.conf" <<EOF
options nbd nbds_max=1
EOF

    install -D -o 0 -g 0 -m 0644 /dev/stdin "$1/etc/dracut.conf.d/90-universal-network.conf" <<EOF
hostonly="no"
hostonly_cmdline="no"
add_dracutmodules+=" systemd-networkd network nfs nbd kernel-network-modules shutdown "
omit_dracutmodules+=" network-legacy network-manager connman busybox "
add_drivers+=" bridge bonding 8021q virtio_net virtio_pci nbd xfs btrfs ext4 "
install_items+=" /etc/modprobe.d/99-nbd-max.conf "
include_src+=(/etc/dracut.conf.d/universal-network/10-explicit-ip.conf)
include_target+=(/etc/systemd/network/zzzz-dracut-default.network.d/10-explicit-ip.conf)
include_src+=(/etc/dracut.conf.d/universal-network/90-dracut-ipv4.conf)
include_target+=(/etc/systemd/system/systemd-networkd-wait-online.service.d/90-dracut-ipv4.conf)
show_modules="yes"
EOF
    # Keep generic ip=dhcp available while disabling implicit DHCP on devices
    # that do not match any command-line generated configuration.
    install -D -o 0 -g 0 -m 0644 /dev/stdin "$1/etc/dracut.conf.d/universal-network/10-explicit-ip.conf" <<EOF
[Link]
Unmanaged=yes
EOF
    # An unnumbered uplink of a VLAN must not block an IPv4-ready VLAN.
    install -D -o 0 -g 0 -m 0644 /dev/stdin "$1/etc/dracut.conf.d/universal-network/90-dracut-ipv4.conf" <<EOF
[Service]
ExecStart=
ExecStart=/usr/lib/systemd/systemd-networkd-wait-online --any --ipv4
EOF

    install -D -o 0 -g 0 -m 0644 /dev/stdin "$1/etc/systemd/zram-generator.conf.d/10-zram.conf" <<EOF
[zram0]
zram-size = ram / 2
compression-algorithm = zstd
swap-priority = 100
fs-type = swap
EOF
  ' \
  --setup-hook='
    set -eux
    # [SYSTEMD] user-space systemd behavior
    install -D -o 0 -g 0 -m 0644 /dev/stdin "$1/etc/systemd/journald.conf.d/disable.conf" <<EOF
[Journal]
Storage=volatile
ForwardToSyslog=no
Compress=no
EOF
  ' \
  --customize-hook='
    set -eux
    chroot "$1" sh -euxs <<'"'"'EOF'"'"'
export DEBIAN_FRONTEND=noninteractive
# [LOCALE] Generate and configure the target locale.
sed -i "s/^[# ]*en_US\.UTF-8 UTF-8$/en_US.UTF-8 UTF-8/" /etc/locale.gen
dpkg-reconfigure --frontend=noninteractive locales
update-locale --reset LANG=en_US.UTF-8

# [TIMEZONE] Use the canonical timezone identifier.
ln -sfn /usr/share/zoneinfo/America/New_York /etc/localtime
dpkg-reconfigure -f noninteractive tzdata
EOF
  ' \
  --customize-hook='
    set -eux
    # Directory layout only: no FAT, boot partition or instance cmdline policy.
    install -d -o 0 -g 0 -m 0755 "$1/boot/firmware"
    chroot "$1" sh -euxs <<'"'"'EOF'"'"'
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends raspi-firmware
EOF
  ' \
  --customize-hook='
    set -eux
    chroot "$1" sh -euxs <<'"'"'EOF'"'"'
export DEBIAN_FRONTEND=noninteractive
if ! id -u silicat >/dev/null 2>&1; then
    adduser --uid 1000033 --disabled-password --no-create-home --gecos "" silicat
fi

# Check command results separately: POSIX sh has no portable pipefail.
user_groups=$(id -nG silicat)
case " ${user_groups} " in
    *" sudo "*) : ;;
    *) usermod -a -G sudo silicat ;;
esac

root_status=$(passwd -S root)
# passwd -S returns whitespace-separated fields; the second field is the state.
set -f
set -- ${root_status}
[ "$#" -ge 2 ]
if [ "$2" != "L" ]; then
    passwd -dl root
fi
set +f
visudo -cf /etc/sudoers
EOF
  ' \
  --customize-hook='
    set -eux
    # Package installation has finished; keep the target-native keyring reference.
    # The bootstrap source used the same key embedded in the DEB822 record.
    sed -i "/^Signed-By:/,\$c\\Signed-By: /etc/apt/keyrings/zabbly.asc 4EFC590696CB15B87C73A3AD82CC8797C838DCFD" \
        "$1/etc/apt/sources.list.d/zabbly-incus-lts-6.0.sources"

    # [SYSTEMD] service policy (template defaults): always delete wants first, then mask
    rm -f -- "$1/etc/systemd/system/multi-user.target.wants/rsyslog.service"
    install -d -o 0 -g 0 -m 0755 "$1/etc/systemd/system"
    ln -sf /dev/null "$1/etc/systemd/system/rsyslog.service"

    # Preserve the original masks even though guest-agent packages are absent.
    rm -f -- "$1/etc/systemd/system/multi-user.target.wants/qemu-guest-agent.service" \
        "$1/etc/systemd/system/multi-user.target.wants/open-vm-tools.service"
    ln -sf /dev/null "$1/etc/systemd/system/qemu-guest-agent.service"
    ln -sf /dev/null "$1/etc/systemd/system/open-vm-tools.service"

    # SMART monitoring activation is deferred to instance initialization; keep native links.
    ln -sf /dev/null "$1/etc/systemd/system/smartmontools.service"

    # ZED activation is deferred to instance initialization; keep native wants.
    ln -sf /dev/null "$1/etc/systemd/system/zfs-zed.service"

    # Keep Incus inactive; discard its local state in the final cleanup hook.
    ln -sf /dev/null "$1/etc/systemd/system/incus.service"
    ln -sf /dev/null "$1/etc/systemd/system/incus.socket"
    ln -sf /dev/null "$1/etc/systemd/system/incus-user.socket"
    ln -sf /dev/null "$1/etc/systemd/system/incus-user.service"
    ln -sf /dev/null "$1/etc/systemd/system/incus-startup.service"
    ln -sf /dev/null "$1/etc/systemd/system/incus-lxcfs.service"
  ' \
  --customize-hook='
    set -eux
    chroot "$1" sh -euxs <<'"'"'EOF'"'"'
export DEBIAN_FRONTEND=noninteractive

# Both updates are required and run while policy-rc.d is still present.
update-ca-certificates
apt-get --error-on=any update

# Package cleanup is required; every producer is checked without a pipeline.
apt-get autoremove --purge -y
rc_list=$(mktemp /tmp/rootfs-rc.XXXXXX)
dpkg -l > "${rc_list}"
awk "/^rc/ {print \$2}" "${rc_list}" > "${rc_list}.names"
xargs -r dpkg -P < "${rc_list}.names"
rm -f -- "${rc_list}" "${rc_list}.names"
# Verify the installed Incus LTS packages against the authenticated repository
# while the APT indexes still exist. incus-client is a dependency, not an explicit package.
for package in incus-base incus-client; do
    status=$(dpkg-query -W -f="\${db:Status-Status}" "$package")
    [ "$status" = installed ]
    version=$(dpkg-query -W -f="\${Version}" "$package")
    case "$version" in
        1:6.0.*-debian13-*) : ;;
        *) echo "[RPI-INCUSD-ZABBLY][ERR] unexpected $package version: $version" >&2; exit 95 ;;
    esac
    dpkg --compare-versions "$version" ge 1:6.0.5
    records=$(LC_ALL=C apt-cache madison "$package")
    printf "%s\n" "$records" | awk -F "|" -v wanted="$version" "
        {
            gsub(/^[[:space:]]+|[[:space:]]+$/, \"\", \$2)
            gsub(/^[[:space:]]+|[[:space:]]+$/, \"\", \$3)
            if (\$2 == wanted && \$3 == \"https://pkgs.zabbly.com/incus/lts-6.0 trixie/main arm64 Packages\") found=1
        }
        END { exit !found }
    " || { echo "[RPI-INCUSD-ZABBLY][ERR] $package=$version not in Zabbly LTS index" >&2; exit 95; }
    printf "[RPI-INCUSD-ZABBLY] Zabbly LTS: %s=%s\n" "$package" "$version"
done
[ "$(dpkg-query -W -f="\${Version}" incus-base)" = "$(dpkg-query -W -f="\${Version}" incus-client)" ]

apt-cache policy incus-base incus-client
# Audit actual target APT decisions while the authenticated indexes exist.
apt-get --version
cat /etc/apt/sources.list
apt-cache policy
apt-cache policy zfsutils-linux zfs-dkms zfs-zed
for pkg in zfsutils-linux zfs-dkms zfs-zed; do
    [ "$(dpkg-query -W -f="\${db:Status-Status}" "$pkg")" = installed ]
    [ "$(dpkg-query -W -f="\${source:Package}" "$pkg")" = zfs-linux ]
done
zfs_version=$(dpkg-query -W -f="\${source:Version}" zfsutils-linux)
case "$zfs_version" in
    2.4.*) : ;;
    *) printf "[ERR] unapproved ZFS source version: %s\n" "$zfs_version" >&2; exit 95 ;;
esac
records=$(dpkg-query -W -f="\${db:Status-Status}\t\${source:Package}\t\${binary:Package}\t\${source:Version}\t\${Version}\n")
printf "%s\n" "$records" | awk -F "\t" -v expected="$zfs_version" "
    \$1 == \"installed\" && \$2 == \"zfs-linux\" {
        print; n++; if (\$4 != expected) bad=1
    }
    \$1 == \"installed\" && \$2 != \"zfs-linux\" && \$5 ~ /~bpo/ {
        print \"[ERR] unapproved Backports package: \" \$3 \" \" \$5 > \"/dev/stderr\"; bad=1
    }
    END { if (!n || bad) exit 95 }
"
# Match each installed ZFS binary version to an authenticated Backports index.
printf "%s\n" "$records" | awk -F "\t" "\$1 == \"installed\" && \$2 == \"zfs-linux\" {print \$3, \$5}" > /tmp/rootfs-zfs-versions
while read -r pkg version; do
    entries=$(LC_ALL=C apt-cache madison "$pkg")
    printf "%s\n" "$entries"
    printf "%s\n" "$entries" | awk -F "|" -v wanted="$version" "
        { gsub(/^[[:space:]]+|[[:space:]]+$/, \"\", \$2) }
        \$2 == wanted && \$3 ~ /trixie-backports/ && \$3 ~ /Packages[[:space:]]*$/ {found=1}
        END {exit !found}
    " || exit 95
done < /tmp/rootfs-zfs-versions
rm -f /tmp/rootfs-zfs-versions
apt-get clean
EOF
  ' \
  --customize-hook='
    set -eux
    chroot "$1" sh -euxs <<'"'"'EOF'"'"'
export DEBIAN_FRONTEND=noninteractive
# [KERNEL/ZFS] Use only kernels and headers installed INSIDE this rootfs.
# uname -r would describe the runner kernel, not the target kernel.
[ "$(dpkg --print-architecture)" = arm64 ]
for target_cmd in dkms depmod modinfo dracut; do
    command -v "${target_cmd}" >/dev/null 2>&1 || {
        printf "[RPI-INCUSD-ZABBLY][ERR] target command is missing: %s\n" "${target_cmd}" >&2
        exit 95
    }
done

kernel_count=0
for modules_dir in /lib/modules/*; do
    [ -d "${modules_dir}" ] || continue
    kernel_version=${modules_dir##*/}
    kernel_status=$(dpkg-query -W -f="\${db:Status-Status}" "linux-image-${kernel_version}")
    [ "${kernel_status}" = installed ] || {
        printf "[RPI-INCUSD-ZABBLY][ERR] no installed image package for %s\n" "${kernel_version}" >&2
        exit 95
    }
    [ -s "/boot/vmlinuz-${kernel_version}" ]
    [ -f "${modules_dir}/build/Makefile" ] || {
        printf "[RPI-INCUSD-ZABBLY][ERR] target headers missing for %s\n" "${kernel_version}" >&2
        exit 95
    }

    # Reuse successful package-hook builds; fill in any missing target builds.
    dkms autoinstall -k "${kernel_version}"
    dkms_state=$(LC_ALL=C dkms status -m zfs -k "${kernel_version}")
    case "${dkms_state}" in
        *": installed") : ;;
        *)
            printf "[RPI-INCUSD-ZABBLY][ERR] ZFS is not installed for %s: %s\n" \
                "${kernel_version}" "${dkms_state}" >&2
            exit 95
            ;;
    esac

    depmod -a "${kernel_version}"
    zfs_module=$(modinfo -k "${kernel_version}" -F filename zfs)
    case "${zfs_module}" in
        /lib/modules/"${kernel_version}"/*|/usr/lib/modules/"${kernel_version}"/*) : ;;
        *)
            printf "[RPI-INCUSD-ZABBLY][ERR] unexpected ZFS module path: %s\n" "${zfs_module}" >&2
            exit 95
            ;;
    esac
    [ -s "${zfs_module}" ]
    vermagic=$(modinfo -k "${kernel_version}" -F vermagic zfs)
    case "${vermagic}" in
        "${kernel_version} "*) : ;;
        *)
            printf "[RPI-INCUSD-ZABBLY][ERR] ZFS vermagic mismatch: %s\n" "${vermagic}" >&2
            exit 95
            ;;
    esac

    # Compare the upstream module release to the installed DKMS source.
    source_version=$(dpkg-query -W -f="\${source:Version}" zfs-dkms)
    upstream=${source_version%-*}
    module_version=$(modinfo -k "${kernel_version}" -F version zfs)
    case "$module_version" in
        "$upstream"|"$upstream"-[0-9]*)
            # Debian may append the upstream release or packaging revision.
            printf "[RPI-INCUSD-ZABBLY] ZFS module/source: %s / %s\n" "$module_version" "$source_version"
            ;;
        *) printf "[ERR] ZFS module version %s, expected upstream %s\n" "$module_version" "$upstream" >&2; exit 95 ;;
    esac
    kernel_count=$((kernel_count + 1))
done
[ "${kernel_count}" -gt 0 ] || {
    printf "[RPI-INCUSD-ZABBLY][ERR] no target kernels found\n" >&2
    exit 95
}

EOF
  ' \
  --customize-hook='python3 "$ROOTFS_CLEANUP" t1-pre-boot "$1"' \
  --customize-hook='
    set -eux
    chroot "$1" sh -euxs <<'"'"'EOF'"'"'
export DEBIAN_FRONTEND=noninteractive
for modules_dir in /lib/modules/*; do
    [ -d "$modules_dir" ] || continue
    kernel_version=${modules_dir##*/}
    dracut --force --kver "$kernel_version" "/boot/initrd.img-$kernel_version"
    [ -s "/boot/initrd.img-$kernel_version" ]
done
# Let Debian dracut and raspi-firmware run their native hooks; the independent
# verifier rejects stale firmware copies rather than hiding a compatibility failure.
package_audit=$(dpkg --audit)
[ -z "$package_audit" ] || exit 95
EOF
  ' \
  --customize-hook='python3 "$ROOTFS_CLEANUP" t1-post-boot "$1"' \
  trixie "${TARGET_ROOT}" \
  "deb https://deb.debian.org/debian trixie main contrib non-free non-free-firmware" \
  "deb https://deb.debian.org/debian trixie-updates main contrib non-free non-free-firmware" \
  "deb https://security.debian.org/debian-security trixie-security main contrib non-free non-free-firmware" \
  "deb https://deb.debian.org/debian trixie-backports main contrib non-free-firmware" \
  "deb-src https://deb.debian.org/debian trixie-backports main contrib non-free-firmware"

# ---------------------------------------------------------------------------
# 配方收尾：mmdebstrap 成功返回之后执行
# ---------------------------------------------------------------------------

echo "[RPI-INCUSD-ZABBLY 3/3] 公共离线清理与最终验收"
python3 "$ROOTFS_CLEANUP" t2 "$TARGET_ROOT"
python3 "$ROOTFS_CLEANUP" verify "$TARGET_ROOT"

# The caller validates mount cleanup and archives only after successful return.
# No runner module loading, image operations or archive creation belongs here.
printf '[RPI-INCUSD-ZABBLY][DONE] recipe ready: %s\n' "${TARGET_ROOT}"
exit 0

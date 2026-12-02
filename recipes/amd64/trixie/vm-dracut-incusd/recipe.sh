#!/bin/sh
set -eu

# vm-dracut-incusd / Debian Trixie / native amd64 / Incus, Ceph client and guest tools.
# Input: one absolute, real, writable, empty target directory.
# The builder prepares dependencies and native amd64 or binfmt execution first.
# This recipe owns the package set, system configuration and native package operations.
# The builder-side common cleanup owns approved identity/state cleanup.
# It never creates an image, archives the result or mounts host kernel materials.
# The caller must wait for successful completion before validation or archiving.

usage()
{
    cat <<'EOF'
Usage:
  recipe.sh TARGET_ROOT
  recipe.sh --help

Build the vm-dracut-incusd Debian Trixie amd64 rootfs in TARGET_ROOT.
Run as root with mmdebstrap and Debian archive keys already installed.
TARGET_ROOT must be an absolute, real, writable, empty directory.
The recipe accepts no other arguments and does not install builder dependencies.

Success means that mmdebstrap, target-kernel/package checks and final cleanup passed.
The caller owns the build directory, archive, logs and failure recovery.
A failed target directory must not be reused as a successful rootfs.
EOF
}

die()
{
    printf '[VM-DRACUT-INCUSD][ERR] %s\n' "${1:-unknown error}" >&2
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
need_cmd mktemp
need_cmd chroot
need_cmd cmp

# Builder-side common implementation; never installed in the target.
RECIPE_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
ROOTFS_CLEANUP=$(realpath -e -- "$RECIPE_DIR/../../../../scripts/rootfs-cleanup.py")
export ROOTFS_CLEANUP
ZABBLY_KEY="$RECIPE_DIR/zabbly.asc"
[ -s "$ZABBLY_KEY" ] || die "missing Zabbly signing key" 90
export ZABBLY_KEY

[ "$(id -u)" -eq 0 ] || die 'this recipe must run as root' 1

[ ! -L "${TARGET_ROOT}" ] && [ -d "${TARGET_ROOT}" ] && [ -w "${TARGET_ROOT}" ] ||
    die 'TARGET_ROOT must be a real writable directory' 5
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
printf '[VM-DRACUT-INCUSD 1/3] Checking builder prerequisites\n'
need_cmd mmdebstrap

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
openssh-server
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
rsyslog
logrotate
xfsprogs
btrfs-progs
e2fsprogs
bcache-tools
lvm2
thin-provisioning-tools
nbd-client
open-iscsi
qemu-guest-agent
open-vm-tools
systemd-zram-generator
busybox-static
rsync
dracut
dracut-network
linux-image-amd64
firmware-realtek
firmware-misc-nonfree
ceph-common
incus-base
apparmor
apparmor-utils'

# Build-only policy values are owned by this recipe, not caller inputs.
# Native --dpkgopt also covers mmdebstrap initial extraction through mmtarfilter.
# Literal APT configuration text, not a shell command or an argument list.
# shellcheck disable=SC2089
ROOTFS_BUILD_APT_CONFIG='Acquire::Languages "none";
APT::Install-Recommends "0";
APT::Install-Suggests "0";'
ROOTFS_BUILD_DPKG_OPTIONS='path-exclude=/usr/share/doc/*
path-exclude=/usr/share/man/*
path-exclude=/usr/share/locale/*
path-include=/usr/share/locale/locale.alias'
# Export the text verbatim for the hook heredocs.
# shellcheck disable=SC2090
ROOTFS_REQUIRED_PACKAGES=$PACKAGES
export ROOTFS_REQUIRED_PACKAGES ROOTFS_BUILD_APT_CONFIG ROOTFS_BUILD_DPKG_OPTIONS

printf '[VM-DRACUT-INCUSD 2/3] 运行 mmdebstrap：%s\n' "${TARGET_ROOT}"

# Hook variables intentionally expand in the child hook shells.
# shellcheck disable=SC2016
mmdebstrap \
  --mode=root \
  --format=directory \
  --variant=minbase \
  --components=main,contrib,non-free,non-free-firmware \
  --include="${PACKAGES}" \
  --dpkgopt="${ROOTFS_BUILD_DPKG_OPTIONS}" \
  --setup-hook='
    set -eux
    # A dedicated APT fragment lasts through package configuration and cleanup.
    build_apt="$1/etc/apt/apt.conf.d/90-rootfs-build"
    [ ! -e "${build_apt}" ] && [ ! -L "${build_apt}" ]
    install -D -o 0 -g 0 -m 0644 /dev/stdin "${build_apt}" <<EOF
${ROOTFS_BUILD_APT_CONFIG}
EOF
    # This exact file is generated by the native --dpkgopt above in a fresh root.
    cmp "$1/etc/dpkg/dpkg.cfg.d/99mmdebstrap" /dev/stdin <<EOF
${ROOTFS_BUILD_DPKG_OPTIONS}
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
Architectures: amd64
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
    # [KERNEL] kernel modules / initramfs boot path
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
options nbd nbds_max=6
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

# Keep the uploaded recipe policy: always delete and lock the root password.
# Failure is fatal, just like every other required operation.
passwd -dl root
visudo -cf /etc/sudoers
EOF
  ' \
  --customize-hook='
    set -eux
    # Package installation has finished; keep the target-native keyring reference.
    # The bootstrap source used the same key embedded in the DEB822 record.
    sed -i "/^Signed-By:/,\$c\\Signed-By: /etc/apt/keyrings/zabbly.asc 4EFC590696CB15B87C73A3AD82CC8797C838DCFD" \
        "$1/etc/apt/sources.list.d/zabbly-incus-lts-6.0.sources"

    # [SYSTEMD] service policy (template defaults): mask, preserve native activation links
    install -d -o 0 -g 0 -m 0755 "$1/etc/systemd/system"
    ln -sf /dev/null "$1/etc/systemd/system/rsyslog.service"

    # Install guest tools but keep their services inactive in the template.
    ln -sf /dev/null "$1/etc/systemd/system/qemu-guest-agent.service"
    ln -sf /dev/null "$1/etc/systemd/system/open-vm-tools.service"

    # Keep Incus inactive until deployment; common C06.01 removes build state.
    ln -sf /dev/null "$1/etc/systemd/system/incus.service"
    ln -sf /dev/null "$1/etc/systemd/system/incus.socket"
    ln -sf /dev/null "$1/etc/systemd/system/incus-user.socket"
    ln -sf /dev/null "$1/etc/systemd/system/incus-user.service"
    ln -sf /dev/null "$1/etc/systemd/system/incus-startup.service"
    ln -sf /dev/null "$1/etc/systemd/system/incus-lxcfs.service"

  ' \
  --customize-hook='
    set -eux
    set -f
    chroot "$1" sh -euxs -- $ROOTFS_REQUIRED_PACKAGES <<'"'"'EOF'"'"'
export DEBIAN_FRONTEND=noninteractive

# Both updates are required and run while policy-rc.d is still present.
update-ca-certificates
apt-get --error-on=any update

# Verify the installed Incus LTS packages against the authenticated repository
# while the APT indexes still exist. incus-client is a dependency, not an explicit package.
for package in incus-base incus-client; do
    status=$(dpkg-query -W -f="\${db:Status-Status}" "$package")
    [ "$status" = installed ]
    version=$(dpkg-query -W -f="\${Version}" "$package")
    case "$version" in
        1:6.0.*-debian13-*) : ;;
        *) echo "[VM-DRACUT-INCUSD][ERR] unexpected $package version: $version" >&2; exit 95 ;;
    esac
    dpkg --compare-versions "$version" ge 1:6.0.5
    records=$(LC_ALL=C apt-cache madison "$package")
    printf "%s\n" "$records" | awk -F "|" -v wanted="$version" "
        {
            gsub(/^[[:space:]]+|[[:space:]]+$/, \"\", \$2)
            gsub(/^[[:space:]]+|[[:space:]]+$/, \"\", \$3)
            if (\$2 == wanted && \$3 == \"https://pkgs.zabbly.com/incus/lts-6.0 trixie/main amd64 Packages\") found=1
        }
        END { exit !found }
    " || { echo "[VM-DRACUT-INCUSD][ERR] $package=$version not in Zabbly LTS index" >&2; exit 95; }
    printf "[VM-DRACUT-INCUSD] Zabbly LTS: %s=%s\n" "$package" "$version"
done
[ "$(dpkg-query -W -f="\${Version}" incus-base)" = "$(dpkg-query -W -f="\${Version}" incus-client)" ]

apt-mark manual "$@"

# Package cleanup is required; every producer is checked without a pipeline.
apt-get autoremove --purge -y
rc_list=$(mktemp /tmp/rootfs-rc.XXXXXX)
dpkg-query -W -f="\${db:Status-Abbrev} \${binary:Package}\n" > "${rc_list}"
awk "/^rc / {print \$2}" "${rc_list}" > "${rc_list}.names"
xargs -r dpkg -P < "${rc_list}.names"
rm -f -- "${rc_list}" "${rc_list}.names"
apt-get clean

package_audit=$(dpkg --audit)
[ -z "${package_audit}" ] || {
    printf "[VM-DRACUT-INCUSD][ERR] incomplete package configuration:\n%s\n" "${package_audit}" >&2
    exit 95
}
for package do
    [ "$(dpkg-query -W -f="\${db:Status-Status}" "$package")" = installed ]
done
EOF
  ' \
  --customize-hook='python3 "$ROOTFS_CLEANUP" t1-pre-boot "$1"' \
  --customize-hook='
    set -eux
    chroot "$1" sh -euxs <<'"'"'EOF'"'"'
export DEBIAN_FRONTEND=noninteractive

# [KERNEL] Validate the final installed kernels, not the runner kernel.
[ "$(dpkg --print-architecture)" = amd64 ]
kernel_count=0
for modules_dir in /lib/modules/*; do
    [ -d "${modules_dir}" ] || continue
    kernel_version=${modules_dir##*/}
    kernel_status=$(dpkg-query -W -f="\${db:Status-Status}" "linux-image-${kernel_version}")
    [ "${kernel_status}" = installed ]
    [ -s "/boot/vmlinuz-${kernel_version}" ]
    dracut --force --kver "${kernel_version}" "/boot/initrd.img-${kernel_version}"
    [ -s "/boot/initrd.img-${kernel_version}" ]
    kernel_count=$((kernel_count + 1))
done
[ "${kernel_count}" -gt 0 ] || {
    printf "[VM-DRACUT-INCUSD][ERR] no target kernels found\n" >&2
    exit 95
}

package_audit=$(dpkg --audit)
[ -z "${package_audit}" ] || {
    printf "[VM-DRACUT-INCUSD][ERR] incomplete package configuration:\n%s\n" "${package_audit}" >&2
    exit 95
}

EOF
  ' \
  --customize-hook='python3 "$ROOTFS_CLEANUP" t1-post-boot "$1"' \
  trixie "${TARGET_ROOT}" \
  "deb https://deb.debian.org/debian trixie main contrib non-free non-free-firmware" \
  "deb https://deb.debian.org/debian trixie-updates main contrib non-free non-free-firmware" \
  "deb https://security.debian.org/debian-security trixie-security main contrib non-free non-free-firmware" \
  "deb https://deb.debian.org/debian trixie-backports main contrib non-free non-free-firmware" \
  "deb-src https://deb.debian.org/debian trixie-backports main contrib non-free non-free-firmware"

# ---------------------------------------------------------------------------
# 配方收尾：mmdebstrap 成功返回之后执行
# ---------------------------------------------------------------------------

echo "[VM-DRACUT-INCUSD 3/3] 公共离线清理与最终验收"
python3 "$ROOTFS_CLEANUP" t2 "$TARGET_ROOT"
python3 "$ROOTFS_CLEANUP" verify "$TARGET_ROOT"

# The caller validates mount cleanup and archives only after successful return.
# No runner module loading, image operations or archive creation belongs here.
printf '[VM-DRACUT-INCUSD][DONE] recipe ready: %s\n' "${TARGET_ROOT}"
exit 0

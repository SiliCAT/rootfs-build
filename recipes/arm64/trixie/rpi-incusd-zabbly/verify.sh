#!/usr/bin/env bash
set -euo pipefail

[[ $# == 1 && $1 == /* && $1 != / && ! -L $1 && -d $1 ]] || {
    printf 'Usage: verify.sh ABSOLUTE_TARGET_ROOT\n' >&2
    exit 2
}
root=$1
repository=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../../.." && pwd)
recipe_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
fail() { printf '[RPI-INCUSD-ZABBLY VERIFY][ERR] %s\n' "$1" >&2; exit 95; }
[[ $(chroot "$root" dpkg --print-architecture) == arm64 ]] || fail 'expected arm64 rootfs'
python3 "$repository/scripts/rootfs-cleanup.py" verify "$root"
for path in usr/sbin/policy-rc.d etc/modprobe.d/90-zfs-arc-rpi4-4g.conf etc/apt/preferences.d/90_zfs; do
    [[ ! -e $root/$path && ! -L $root/$path ]] || fail "unexpected build or instance state: $path"
done
for name in 05_zfs-series 99_backports-policy; do
    [[ -f $root/etc/apt/preferences.d/$name && ! -L $root/etc/apt/preferences.d/$name ]] || fail "missing APT policy: $name"
done
[[ $(cat "$root/etc/apt/preferences.d/05_zfs-series") == $'# Admit OpenZFS 2.4.x maintenance releases.\nPackage: src:zfs-linux:any\nPin: source-version 2.4.*\nPin-Priority: 100\n\n# Reject unapproved OpenZFS release series.\nPackage: src:zfs-linux:any\nPin: version *\nPin-Priority: -1' ]] || fail 'wrong ZFS admission policy'
[[ $(cat "$root/etc/apt/preferences.d/99_backports-policy") == $'# Reject unapproved Backports packages.\nPackage: *\nPin: release n=trixie-backports\nPin-Priority: -1' ]] || fail 'wrong Backports policy'
# shellcheck disable=SC2016
packages=$(chroot "$root" dpkg-query --show '--showformat=${Package} ${db:Status-Status}\n')
for package in incus-base apparmor apparmor-utils linux-image-arm64 linux-headers-arm64 \
    raspi-firmware firmware-misc-nonfree zfsutils-linux zfs-dkms zfs-zed dracut dracut-network i2c-tools smartmontools rsyslog; do
    awk -v wanted="$package" '$1==wanted && $2=="installed" {found=1} END {exit !found}' \
        <<< "$packages" || fail "required package is not installed: $package"
done
chroot "$root" /bin/sh -es <<'EOF_REGIONAL'
fail() { printf '[VERIFY REGIONAL][ERR] %s\n' "$1" >&2; exit 95; }
# Check the target regional settings independently of the builder environment.
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
for package in tzdata locales; do
    status=$(dpkg-query -W -f='${db:Status-Status}' "$package") ||
        fail "missing package: $package"
    [ "$status" = installed ] || fail "missing package: $package"
done

grep -Fxq 'en_US.UTF-8 UTF-8' /etc/locale.gen ||
    fail 'en_US.UTF-8 is not enabled in locale.gen'
available_locales=$(LC_ALL=C locale -a)
printf '%s\n' "$available_locales" | grep -Fxiq en_US.utf8 ||
    fail 'en_US.UTF-8 was not generated'
for target_locale in C.UTF-8 en_US.UTF-8; do
    charmap=$(LC_ALL="$target_locale" locale charmap 2>&1) ||
        fail "unavailable UTF-8 locale: $target_locale"
    [ "$charmap" = UTF-8 ] || fail "unexpected charmap: $target_locale"
done
[ -r /usr/share/locale/locale.alias ] && [ -r /etc/locale.alias ] ||
    fail 'locale.alias is missing or unreadable'

unset LANG LANGUAGE LC_ALL
[ -f /etc/locale.conf ] || fail 'missing /etc/locale.conf'
# shellcheck disable=SC1091
. /etc/locale.conf
[ "${LANG:-}" = en_US.UTF-8 ] || fail 'unexpected default LANG'
[ -z "${LC_ALL+x}" ] || fail 'LC_ALL must not be set globally'

[ -L /etc/localtime ] || fail '/etc/localtime must be a symbolic link'
zone=$(readlink -e /etc/localtime) || fail 'cannot resolve /etc/localtime'
[ "$zone" = /usr/share/zoneinfo/America/New_York ] ||
    fail 'unexpected timezone link target'
unset TZ
# Fixed winter and summer timestamps avoid a transition-time race.
for epoch in 1767225600 1782864000; do
    actual=$(LC_ALL=C date -d "@$epoch" '+%Z %z')
    expected=$(LC_ALL=C TZ=America/New_York date -d "@$epoch" '+%Z %z')
    [ "$actual" = "$expected" ] || fail 'unexpected effective timezone'
done

# Verify package-owned zoneinfo files, not deliberately filtered documentation
# or message translations. Require the dpkg verification command to succeed.
timezone_audit=$(dpkg -V tzdata) || fail 'cannot verify tzdata'
zoneinfo_audit=$(printf '%s\n' "$timezone_audit" |
    awk '/\/usr\/share\/zoneinfo\//')
[ -z "$zoneinfo_audit" ] || fail "tzdata zoneinfo integrity check failed: $zoneinfo_audit"
printf '[VERIFY] Regional settings checks passed\n'
EOF_REGIONAL
[[ $(chroot "$root" id -u silicat) == 1000033 ]] || fail 'unexpected silicat UID'
groups=$(chroot "$root" id -nG silicat)
[[ " $groups " == *' sudo '* ]] || fail 'silicat must belong to sudo'
root_status=$(chroot "$root" passwd -S root)
read -r _ password_state _ <<< "$root_status"
[[ $password_state == L ]] || fail 'root must be locked'
chroot "$root" visudo -cf /etc/sudoers
audit=$(chroot "$root" dpkg --audit)
[[ -z $audit ]] || fail "incomplete package state: $audit"
for unit in rsyslog.service qemu-guest-agent.service open-vm-tools.service \
    incus.service incus.socket incus-user.socket incus-user.service incus-startup.service incus-lxcfs.service zfs-zed.service smartmontools.service; do
    mask=$root/etc/systemd/system/$unit
    [[ -L $mask && $(readlink -- "$mask") == /dev/null ]] || fail "missing service mask: $unit"
done
for path in etc/apt/keyrings/zabbly.asc etc/apt/sources.list.d/zabbly-incus-lts-6.0.sources \
    etc/apt/preferences.d/zabbly-incus; do
    [[ -f $root/$path && ! -L $root/$path ]] || fail "missing Zabbly configuration: $path"
    [[ $(stat -c '%u:%g:%a' "$root/$path") == 0:0:644 ]] || fail "unexpected ownership/mode: $path"
done
[[ $(cat "$root/etc/apt/sources.list.d/zabbly-incus-lts-6.0.sources") == $'Enabled: yes\nTypes: deb\nURIs: https://pkgs.zabbly.com/incus/lts-6.0\nSuites: trixie\nComponents: main\nArchitectures: arm64\nSigned-By: /etc/apt/keyrings/zabbly.asc 4EFC590696CB15B87C73A3AD82CC8797C838DCFD' ]] || fail 'wrong Zabbly LTS source'
[[ $(cat "$root/etc/apt/preferences.d/zabbly-incus") == $'Package: incus-base incus-client\nPin: origin pkgs.zabbly.com\nPin-Priority: 700\n\nPackage: *\nPin: origin pkgs.zabbly.com\nPin-Priority: -1' ]] || fail 'wrong Zabbly admission policy'
# The source index is deliberately cleaned before final verification. The recipe
# checks the signed index; here verify the retained key, installed versions and
# the native activation links without starting any target services.
cmp "$recipe_dir/zabbly.asc" "$root/etc/apt/keyrings/zabbly.asc" ||
    fail 'unexpected Zabbly signing key'
for package in incus-base incus-client; do
    status=$(chroot "$root" dpkg-query -W -f='${db:Status-Status}' "$package")
    [[ $status == installed ]] || fail "missing $package"
    version=$(chroot "$root" dpkg-query -W -f='${Version}' "$package")
    [[ $version == 1:6.0.*-debian13-* ]] || fail "unexpected $package version: $version"
    chroot "$root" dpkg --compare-versions "$version" ge 1:6.0.5 ||
        fail "unsupported $package version: $version"
    printf '[VERIFY] Zabbly LTS: %s=%s\n' "$package" "$version"
done
[[ $(chroot "$root" dpkg-query -W -f='${Version}' incus-base) == $(chroot "$root" dpkg-query -W -f='${Version}' incus-client) ]] ||
    fail 'Incus package versions differ'
[[ -x $root/opt/incus/bin/incusd ]] || fail 'Zabbly incusd binary is missing'
for link in multi-user.target.wants/incus-lxcfs.service \
    multi-user.target.wants/incus-startup.service \
    sockets.target.wants/incus.socket \
    sockets.target.wants/incus-user.socket; do
    unit=${link##*/}
    wants=/etc/systemd/system/$link
    [[ -L $root$wants ]] || fail "missing native activation link: $link"
    vendor=$(chroot "$root" readlink -e "/usr/lib/systemd/system/$unit")
    enabled=$(chroot "$root" readlink -e "$wants")
    [[ $enabled == "$vendor" ]] || fail "native activation link changed: $link"
done

# Package ownership and native activation; never start ZED in the builder.
[[ -x $root/usr/sbin/zed ]] || fail 'ZED binary missing'
[[ -f $root/usr/lib/systemd/system/zfs-zed.service ]] || fail 'ZED vendor unit missing'
vendor=$(chroot "$root" readlink -e /usr/lib/systemd/system/zfs-zed.service)
for link in zed.service zfs.target.wants/zfs-zed.service; do
    [[ -L $root/etc/systemd/system/$link ]] || fail "ZED native activation link missing: $link"
    [[ $(chroot "$root" readlink -e "/etc/systemd/system/$link") == "$vendor" ]] || fail "ZED native activation link changed: $link"
done
for package in initramfs-tools initramfs-tools-core; do
    if awk -v wanted="$package" '$1==wanted && $2=="installed" {found=1} END {exit !found}' <<< "$packages"; then
        fail "legacy initramfs generator remains: $package"
    fi
done
source_version=$(chroot "$root" dpkg-query -W -f='${source:Version}' zfs-dkms)
[[ $source_version == 2.4.* ]] || fail 'unapproved ZFS series'
records=$(chroot "$root" dpkg-query -W -f='${db:Status-Status}\t${source:Package}\t${binary:Package}\t${source:Version}\t${Version}\n')
awk -F '\t' -v expected="$source_version" '
    $1=="installed" && $2=="zfs-linux" {n++; if ($4!=expected) bad=1}
    $1=="installed" && $2!="zfs-linux" && $5 ~ /~bpo/ {bad=1}
    END {exit (!n || bad)}
' <<< "$records" || fail 'ZFS source family or Backports version mismatch'
for pkg in zfsutils-linux zfs-dkms zfs-zed; do
    [[ $(chroot "$root" dpkg-query -W -f='${source:Package}' "$pkg") == zfs-linux ]] || fail "unexpected source: $pkg"
done
[[ $(cat "$root/etc/modprobe.d/99-nbd-max.conf") == 'options nbd nbds_max=1' ]] || fail 'unexpected NBD count'
kernel_count=0
for modules in "$root"/lib/modules/*; do
    [[ -d $modules ]] || continue
    version=${modules##*/}
    [[ -s $root/boot/vmlinuz-$version && -s $root/boot/initrd.img-$version ]] || fail "missing kernel/initrd: $version"
    vermagic=$(chroot "$root" modinfo -k "$version" -F vermagic zfs)
    [[ $vermagic == "$version "* ]] || fail "ZFS vermagic mismatch: $version"
    module_version=$(chroot "$root" modinfo -k "$version" -F version zfs)
    case "$module_version" in
        "${source_version%-*}"|"${source_version%-*}"-[0-9]*) ;;
        *) fail "ZFS module release mismatch: $version" ;;
    esac
    kernel_count=$((kernel_count+1))
done
(( kernel_count > 0 )) || fail 'no target kernels found'
# Establish native firmware-copy compatibility before driver coverage checks.
python3 "$repository/scripts/raspi-firmware.py" "$root"
printf '[RPI-INCUSD-ZABBLY VERIFY][OK] firmware copies match final kernel/initrd and DTBs\n'
"$(dirname -- "${BASH_SOURCE[0]}")/verify-initramfs.sh" "$root"
printf '[RPI-INCUSD-ZABBLY VERIFY] Zabbly LTS, packages, policies, cleanup, ZFS, dracut initramfs and firmware copies passed\n'

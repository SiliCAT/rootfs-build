#!/usr/bin/env bash
set -euo pipefail

[[ $# == 1 && $1 == /* && $1 != / && ! -L $1 && -d $1 ]] || {
    printf 'Usage: verify.sh ABSOLUTE_TARGET_ROOT\n' >&2
    exit 2
}
root=$1
fail() { printf '[VM-DRACUT-INCUSD VERIFY][ERR] %s\n' "$1" >&2; exit 95; }

# Common cleanup-result verification only; no target code is executed here.
recipe_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
python3 "$recipe_dir/../../../../scripts/rootfs-cleanup.py" verify "$root"

# This product deliberately delivers no persistent mmdebstrap APT policy.
# The common layer must allow other recipes to retain their own policy.
[[ ! -e $root/etc/apt/apt.conf.d/99mmdebstrap && ! -L $root/etc/apt/apt.conf.d/99mmdebstrap ]] ||
    fail 'unexpected persistent mmdebstrap APT policy'

# Query in one checked operation: an absent optional package is not a query error.
# These are dpkg format fields, not shell variables.
# shellcheck disable=SC2016
packages=$(chroot "$root" dpkg-query --show '--showformat=${binary:Package} ${db:Status-Status}\n')
for package in dracut dracut-network nfs-common nbd-client xfsprogs btrfs-progs e2fsprogs iproute2 ifupdown ceph-common incus-base apparmor apparmor-utils rsyslog qemu-guest-agent open-vm-tools linux-image-amd64; do
    awk -v wanted="$package" '
        { split($1, name, ":") }
        name[1]==wanted && $2=="installed" { found=1 }
        END { exit !found }
    ' <<< "$packages" || fail "required package is not installed: $package"
done
for package in systemd-container; do
    if awk -v wanted="$package" '
        { split($1, name, ":") }
        name[1]==wanted && $2=="installed" { found=1 }
        END { exit !found }
    ' <<< "$packages"; then
        fail "excluded package must not be installed: $package"
    fi
done

# Check the actual package-owned client without connecting to any NBD server.
[[ -f $root/usr/sbin/nbd-client && ! -L $root/usr/sbin/nbd-client && -x $root/usr/sbin/nbd-client ]] ||
    fail 'full nbd-client binary is missing'
chroot "$root" dpkg-query -S /usr/sbin/nbd-client | grep -Eq '^nbd-client(:amd64)?: /usr/sbin/nbd-client$' ||
    fail 'nbd-client is not owned by the Debian package'
[[ $(cat "$root/etc/modprobe.d/99-nbd-max.conf") == 'options nbd nbds_max=6' ]] ||
    fail 'unexpected NBD device count configuration'
for path in etc/dracut.conf.d/universal-network/10-explicit-ip.conf \
    etc/dracut.conf.d/universal-network/90-dracut-ipv4.conf; do
    [[ -f $root/$path && ! -L $root/$path ]] || fail "missing dracut configuration source: $path"
done
[[ $(cat "$root/etc/dracut.conf.d/universal-network/10-explicit-ip.conf") == $'[Link]\nUnmanaged=yes' ]] ||
    fail 'unexpected explicit IP configuration'
[[ $(cat "$root/etc/dracut.conf.d/universal-network/90-dracut-ipv4.conf") == $'[Service]\nExecStart=\nExecStart=/usr/lib/systemd/systemd-networkd-wait-online --any --ipv4' ]] ||
    fail 'unexpected IPv4 wait-online configuration'

# Version probes use local tools only; no cluster connection or device mapping.
for tool in ceph rados rbd; do
    chroot "$root" "$tool" --version
done
[[ -x $root/usr/sbin/mount.ceph ]] || fail 'mount.ceph is missing'
chroot "$root" getent passwd ceph >/dev/null || fail 'Ceph package user is missing'
for directory in var/lib/ceph var/log/ceph; do
    [[ -d $root/$directory ]] || fail "Ceph package directory is missing: $directory"
done
for unit in ceph.target rbdmap.service; do
    # Inspect package enablement without systemctl, /proc or a live systemd.
    override=$root/etc/systemd/system/$unit
    [[ ! -e $override && ! -L $override ]] || fail "unexpected Ceph unit override: $unit"
    wants=/etc/systemd/system/multi-user.target.wants/$unit
    [[ -L $root$wants ]] || fail "Debian service enablement is missing: $unit"
    vendor=$(chroot "$root" readlink -e "/usr/lib/systemd/system/$unit")
    enabled=$(chroot "$root" readlink -e "$wants")
    [[ $enabled == "$vendor" ]] || fail "Debian service enablement was changed: $unit"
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
    incus.service incus.socket incus-user.socket incus-user.service incus-startup.service incus-lxcfs.service; do
    mask=$root/etc/systemd/system/$unit
    [[ -L $mask && $(readlink -- "$mask") == /dev/null ]] || fail "missing service mask: $unit"
done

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
for link in multi-user.target.wants/rsyslog.service \
    multi-user.target.wants/incus-lxcfs.service \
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

# These are real package payloads: coreutils is extracted in the essential stage;
# curl is installed later. Checking both catches a late-only exclusion policy.
for path in usr/share/doc/coreutils/copyright usr/share/man/man1/cat.1.gz \
    usr/share/man/man1/curl.1.gz usr/share/locale/fr/LC_MESSAGES/coreutils.mo; do
    [[ ! -e $root/$path && ! -L $root/$path ]] || fail "package payload was not filtered: $path"
done

for path in usr/libexec/vm-dracut-preserve-netdev-mac \
    etc/systemd/system/systemd-networkd.service.d/90-vm-dracut-handoff.conf \
    etc/systemd/system/systemd-networkd-wait-online.service.d/90-vm-dracut-ipv4.conf \
    etc/systemd/system/systemd-networkd-wait-online.service.d/90-dracut-ipv4.conf \
    etc/systemd/network/zzzz-dracut-default.network.d/10-explicit-ip.conf; do
    [[ ! -e $root/$path && ! -L $root/$path ]] || fail "unexpected real-root network override: $path"
done
"$(dirname -- "${BASH_SOURCE[0]}")/verify-initramfs.sh" "$root"
printf '[VM-DRACUT-INCUSD VERIFY] Incus, Ceph and NBD clients, package, locale, policy, cleanup and kernel checks passed\n'

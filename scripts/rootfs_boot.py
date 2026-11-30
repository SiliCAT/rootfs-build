"""Read-only builder-side audit of generic dracut initramfs (C04.06).

No extraction, target executables, shell, or host-path resolution of archive
links. Unknown configuration is evidence for review, not an implicit exception.
"""
from pathlib import PurePosixPath
import re
import stat
import subprocess

MAX_IMAGE = 256 * 1024 * 1024
MAX_CPIO = 512 * 1024 * 1024
MAX_ENTRIES = 100000
MAX_CONFIG = 4 * 1024 * 1024
MAX_FINDINGS = 256
MAGIC = (b"070701", b"070702")


class BootError(ValueError):
    pass


class BootAuditError(BootError):
    """A structurally readable image failed one or more member policies."""

    def __init__(self, findings, total):
        self.findings = tuple(findings)
        self.total = total
        super().__init__("boot policy rejected: %d issue(s), %d reported; first: %s"
                         % (total, len(self.findings), self.findings[0]))


def diagnostic_name(name):
    # Dynamic credential-store and user-home names can carry instance data.
    # The known .dracut marker is a fixed name, not a connection identifier.
    for prefix in ("etc/iscsi/nodes/", "var/lib/iscsi/nodes/",
                   "etc/iscsi/send_targets/", "var/lib/iscsi/send_targets/",
                   "etc/apt/auth.conf.d/", "root/", "home/"):
        if name.startswith(prefix) and name != "var/lib/iscsi/nodes/.dracut":
            return prefix + "<redacted>"
    escaped = name.encode("unicode_escape").decode("ascii")
    return escaped if len(escaped) <= 240 else escaped[:240] + "...<truncated>"


def member_finding(name, entry, category, reason):
    kind, nlink, data = entry
    kinds = {stat.S_IFREG: "regular", stat.S_IFDIR: "directory", stat.S_IFLNK: "symlink",
             stat.S_IFCHR: "char", stat.S_IFBLK: "block", stat.S_IFIFO: "fifo", stat.S_IFSOCK: "socket"}
    safe = diagnostic_name(name)
    # Reasons are fixed policy strings, optionally containing this member name.
    # No payload bytes, digests, link targets or decoded field values.
    reason = reason.replace(name, safe) if name else reason
    return "%s path=%s type=%s bytes=%d nlink=%d: %s" % (
        category, safe, kinds[kind], len(data), nlink, reason)


def check(condition, reason):
    if not condition:
        raise BootError(reason)


def aligned(n):
    return (n + 3) & ~3


def skip_padding(buf, offset):
    while offset < len(buf) and buf[offset] == 0:
        offset += 1
    return offset


def archive(buf, offset=0):
    """Parse one newc/crc archive. Data are memory views, not extracted files."""
    entries = {}
    start = offset
    count = 0
    while True:
        check(offset + 110 <= len(buf), "truncated CPIO header")
        magic = bytes(buf[offset:offset+6])
        check(magic in MAGIC, "unsupported CPIO header")
        header = bytes(buf[offset+6:offset+110])
        check(re.fullmatch(rb"[0-9a-fA-F]{104}", header), "invalid CPIO fields")
        fields = [int(header[i:i+8], 16) for i in range(0, 104, 8)]
        ino, mode, uid, gid, nlink, mtime, size, major, minor, rmajor, rminor, namesize, checksum = fields
        offset += 110
        check(1 <= namesize <= 65536 and offset + namesize <= len(buf), "invalid CPIO name length")
        raw = bytes(buf[offset:offset+namesize])
        check(raw.endswith(b"\0"), "unterminated CPIO name")
        raw = raw.rstrip(b"\0")
        check(raw and b"\0" not in raw, "invalid CPIO name")
        name = raw.decode("utf-8")
        name_end = offset + namesize
        offset = start + aligned(name_end - start)
        check(offset <= len(buf) and not any(buf[name_end:offset]), "invalid CPIO name padding")
        check(offset + size <= len(buf), "truncated CPIO payload")
        data = buf[offset:offset+size]
        data_end = offset + size
        offset = start + aligned(data_end - start)
        check(offset <= len(buf) and not any(buf[data_end:offset]), "invalid CPIO data padding")
        if magic == b"070702":
            check(sum(data) & 0xffffffff == checksum, "CPIO CRC mismatch")
        if name == "TRAILER!!!":
            check(size == 0, "invalid CPIO trailer")
            break
        if name.startswith("./"):
            name = name[2:]
        if name == ".":
            name = ""
        check(not name.startswith("/") and all(p not in ("", ".", "..") for p in name.split("/")) or name == "",
              "unsafe CPIO path")
        check(not any(ord(ch) < 32 or ord(ch) == 127 for ch in name), "invalid CPIO path characters")
        check(name not in entries, "duplicate CPIO member: " + name)
        kind = stat.S_IFMT(mode)
        check(kind in (stat.S_IFREG, stat.S_IFDIR, stat.S_IFLNK, stat.S_IFCHR,
                       stat.S_IFBLK, stat.S_IFIFO, stat.S_IFSOCK), "unknown CPIO object type")
        check(nlink > 0, "invalid CPIO link count")
        check(kind in (stat.S_IFREG, stat.S_IFLNK) or size == 0, "invalid CPIO special payload")
        check(name or kind == stat.S_IFDIR, "invalid CPIO root")
        if kind == stat.S_IFLNK:
            check(0 < size <= 65536 and b"\0" not in bytes(data), "invalid CPIO link")
        entries[name] = (kind, nlink, data)
        count += 1
        check(count <= MAX_ENTRIES, "CPIO entry limit exceeded")
    for name in entries:
        for parent in PurePosixPath(name).parents:
            key = str(parent)
            if key in entries:
                check(entries[key][0] == stat.S_IFDIR, "non-directory CPIO ancestor: " + key)
    return entries, offset


def read_payload(path, offset, magic):
    # These are builder dependencies already installed by prepare-builder.sh.
    # Input is the audited image file, not any program or link from the target.
    if magic.startswith(b"\x28\xb5\x2f\xfd"):
        command = ["/usr/bin/zstd", "-q", "-d", "-c", "--memory=512MB"]
    elif magic.startswith(b"\x1f\x8b"):
        command = ["/usr/bin/gzip", "-d", "-c"]
    elif magic.startswith(b"\xfd7zXZ\x00"):
        command = ["/usr/bin/xz", "-d", "-c", "--memlimit-decompress=512MiB"]
    else:
        raise BootError("unsupported initramfs compression")
    with path.open("rb", buffering=0) as src:
        src.seek(offset)
        with subprocess.Popen(command, stdin=src, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL,
                              env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"}) as proc:
            try:
                data = proc.stdout.read(MAX_CPIO + 1)
                check(len(data) <= MAX_CPIO, "decompressed initramfs exceeds size limit")
                check(proc.wait() == 0, "initramfs decompression failed")
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
    return memoryview(data)


def read_image(path):
    check(0 < path.stat().st_size <= MAX_IMAGE, "unsupported initramfs size")
    with path.open("rb") as f:
        raw = memoryview(f.read(MAX_IMAGE + 1))
    check(len(raw) <= MAX_IMAGE, "initramfs exceeds size limit")
    offset = 0
    if bytes(raw[:6]) in MAGIC:
        first, offset = archive(raw)
        if "early_cpio" not in first:
            check(skip_padding(raw, offset) == len(raw), "unexpected additional CPIO data")
            return first
        # dracut 106 early microcode archive: only these payloads are supported.
        check(regular(first["early_cpio"]) == b"1\n", "invalid early CPIO marker")
        for name, entry in first.items():
            if name in ("", "kernel", "kernel/x86", "kernel/x86/microcode"):
                check(entry[0] == stat.S_IFDIR, "invalid early CPIO directory")
            elif name in ("kernel/x86/microcode/GenuineIntel.bin", "kernel/x86/microcode/AuthenticAMD.bin"):
                check(entry[0] == stat.S_IFREG and entry[1] == 1, "invalid early microcode object")
            else:
                check(name == "early_cpio", "unreviewed early CPIO member: " + name)
        offset = skip_padding(raw, offset)
    check(offset < len(raw), "missing main initramfs archive")
    if bytes(raw[offset:offset+6]) in MAGIC:
        entries, end = archive(raw, offset)
        check(skip_padding(raw, end) == len(raw), "unexpected additional CPIO data")
    else:
        payload = read_payload(path, offset, bytes(raw[offset:offset+6]))
        entries, end = archive(payload)
        check(skip_padding(payload, end) == len(payload), "unexpected additional CPIO data")
    return entries


def regular(entry):
    kind, nlink, data = entry
    check(kind == stat.S_IFREG and nlink == 1 and len(data) <= MAX_CONFIG,
          "expected bounded single-link configuration file")
    return bytes(data)


def active(data):
    return [line.strip() for line in data.decode("utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith(("#", ";"))]


def audit_shadow(entry, modules, report=None):
    """C04.06-E02: audit image-local shadow without logging account data."""
    prefix = "C04.06-E02 etc/shadow"
    # Parse bytes using LF only. Never echo malformed lines or password fields.
    try:
        data = regular(entry)
    except BootError:
        raise BootError(prefix + ": malformed file (expected bounded single-link regular file)") from None
    lines = data.split(b"\n")
    if lines[-1] == b"":
        lines.pop()
    check(bool(lines), prefix + ": malformed empty file")
    seen = set()
    unprovisioned = False
    for number, line in enumerate(lines, 1):
        where = prefix + " line %d: " % number
        fields = line.split(b":")
        check(len(fields) == 9 and all(32 <= ch <= 126 for ch in line),
              where + "malformed record")
        user, password = fields[:2]
        check(re.fullmatch(rb"[A-Za-z_][A-Za-z0-9_.-]*\$?", user)
              and all(re.fullmatch(rb"(?:[0-9]+|-1)?", value) for value in fields[2:]),
              where + "malformed account or aging field")
        check(user not in seen, where + "malformed duplicate account")
        seen.add(user)
        if re.fullmatch(rb"[!*]+", password):
            continue
        if password == b"!unprovisioned":
            check(user == b"root" and "systemd-sysusers" in modules,
                  where + "exact-unprovisioned outside native root/module scope")
            unprovisioned = True
            continue
        check(bool(password), where + "empty password field")
        raise BootError(where + "unreviewed credential field")
    # Report only after every record has passed, not merely the root record.
    if unprovisioned and report is not None:
        report("C04.06-E02", "etc/shadow (native root unprovisioned marker; all records accepted)")


def audit_image(path, root_data, hosts, report=None):
    """Audit known identity/configuration namespaces; return inventory count.

    root_data is a guarded read-only callback for explicitly named root files.
    report optionally records individual successful evidence checks, never
    raw configuration. Structural/coverage errors stop immediately; member
    policy failures are collected to a bounded report and still reject the
    image. This is not a general scan of executable strings or arbitrary firmware.
    """
    entries = read_image(path)
    markers = [n for n in ("usr/lib/dracut/modules.txt", "lib/dracut/modules.txt") if n in entries]
    check(len(markers) == 1 and "init" in entries, "unrecognized startup artifact (expected dracut)")
    check(entries["init"][0] in (stat.S_IFREG, stat.S_IFLNK), "invalid dracut init")
    for name in ("etc", "usr", "usr/etc", "var", "run", "root", "home", "tmp"):
        if name in entries:
            check(entries[name][0] == stat.S_IFDIR, "non-directory startup state root: " + name)
    modules = regular(entries[markers[0]]).decode("utf-8").splitlines()
    check(modules and all(re.fullmatch(r"[A-Za-z0-9_-]+", m) for m in modules), "invalid dracut module inventory")
    check(len(set(modules)) == len(modules), "duplicate dracut modules")
    check(not any("squash" in m or "erofs" in m for m in modules), "unsupported nested filesystem image")
    check(not any(n.endswith(("/hostonly-files", "/hostonly-kernel-modules.txt"))
                  or PurePosixPath(n).name in ("squash.img", "squashfs.img", "erofs.img")
                  for n in entries), "host-specific or opaque dracut payload")

    empty = {"etc/hostname", "etc/machine-id", "etc/resolv.conf",
             "etc/fstab", "etc/crypttab", "etc/iscsi/iscsi.initramfs"}
    forbidden = {"etc/hostid", "etc/zfs/zpool.cache", "etc/lvm/devices/system.devices",
                 "var/lib/dbus/machine-id", "var/lib/systemd/random-seed",
                 "etc/machine-info", "etc/nbdtab", "etc/apt/auth.conf",
                 "etc/apt/apt.conf.d/90-rootfs-build", "etc/apt/apt.conf.d/90-vm-sandbox-build",
                 "etc/dpkg/dpkg.cfg.d/99mmdebstrap", "usr/sbin/policy-rc.d",
                 "etc/build-meta"}
    iqn = {"etc/initiatorname.iscsi", "etc/iscsi/initiatorname.iscsi"}
    # Documented generated content from dracut 106 and the already accepted
    # universal-network profile. Additional defaults require real evidence.
    generated = {
        "etc/systemd/network/zzzz-dracut-default.network.d/10-explicit-ip.conf": b"[Link]\nUnmanaged=yes\n",
        "etc/systemd/system/systemd-networkd-wait-online.service.d/90-dracut-ipv4.conf":
            b"[Service]\nExecStart=\nExecStart=/usr/lib/systemd/systemd-networkd-wait-online --any --ipv4\n",
        "etc/modprobe.d/nfs.conf": b"alias nfs4 nfs\n",
    }
    copied = {"etc/services", "etc/rpc", "etc/protocols", "etc/netconfig",
              "etc/modprobe.d/99-nbd-max.conf"}
    findings = []
    total = 0
    for name, entry in sorted(entries.items()):
        try:
            kind, nlink, data = entry
            if name in forbidden or name.startswith(("etc/ssh/ssh_host_", "etc/apt/auth.conf.d/",
                                                      "etc/iscsi/nodes/", "var/lib/iscsi/nodes/")) and kind != stat.S_IFDIR:
                raise BootError("forbidden startup identity/state: " + name)
            if name in empty:
                check(regular(entry) == b"", "nonempty startup identity/configuration: " + name)
            elif name == "etc/hosts":
                check(regular(entry) == hosts, "unexpected startup hosts")
            elif name in iqn:
                original = root_data("etc/iscsi/initiatorname.iscsi")
                check(original is not None and regular(entry) == original, "startup IQN differs from native rootfs identity")
            elif name in generated:
                check(regular(entry) == generated[name], "unexpected generated startup configuration: " + name)
            elif name in copied:
                content = regular(entry)
                check(content == root_data(name), "startup configuration differs from rootfs: " + name)
                if name == "etc/modprobe.d/99-nbd-max.conf":
                    check(re.fullmatch(rb"options nbd nbds_max=[1-9][0-9]*\n", content), "unexpected NBD module policy")
            elif name == "etc/cmdline.d/00-btrfs.conf":
                # C04.06-E01: dracut 106 90btrfs/installkernel writes this
                # even with hostonly_cmdline=no. Not a general cmdline allowance.
                check(regular(entry) == b" rd.driver.pre=btrfs\n",
                      "C04.06-E01 unexpected Btrfs pre-load configuration: " + name)
                check("btrfs" in modules, "C04.06-E01 Btrfs module missing: " + name)
                if report is not None:
                    report("C04.06-E01", name + " (exact native Btrfs pre-load; module present)")
            elif name == "etc/cmdline" or name.startswith("etc/cmdline.d/") and kind != stat.S_IFDIR:
                tokens = regular(entry).decode("utf-8").split()
                check(all(token in ("ro", "rw", "rd.btrfs=0") for token in tokens),
                      "unreviewed embedded boot arguments: " + name)
            elif name == "etc/mtab":
                check(kind == stat.S_IFLNK and bytes(data) == b"/proc/self/mounts", "unexpected startup mtab")
            elif name in ("var/run", "var/lock"):
                expected = {"var/run": (b"../run", b"/run"), "var/lock": (b"../run/lock", b"/run/lock")}[name]
                check(kind == stat.S_IFLNK and bytes(data) in expected, "unexpected runtime link: " + name)
            elif name == "etc/shadow":
                audit_shadow(entry, modules, report)
            elif name.startswith(("etc/", "usr/etc/", "var/", "run/", "root/", "home/", "tmp/")) and kind != stat.S_IFDIR:
                # Do not bless an arbitrary rootfs copy: the rootfs may itself
                # contain a configuration the current common rules do not inspect.
                raise BootError("unreviewed startup objects: " + name)
        except BootError as exc:
            total += 1
            if len(findings) < MAX_FINDINGS:
                reason = str(exc)
                category = ("UNKNOWN" if reason.startswith("unreviewed startup objects:")
                            else "REJECT")
                findings.append(member_finding(name, entry, category, reason))
        except UnicodeDecodeError:
            total += 1
            if len(findings) < MAX_FINDINGS:
                findings.append(member_finding(name, entry, "REJECT",
                                               "invalid configuration encoding"))
    if total:
        raise BootAuditError(findings, total)
    return len(entries)

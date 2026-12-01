"""Read-only builder-side audit of generic dracut initramfs (C04.06).

No extraction, target executables, shell, or host-path resolution of archive
links. Unknown configuration is evidence for review, not an implicit exception.
"""
import hashlib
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


# C04.06-E04: exact source/destination relations observed in R5 E04.
# Each entry is (dracut module, source directory, package).
HOOK_SOURCES = {
    "cleanup/90-cleanup-iscsi.sh": ("iscsi", "95iscsi", "dracut-network"),
    "cleanup/99-nfsroot-cleanup.sh": ("nfs", "95nfs", "dracut-network"),
    "cmdline/00-parse-root.sh": ("dracut-systemd", "98dracut-systemd", "dracut-core"),
    "cmdline/30-parse-lunmask.sh": ("lunmask", "95lunmask", "dracut-core"),
    "cmdline/30-parse-lvm.sh": ("lvm", "90lvm", "dracut-core"),
    "cmdline/90-parse-iscsiroot.sh": ("iscsi", "95iscsi", "dracut-network"),
    "cmdline/90-parse-nbdroot.sh": ("nbd", "95nbd", "dracut-network"),
    "cmdline/90-parse-nfsroot.sh": ("nfs", "95nfs", "dracut-network"),
    "cmdline/91-dhcp-root.sh": ("net-lib", "45net-lib", "dracut-network"),
    "cmdline/95-parse-virtiofs.sh": ("virtiofs", "95virtiofs", "dracut-core"),
    "cmdline/99-networkd-config.sh": ("systemd-networkd", "01systemd-networkd", "dracut-network"),
    "initqueue/settled/99-networkd-run.sh": ("systemd-networkd", "01systemd-networkd", "dracut-network"),
    "initqueue/timeout/99-rootfallback.sh": ("rootfs-block", "95rootfs-block", "dracut-core"),
    "pre-mount/99-mount-virtiofs.sh": ("virtiofs", "95virtiofs", "dracut-core"),
    "pre-pivot/10-overlay-mount.sh": ("overlay-root", "90overlay-root", "dracut-core"),
    "pre-trigger/01-load-modsign-keys.sh": ("modsign", "03modsign", "dracut-core"),
    "pre-udev/30-dm-pre-udev.sh": ("dm", "90dm", "dracut-core"),
    "pre-udev/50-ifname-genrules.sh": ("net-lib", "45net-lib", "dracut-network"),
    "pre-udev/99-nfs-start-rpc.sh": ("nfs", "95nfs", "dracut-network"),
    "shutdown/25-dm-shutdown.sh": ("dm", "90dm", "dracut-core"),
}
DRACUT_FILES = {
    "etc/udev/rules.d/11-dm.rules": ("dm", "90dm", "11-dm.rules", "dracut-core"),
    "etc/udev/rules.d/59-persistent-storage.rules": ("rootfs-block", "95rootfs-block", "59-persistent-storage.rules", "dracut-core"),
    "etc/udev/rules.d/61-persistent-storage.rules": ("rootfs-block", "95rootfs-block", "61-persistent-storage.rules", "dracut-core"),
    "etc/udev/rules.d/64-lvm.rules": ("lvm", "90lvm", "64-lvm.rules", "dracut-core"),
    "etc/systemd/network/zzzz-dracut-default.network": ("systemd-networkd", "01systemd-networkd", "99-default.network", "dracut-network"),
}
DRACUT_UNITS = (
    "dracut-cmdline-ask.service", "dracut-cmdline.service", "dracut-initqueue.service",
    "dracut-mount.service", "dracut-pre-mount.service", "dracut-pre-pivot.service",
    "dracut-pre-trigger.service", "dracut-pre-udev.service",
)
UNIT_LINKS = {
    "dbus-org.freedesktop.network1.service": ("systemd-networkd", "systemd-networkd.service", "systemd"),
    "initrd.target.wants/systemd-networkd-wait-online.service": ("systemd-networkd", "systemd-networkd-wait-online.service", "systemd"),
    "multi-user.target.wants/systemd-networkd.service": ("systemd-networkd", "systemd-networkd.service", "systemd"),
    "network-online.target.wants/systemd-networkd-wait-online.service": ("systemd-networkd", "systemd-networkd-wait-online.service", "systemd"),
    "sockets.target.wants/iscsid.socket": ("iscsi", "iscsid.socket", "open-iscsi"),
    "sockets.target.wants/systemd-networkd.socket": ("systemd-networkd", "systemd-networkd.socket", "systemd"),
    "sysinit.target.wants/systemd-network-generator.service": ("systemd-networkd", "systemd-network-generator.service", "systemd"),
}
UNIT_LINKS.update({"initrd.target.wants/" + unit: ("dracut-systemd", unit, "dracut-core")
                   for unit in DRACUT_UNITS})


class NativePackageFiles:
    """Check explicitly reviewed source files against installed dpkg metadata.

    Local MD5 metadata is a consistency check, not an independent trust root.
    No package-owned arbitrary path, modified conffile, or directory exemption.
    """

    def __init__(self, root_data):
        self.root_data = root_data
        self.status = None
        self.manifests = {}

    def package(self, package):
        if self.status is None:
            raw = self.root_data("var/lib/dpkg/status")
            check(raw is not None, "native package metadata missing")
            self.status = {}
            for paragraph in raw.split(b"\n\n"):
                fields = {}
                current = None
                for line in paragraph.splitlines():
                    if line.startswith((b" ", b"\t")) and current is not None:
                        fields[current] += b"\n" + line
                    elif b":" in line:
                        current, value = line.split(b":", 1)
                        fields[current] = value.lstrip(b" ")
                    else:
                        current = None
                if fields.get(b"Status") == b"install ok installed":
                    key = fields.get(b"Package", b"")
                    self.status.setdefault(key, []).append(fields)
        matches = self.status.get(package.encode(), [])
        check(len(matches) == 1, "native source package missing or ambiguous: " + package)
        return matches[0]

    def source(self, package, path):
        fields = self.package(package)
        arch = fields.get(b"Architecture", b"")
        check(re.fullmatch(rb"[a-z0-9-]+", arch), "invalid native package architecture")
        if package not in self.manifests:
            sums = {}
            stem = "var/lib/dpkg/info/" + package
            for suffix in (".md5sums", ":" + arch.decode("ascii") + ".md5sums"):
                raw = self.root_data(stem + suffix)
                if raw is None:
                    continue
                for line in raw.splitlines():
                    parts = line.split(None, 1)
                    if len(parts) == 2 and re.fullmatch(rb"[0-9a-f]{32}", parts[0]):
                        sums.setdefault(parts[1], set()).add(parts[0])
            for line in fields.get(b"Conffiles", b"").splitlines():
                parts = line.split()
                if len(parts) == 2 and parts[0].startswith(b"/") and re.fullmatch(rb"[0-9a-f]{32}", parts[1]):
                    sums.setdefault(parts[0][1:], set()).add(parts[1])
            self.manifests[package] = sums
        expected = self.manifests[package].get(path.encode(), set())
        check(len(expected) == 1, "native source digest missing or ambiguous: " + package + ":" + path)
        data = self.root_data(path)
        check(data is not None and hashlib.md5(data, usedforsecurity=False).hexdigest().encode() in expected,
              "native source differs from installed package metadata: " + package + ":" + path)
        return data


def audit_account_backup(name, entry, entries, modules, root_data):
    """C04.06-E08: only pre-sysusers native account copies, not arbitrary history."""
    check("systemd" in modules and "systemd-sysusers" in modules,
          "account backup native module missing")
    source = name[:-1]
    check(source in entries, "account backup current database missing")
    original = root_data(source)
    check(original is not None, "account backup rootfs database missing")
    passwd = name == "etc/passwd-"
    # 00systemd installs only these rows before 60systemd-sysusers.
    allowed = ({b"adm", b"systemd-network"} if passwd else
               {b"wheel", b"adm", b"utmp", b"root", b"systemd-network"})
    root_rows = original.split(b"\n")
    current_rows = regular(entries[source]).split(b"\n")
    rows = regular(entry).split(b"\n")
    if rows[-1] == b"":
        rows.pop()
    check(bool(rows), "account backup empty")
    seen = set()
    for number, row in enumerate(rows, 1):
        where = "account backup line %d: " % number
        fields = row.split(b":")
        check(len(fields) == (7 if passwd else 4)
              and all(32 <= ch <= 126 for ch in row), where + "malformed record")
        account, password = fields[:2]
        check(account in allowed and account not in seen,
              where + "unreviewed or duplicate native account")
        seen.add(account)
        check(password == b"x", where + "unreviewed credential field")
        ids = fields[2:4] if passwd else fields[2:3]
        check(all(re.fullmatch(rb"(?:0|[1-9][0-9]{0,4})", v) for v in ids),
              where + "malformed numeric identity")
        check(all(int(v) <= 999 or int(v) == 65534 for v in ids),
              where + "non-system numeric identity")
        if passwd:
            check(int(ids[0]) != 0 and int(ids[1]) != 0,
                  where + "privileged non-root account")
            check(fields[5].startswith(b"/") and not fields[5].startswith(b"/home/")
                  and fields[5] != b"/home" and b".." not in fields[5].split(b"/")
                  and fields[6] in (b"/usr/sbin/nologin", b"/sbin/nologin", b"/bin/false", b"/usr/bin/false"),
                  where + "unreviewed home or login shell")
        else:
            check((ids[0] == b"0") == (account == b"root") and fields[3] == b"",
                  where + "unreviewed group identity or membership")
        # Exact existing source and surviving current row are both necessary.
        # Neither can independently authorize a new name or historical secret.
        check(root_rows.count(row) == 1 and current_rows.count(row) == 1,
              where + "native source or current row differs")
        for database in (root_rows, current_rows):
            check(sum(r.split(b":", 1)[0] == account for r in database) == 1,
                  where + "ambiguous native account")
    return len(rows)


def audit_gshadow(entry, entries, modules, root_data):
    """C04.06-E09: locked native group credentials, no membership grants."""
    check("systemd-sysusers" in modules, "gshadow native module missing")
    check("etc/group" in entries, "gshadow current group database missing")
    root = root_data("etc/group")
    check(root is not None, "gshadow root group database missing")
    current = regular(entries["etc/group"]).split(b"\n")
    original = root.split(b"\n")
    rows = regular(entry).split(b"\n")
    if rows[-1] == b"":
        rows.pop()
    check(bool(rows), "gshadow empty")
    seen = set()
    for number, row in enumerate(rows, 1):
        where = "gshadow line %d: " % number
        fields = row.split(b":")
        check(len(fields) == 4 and all(32 <= ch <= 126 for ch in row),
              where + "malformed record")
        name, password, admins, members = fields
        check(re.fullmatch(rb"[A-Za-z_][A-Za-z0-9_.-]*\$?", name)
              and name not in seen, where + "malformed or duplicate group")
        seen.add(name)
        check(re.fullmatch(rb"[!*]+", password), where + "unreviewed credential field")
        check(not admins and not members, where + "unreviewed group grants")
        for label, database in (("image", current), ("rootfs", original)):
            matches = [r.split(b":") for r in database if r.split(b":", 1)[0] == name]
            prefix = where + label + " group source: "
            check(len(matches) == 1 and len(matches[0]) == 4,
                  prefix + "missing, ambiguous or malformed record")
            group = matches[0]
            check(group[1] == b"x", prefix + "credential field not placeholder")
            if group[3]:
                # Native sudo/users groups are independently created in the
                # initramfs. A rootfs-only grant is not an image grant.
                native_gid = {b"sudo": b"27", b"users": b"100"}.get(name)
                check(label == "rootfs" and native_gid is not None and group[2] == native_gid,
                      prefix + "nonempty membership; native group class=" +
                      ({b"users": "users", b"nogroup": "nogroup",
                        b"adm": "adm", b"systemd-journal": "systemd-journal",
                        b"sudo": "sudo"}.get(name, "other")))
                image_group = [r.split(b":") for r in current if r.split(b":", 1)[0] == name]
                check(image_group == [[name, b"x", native_gid, b""]],
                      prefix + "native image identity differs")
                users = group[3].split(b",")
                check(len(set(users)) == len(users) and all(
                    re.fullmatch(rb"[A-Za-z_][A-Za-z0-9_.-]*\$?", u) for u in users),
                    prefix + "malformed rootfs membership")
                passwd = root_data("etc/passwd")
                check(passwd is not None, prefix + "rootfs member database missing")
                for user in users:
                    matches = [r.split(b":") for r in passwd.split(b"\n")
                               if r.split(b":", 1)[0] == user]
                    check(len(matches) == 1 and len(matches[0]) == 7
                          and matches[0][1] == b"x"
                          and re.fullmatch(rb"[1-9][0-9]{0,9}", matches[0][2])
                          and 1000 <= int(matches[0][2]) < 4294967295,
                          prefix + "unreviewed rootfs member identity")
            check(re.fullmatch(rb"(?:0|[1-9][0-9]{0,4})", group[2]),
                  prefix + "malformed numeric identity")
            gid = int(group[2])
            check((gid <= 999 or gid == 65534) and ((gid == 0) == (name == b"root")),
                  prefix + "unreviewed group identity")
    return len(rows)


def audit_native(name, entry, entries, modules, native, report):
    """Explicit native objects found in E04, not an exemption for their parent."""
    def accepted(rule, detail):
        if report is not None:
            report(rule, name + " (" + detail + ")")
        return True

    def module(required):
        check(required in modules, "native module missing: " + required)

    def exact_link(target):
        check(entry[0] == stat.S_IFLNK and entry[1] == 1 and bytes(entry[2]) == target,
              "unexpected native link: " + name)

    def package_copy(package, path, target_entry=entry):
        check(regular(target_entry) == native.source(package, path),
              "native copy differs from reviewed package source: " + name)

    def dracut_path(directory, filename):
        return "usr/lib/dracut/modules.d/" + directory + "/" + filename

    if name == "etc/gshadow":
        count = audit_gshadow(entry, entries, modules, native.root_data)
        return accepted("C04.06-E09", "locked native group credentials; %d safe rows" % count)
    if name in ("etc/passwd-", "etc/group-"):
        count = audit_account_backup(name, entry, entries, modules, native.root_data)
        return accepted("C04.06-E08", "native pre-sysusers backup; %d exact safe rows" % count)
    if name == "var/lib/iscsi/nodes/.dracut":
        module("iscsi")
        check(regular(entry) == b"", "unexpected iSCSI native placeholder")
        return accepted("C04.06-E03", "empty native iSCSI placeholder; module present")
    if name in ("etc/.pwd.lock", "etc/fstab.empty"):
        module("systemd-sysusers" if name == "etc/.pwd.lock" else "fs-lib")
        check(regular(entry) == b"", "unexpected native empty placeholder: " + name)
        return accepted("C04.06-E05", "empty native placeholder")
    hook_prefix = "var/lib/dracut/hooks/"
    if name.startswith(hook_prefix) and name[len(hook_prefix):] in HOOK_SOURCES:
        rel = name[len(hook_prefix):]
        mod, directory, package = HOOK_SOURCES[rel]
        module(mod)
        filename = rel.rsplit("/", 1)[1][3:]
        package_copy(package, dracut_path(directory, filename))
        return accepted("C04.06-E04", "native hook; package source verified")
    if name in DRACUT_FILES:
        mod, directory, filename, package = DRACUT_FILES[name]
        module(mod)
        package_copy(package, dracut_path(directory, filename))
        return accepted("C04.06-E04", "native module file; package source verified")
    unit_prefix = "etc/systemd/system/"
    if name.startswith(unit_prefix) and name[len(unit_prefix):] in UNIT_LINKS:
        mod, unit, package = UNIT_LINKS[name[len(unit_prefix):]]
        module(mod)
        target = "usr/lib/systemd/system/" + unit
        exact_link(("/" + target).encode())
        check(target in entries, "native unit target missing: " + name)
        source = dracut_path("98dracut-systemd", unit) if package == "dracut-core" else target
        package_copy(package, source, entries[target])
        return accepted("C04.06-E06", "native unit link; package target verified")
    if name == "etc/conf.d/systemd.conf":
        module("systemd")
        expected = (b'systemdutildir="/usr/lib/systemd"\n'
                    b'systemdsystemunitdir="/usr/lib/systemd/system"\n'
                    b'systemdsystemconfdir="/etc/systemd/system"\n'
                    b'systemdnetworkconfdir="/etc/systemd/network"\n')
        check(regular(entry) == expected, "unexpected native systemd directories")
        return accepted("C04.06-E06", "exact standard systemd directories")
    if name in ("etc/initrd-release", "etc/os-release"):
        module("dracut-systemd")
        target = b"../usr/lib/initrd-release" if name == "etc/initrd-release" else b"initrd-release"
        exact_link(target)
        check("usr/lib/initrd-release" in entries, "native release target missing")
        regular(entries["usr/lib/initrd-release"])
        return accepted("C04.06-E06", "exact initrd release link; regular image target")
    if name == "etc/alternatives/awk":
        for binary in ("mawk", "gawk"):
            target = "usr/bin/" + binary
            if entry[0] == stat.S_IFLNK and entry[1] == 1 and bytes(entry[2]) == ("../../" + target).encode():
                check(target in entries, "native awk target missing")
                package_copy(binary, target, entries[target])
                return accepted("C04.06-E06", "native awk alternative; package target verified")
        raise BootError("unreviewed awk alternative")
    copies = {
        "etc/idmapd.conf": ("nfs", "nfs-common", "usr/share/nfs-common/conffiles/idmapd.conf"),
        "etc/iscsi/iscsid.conf": ("iscsi", "open-iscsi", "etc/iscsi/iscsid.conf"),
        "etc/nsswitch.conf": ("systemd", "libc-bin", "usr/share/libc-bin/nsswitch.conf"),
        "etc/ld.so.conf": ("base", "libc-bin", "etc/ld.so.conf"),
        "etc/ld.so.conf.d/libc.conf": ("base", "libc-bin", "etc/ld.so.conf.d/libc.conf"),
        "etc/ld.so.conf.d/x86_64-linux-gnu.conf": ("base", "libc6", "etc/ld.so.conf.d/x86_64-linux-gnu.conf"),
    }
    if name in copies:
        mod, package, path = copies[name]
        module(mod)
        package_copy(package, path)
        # The root copy must independently match the native bytes too.
        check(regular(entry) == native.root_data(name), "native config differs from rootfs: " + name)
        return accepted("C04.06-E07", "native configuration; package and rootfs bytes verified")
    return False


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
    native = NativePackageFiles(root_data)
    findings = []
    total = 0
    for name, entry in sorted(entries.items()):
        try:
            kind, nlink, data = entry
            if audit_native(name, entry, entries, modules, native, report):
                continue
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

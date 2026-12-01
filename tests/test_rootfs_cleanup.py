import gzip
import hashlib
import lzma
import os
import stat
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/rootfs-cleanup.py"
sys.path.insert(0, str(SCRIPT.parent))
from rootfs_boot import BootAuditError, BootError, MAX_FINDINGS, audit_image, read_image


def cpio(members, crc=False):
    """Minimal byte-exact newc/crc fixture; never extracts archive members."""
    result = bytearray()
    all_members = list(members) + [("TRAILER!!!", 0, b"", 1)]
    for ino, (name, mode, data, links) in enumerate(all_members, 1):
        raw = name.encode() + b"\0"
        fields = (ino, mode, 0, 0, links, 0, len(data), 0, 0, 0, 0, len(raw),
                  (sum(data) & 0xffffffff) if crc else 0)
        result.extend((b"070702" if crc else b"070701")
                      + "".join("%08x" % n for n in fields).encode() + raw)
        result.extend(b"\0" * (-len(result) % 4))
        result.extend(data)
        result.extend(b"\0" * (-len(result) % 4))
    result.extend(b"\0" * (-len(result) % 512))
    return bytes(result)


def file_member(name, data, links=1):
    return name, stat.S_IFREG | 0o644, data, links


def dir_member(name):
    return name, stat.S_IFDIR | 0o755, b"", 2


def link_member(name, target):
    return name, stat.S_IFLNK | 0o777, target, 1


def dracut_members():
    return [dir_member("."), file_member("usr/lib/dracut/modules.txt", b"base\nnetwork\nnfs\nnbd\n"),
            link_member("init", b"/usr/lib/systemd/systemd"),
            file_member("etc/machine-id", b""), file_member("etc/cmdline.d/base.conf", b"ro\n"),
            file_member("etc/systemd/network/zzzz-dracut-default.network.d/10-explicit-ip.conf",
                        b"[Link]\nUnmanaged=yes\n")]


def early_cpio():
    return cpio([dir_member("."), file_member("early_cpio", b"1\n"),
                 dir_member("kernel"), dir_member("kernel/x86"),
                 dir_member("kernel/x86/microcode"),
                 file_member("kernel/x86/microcode/GenuineIntel.bin", b"\x01\x02")])


class BootReaderTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "initrd"

    def audit(self, image, root_files=None, report=None):
        self.path.write_bytes(image)
        return audit_image(self.path, (root_files or {}).get, b"canonical hosts\n", report=report)

    def test_boot_reader_supported_formats(self):
        raw = cpio(dracut_members())
        zstd = subprocess.run(["/usr/bin/zstd", "-q", "-c"], input=raw,
                              stdout=subprocess.PIPE, check=True).stdout
        for image in (raw, cpio(dracut_members(), crc=True), gzip.compress(raw),
                      lzma.compress(raw), zstd, early_cpio() + zstd,
                      early_cpio() + raw):
            with self.subTest(magic=image[:6]):
                self.assertEqual(self.audit(image), len(dracut_members()))

    def test_boot_reader_identity_and_policy(self):
        iqn = b"InitiatorName=iqn.2025-01.net.home:native\n"
        root_files = {"etc/iscsi/initiatorname.iscsi": iqn}
        for name in ("etc/initiatorname.iscsi", "etc/iscsi/initiatorname.iscsi"):
            self.assertGreater(self.audit(cpio(dracut_members() + [file_member(name, iqn)]), root_files), 0)
            with self.assertRaisesRegex(BootError, "IQN differs"):
                self.audit(cpio(dracut_members() + [file_member(name, iqn + b"# foreign\n")]), root_files)
            with self.assertRaisesRegex(BootError, "IQN differs"):
                self.audit(cpio(dracut_members() + [file_member(name, iqn)]))
        cases = [
            ("etc/hostname", b"builder\n", "nonempty startup identity"),
            ("etc/resolv.conf", b"nameserver 192.0.2.2\n", "nonempty startup identity"),
            ("etc/hosts", b"192.0.2.2 builder\n", "unexpected startup hosts"),
            ("etc/cmdline.d/99-host.conf", b"root=nbd:192.0.2.2:ROOTFS\n", "embedded boot arguments"),
            ("etc/cmdline.d/99-host.conf", b"rd.iscsi.password=secret\n", "embedded boot arguments"),
            ("etc/fstab", b"UUID=fixture / xfs defaults 0 0\n", "nonempty startup identity"),
            ("etc/shadow", b"root:$6$secret:0:0:99999:7:::\n", "unreviewed credential field"),
            ("etc/hostid", b"\x00\x01", "forbidden startup"),
            ("etc/nbdtab", b"nbd0 fixture ROOTFS\n", "forbidden startup"),
            ("etc/ssh/ssh_host_rsa_key", b"private key", "forbidden startup"),
            ("etc/systemd/network/50-unknown.network", b"[Match]\nName=fixture\n", "unreviewed startup"),
            ("var/lib/unknown/state", b"instance", "unreviewed startup"),
        ]
        for name, content, error in cases:
            with self.subTest(name=name), self.assertRaisesRegex(BootError, error):
                self.audit(cpio(dracut_members() + [file_member(name, content)]))
        with self.assertRaisesRegex(BootError, "nonempty startup identity"):
            self.audit(cpio([m for m in dracut_members() if m[0] != "etc/machine-id"]
                            + [file_member("etc/machine-id", b"abcd\n")]))

    def test_boot_reader_rejects_unsafe_archives(self):
        raw = cpio(dracut_members())
        cases = [
            (b"not an image", "unsupported initramfs compression"),
            (raw[:200], "truncated CPIO"),
            (raw + raw, "additional CPIO"),
            (gzip.compress(raw + raw), "additional CPIO"),
            (gzip.compress(raw)[:-8], "decompression failed"),
            (cpio([file_member("init", b"fake")]), "unrecognized startup artifact"),
            (cpio(dracut_members() + [file_member("etc/machine-id", b"")]), "duplicate CPIO"),
            (cpio(dracut_members() + [file_member("../escape", b"x")]), "unsafe CPIO path"),
            (cpio(dracut_members() + [link_member("etc", b"/outside")]), "non-directory CPIO ancestor"),
            (cpio(dracut_members() + [file_member("etc/hostname", b"", links=2)]), "single-link"),
            (cpio(dracut_members() + [file_member("usr/lib/dracut/hostonly-files", b"")]), "host-specific"),
            (cpio(dracut_members() + [file_member("usr/lib/dracut/squash.img", b"opaque")]), "opaque"),
            (cpio([file_member("early_cpio", b"1\n"), file_member("etc/hostname", b"host")]) + raw,
             "unreviewed early CPIO"),
        ]
        for image, error in cases:
            with self.subTest(error=error), self.assertRaisesRegex(BootError, error):
                self.audit(image)

    def test_native_btrfs_preload_evidence(self):
        name = "etc/cmdline.d/00-btrfs.conf"
        body = b" rd.driver.pre=btrfs\n"
        members = [m for m in dracut_members() if m[0] != "usr/lib/dracut/modules.txt"]
        members.append(file_member("usr/lib/dracut/modules.txt", b"base\nbtrfs\n"))
        reports = []
        report = lambda rule, detail: reports.append((rule, detail))
        self.audit(cpio(members + [file_member(name, body)]), report=report)
        self.assertEqual(len(reports), 1)
        self.assertEqual(reports[0][0], "C04.06-E01")
        self.assertIn(name, reports[0][1])
        self.assertIn("exact native Btrfs pre-load", reports[0][1])
        # Absence is normal. No positive evidence is logged for an absent file.
        reports.clear()
        self.audit(cpio(members), report=report)
        self.assertEqual(reports, [])
        # Missing module, unexpected exact content, type or link count fail.
        for member in (
            file_member(name, b"rd.driver.pre=btrfs\n"),
            file_member(name, body + b"root=UUID=fixture\n"),
            file_member(name, body + b"ip=192.0.2.4\n"),
            file_member(name, body + b"rd.iscsi.password=SECRET-FIXTURE\n"),
            file_member(name, b" rd.driver.pre=xfs\n"),
            file_member(name, body + body),
            file_member(name, body, links=2),
            link_member(name, b"/etc/other"),
            dir_member(name),
        ):
            with self.subTest(member=member[0:2]):
                reports.clear()
                with self.assertRaises(BootError) as error:
                    self.audit(cpio(members + [member]), report=report)
                self.assertNotIn("SECRET-FIXTURE", str(error.exception))
                self.assertEqual(reports, [])
        with self.assertRaisesRegex(BootError, "Btrfs module missing"):
            self.audit(cpio(dracut_members() + [file_member(name, body)]))
        with self.assertRaisesRegex(BootError, "unreviewed embedded boot arguments"):
            self.audit(cpio(members + [file_member("etc/cmdline.d/other.conf", body)]))

    def test_native_shadow_unprovisioned_evidence(self):
        name = "etc/shadow"
        members = [m for m in dracut_members() if m[0] != "usr/lib/dracut/modules.txt"]
        members.append(file_member("usr/lib/dracut/modules.txt", b"base\nsystemd-sysusers\n"))
        root = b"root:!unprovisioned:20336::::::\n"
        locked = b"daemon:!*:20336::::::\nnobody:*:20336::::::\n"
        reports = []
        report = lambda rule, detail: reports.append((rule, detail))
        self.audit(cpio(members + [file_member(name, root + locked)]), report=report)
        self.assertEqual(reports, [("C04.06-E02",
                         "etc/shadow (native root unprovisioned marker; all records accepted)")])
        reports.clear()
        self.audit(cpio(members), report=report)
        self.audit(cpio(dracut_members() + [file_member(name, b"root:!!:20336::::::\n" + locked)]),
                   report=report)
        self.assertEqual(reports, [])
        # The known marker is scoped to root and the corresponding module.
        with self.assertRaisesRegex(BootError, "outside native root/module scope"):
            self.audit(cpio(dracut_members() + [file_member(name, root)]))
        cases = (
            (b"daemon:!unprovisioned:20336::::::\n", "outside native root/module scope"),
            (b"root::20336::::::\n", "empty password field"),
            (b"root:$6$SECRET-FIXTURE:20336::::::\n", "unreviewed credential field"),
            (b"root:$y$SECRET-FIXTURE:20336::::::\n", "unreviewed credential field"),
            (b"root:!$6$SECRET-FIXTURE:20336::::::\n", "unreviewed credential field"),
            (b"root:!unprovisionedX:20336::::::\n", "unreviewed credential field"),
            (b"root:!unprovisioned :20336::::::\n", "unreviewed credential field"),
            (root + b"daemon:!$y$SECRET-FIXTURE:20336::::::\n", "line 2: unreviewed credential field"),
            (root + b"root:!:20336::::::\n", "malformed duplicate account"),
            (b"root:!:20336\n", "malformed record"),
            (b":!:20336::::::\n", "malformed account"),
            (b"root:!:SECRET-FIXTURE::::::\n", "malformed account or aging field"),
            (b"root:!:\xff::::::\n", "malformed record"),
            (b"root:!:20336::::::\r\n", "malformed record"),
            (root + b"\n", "malformed record"),
            (b"", "malformed empty file"),
        )
        for i, (body, error) in enumerate(cases):
            with self.subTest(case=i):
                with self.assertRaisesRegex(BootError, error) as exc:
                    self.audit(cpio(members + [file_member(name, body)]), report=report)
                self.assertNotIn("SECRET-FIXTURE", str(exc.exception))
                self.assertEqual(reports, [])
        for member in (file_member(name, root, links=2), link_member(name, b"/etc/other"),
                       dir_member(name)):
            with self.subTest(kind=member[1]), self.assertRaisesRegex(BootError, "malformed file"):
                self.audit(cpio(members + [member]), report=report)
        self.assertEqual(reports, [])

    def test_batch_member_findings_and_independent_positive_evidence(self):
        members = [m for m in dracut_members() if m[0] != "usr/lib/dracut/modules.txt"]
        members.append(file_member("usr/lib/dracut/modules.txt", b"base\nbtrfs\nsystemd-sysusers\n"))
        members.extend([
            file_member("etc/apt/auth.conf", b"SECRET-FIXTURE"),
            file_member("etc/cmdline.d/00-btrfs.conf", b" rd.driver.pre=btrfs\n"),
            file_member("etc/cmdline.d/99-host.conf", b"\xffSECRET-FIXTURE"),
            file_member("etc/hostname", b"builder\n"),
            file_member("etc/shadow", b"root:!unprovisioned:20336::::::\n"),
            file_member("etc/unreviewed.conf", b"SECRET-FIXTURE"),
            link_member("etc/unreviewed.link", b"/SECRET-FIXTURE"),
            file_member("var/lib/iscsi/nodes/.dracut", b""),
            file_member("var/lib/iscsi/nodes/SECRET-FIXTURE/session", b"x"),
        ])
        reports = []
        raw = cpio(members)
        with self.assertRaises(BootAuditError) as result:
            self.audit(raw, report=lambda rule, detail: reports.append(rule))
        exc = result.exception
        self.assertEqual(exc.total, 7)
        self.assertEqual(len(exc.findings), 7)
        joined = "\n".join(exc.findings)
        for reason in ("forbidden startup identity/state", "invalid configuration encoding",
                       "nonempty startup identity", "UNKNOWN path=etc/unreviewed.conf type=regular",
                       "UNKNOWN path=etc/unreviewed.link type=symlink",
                       "path=var/lib/iscsi/nodes/.dracut type=regular bytes=0 nlink=1",
                       "path=var/lib/iscsi/nodes/<redacted>"):
            self.assertIn(reason, joined)
        self.assertNotIn("SECRET-FIXTURE", joined + str(exc))
        self.assertEqual(reports, ["C04.06-E01", "C04.06-E02"])
        self.assertEqual(self.path.read_bytes(), raw)
        # Structural errors must not enter member collection or emit positives.
        reports.clear()
        with self.assertRaises(BootError) as result:
            self.audit(cpio(members + [file_member("../escape", b"")]),
                       report=lambda rule, detail: reports.append(rule))
        self.assertNotIsInstance(result.exception, BootAuditError)
        self.assertEqual(reports, [])

    def test_batch_finding_limit_never_approves_image(self):
        members = dracut_members() + [
            file_member("etc/unknown-%04d" % i, b"x") for i in range(MAX_FINDINGS + 3)]
        with self.assertRaises(BootAuditError) as result:
            self.audit(cpio(members))
        self.assertEqual(result.exception.total, MAX_FINDINGS + 3)
        self.assertEqual(len(result.exception.findings), MAX_FINDINGS)
        self.assertIn("unknown-0000", result.exception.findings[0])

    def test_native_package_objects_are_exact_and_scoped(self):
        base = [m for m in dracut_members() if m[0] != "usr/lib/dracut/modules.txt"]
        base.append(file_member("usr/lib/dracut/modules.txt", b"base\niscsi\nnbd\nsystemd\nsystemd-networkd\nfs-lib\nsystemd-sysusers\ndracut-systemd\n"))
        src = "usr/lib/dracut/modules.d/95nbd/parse-nbdroot.sh"
        hook = "var/lib/dracut/hooks/cmdline/90-parse-nbdroot.sh"
        unit = "usr/lib/systemd/system/systemd-networkd.service"
        link = "etc/systemd/system/multi-user.target.wants/systemd-networkd.service"
        native = b"native fixture\n"
        unitdata = b"[Service]\nExecStart=/usr/lib/systemd/systemd-networkd\n"
        def md5line(path, data):
            return hashlib.md5(data, usedforsecurity=False).hexdigest().encode() + b"  " + path.encode() + b"\n"
        root = {src: native, unit: unitdata,
                "var/lib/dpkg/status": b"Package: dracut-network\nStatus: install ok installed\nArchitecture: all\n\nPackage: systemd\nStatus: install ok installed\nArchitecture: amd64\n",
                "var/lib/dpkg/info/dracut-network.md5sums": md5line(src, native),
                "var/lib/dpkg/info/systemd.md5sums": md5line(unit, unitdata)}
        members = base + [file_member(hook, native), file_member(unit, unitdata),
                          link_member(link, ("/" + unit).encode()),
                          file_member("var/lib/iscsi/nodes/.dracut", b""),
                          file_member("etc/.pwd.lock", b""), file_member("etc/fstab.empty", b"")]
        evidence = []
        self.audit(cpio(members), root, lambda rule, detail: evidence.append(rule))
        self.assertEqual(sorted(evidence), sorted(["C04.06-E03", "C04.06-E04", "C04.06-E05",
                                                   "C04.06-E05", "C04.06-E06"]))
        for bad in (
            file_member(hook, b"changed"),
            file_member("var/lib/iscsi/nodes/.dracut", b"secret"),
            link_member(link, b"/etc/unknown.service"),
            file_member(unit, b"changed unit"),
            file_member("var/lib/dracut/hooks/cmdline/91-parse-nbdroot.sh", native),
            file_member("var/lib/iscsi/nodes/other", b""),
            file_member("etc/.pwd.lock", b"x"),
        ):
            with self.subTest(path=bad[0]):
                variant = [m for m in members if m[0] != bad[0]] + [bad]
                with self.assertRaises(BootAuditError):
                    self.audit(cpio(variant), root)
        with self.assertRaisesRegex(BootAuditError, "native source differs"):
            self.audit(cpio(members), dict(root, **{src: b"changed source"}))
        with self.assertRaisesRegex(BootAuditError, "native module missing"):
            self.audit(cpio(dracut_members() + [file_member("var/lib/iscsi/nodes/.dracut", b"")]))
        with self.assertRaisesRegex(BootAuditError, "digest missing"):
            self.audit(cpio(members), dict(root, **{"var/lib/dpkg/info/dracut-network.md5sums": b""}))

    def test_native_config_requires_package_and_root_bytes(self):
        name = "etc/iscsi/iscsid.conf"
        body = b"node.startup = manual\n"
        digest = hashlib.md5(body, usedforsecurity=False).hexdigest().encode()
        members = [m for m in dracut_members() if m[0] != "usr/lib/dracut/modules.txt"]
        members.extend([file_member("usr/lib/dracut/modules.txt", b"base\niscsi\n"),
                        file_member(name, body)])
        root = {name: body, "var/lib/dpkg/status":
                b"Package: open-iscsi\nStatus: install ok installed\nArchitecture: amd64\nConffiles:\n /etc/iscsi/iscsid.conf " + digest + b"\n"}
        # dpkg's Conffiles field has no space after the colon.
        self.audit(cpio(members), root)
        modified = b"node.session.auth.password = SECRET-FIXTURE\n"
        members[-1] = file_member(name, modified)
        with self.assertRaises(BootAuditError) as exc:
            self.audit(cpio(members), dict(root, **{name: modified}))
        self.assertNotIn("SECRET-FIXTURE", str(exc.exception))

    def test_native_gshadow_requires_locked_credentials_and_no_grants(self):
        base = [m for m in dracut_members() if m[0] != "usr/lib/dracut/modules.txt"]
        base.append(file_member("usr/lib/dracut/modules.txt", b"base\nsystemd-sysusers\n"))
        group = b"root:x:0:\ndaemon:x:1:\n"
        base.append(file_member("etc/group", group))
        root = {"etc/group": group}
        good = b"daemon:!*::\n"
        reports = []
        with self.assertRaises(BootAuditError) as exc:
            self.audit(cpio(base + [file_member("etc/gshadow", good)]), root,
                       lambda rule, detail: reports.append(rule))
        self.assertEqual(exc.exception.total, 1)
        self.assertEqual(reports, ["C04.06-E09"])
        for bad in (b"daemon:SECRET-FIXTURE::\n", b"daemon:::\n",
                    b"daemon:!:root:\n", b"daemon:!::root\n", good + good,
                    b"unknown:!::\n"):
            with self.subTest():
                with self.assertRaises(BootAuditError) as exc:
                    self.audit(cpio(base + [file_member("etc/gshadow", bad)]), root)
                self.assertEqual(exc.exception.total, 2)
                self.assertNotIn("SECRET-FIXTURE", str(exc.exception) + "\n".join(exc.exception.findings))
        for source in ({}, {"etc/group": b"daemon:x:1000:\n"},
                       {"etc/group": b"daemon:x:1:root\n"}, {"etc/group": group + group}):
            with self.assertRaises(BootAuditError) as exc:
                self.audit(cpio(base + [file_member("etc/gshadow", good)]), source)
            self.assertEqual(exc.exception.total, 2)
        with self.assertRaises(BootAuditError) as exc:
            self.audit(cpio(base + [link_member("etc/gshadow", b"/etc/group")]), root)
        self.assertEqual(exc.exception.total, 2)

    def test_gshadow_native_sudo_rootfs_membership_is_not_image_grant(self):
        base = [m for m in dracut_members() if m[0] != "usr/lib/dracut/modules.txt"]
        base.append(file_member("usr/lib/dracut/modules.txt", b"base\nsystemd-sysusers\n"))
        image = b"sudo:x:27:\n"
        shadow = b"sudo:!*::\n"
        root = {"etc/group": b"sudo:x:27:localuser\n",
                "etc/passwd": b"localuser:x:1000033:1000033::/home/localuser:/bin/bash\n"}
        reports = []
        with self.assertRaises(BootAuditError) as exc:
            self.audit(cpio(base + [file_member("etc/group", image), file_member("etc/gshadow", shadow)]),
                       root, lambda rule, detail: reports.append(rule))
        self.assertEqual(exc.exception.total, 1)
        self.assertEqual(reports, ["C04.06-E09"])
        for g, sh, source in (
            (image, shadow, dict(root, **{"etc/group": b"sudo:x:27:localuser,localuser\n"})),
            (image, shadow, dict(root, **{"etc/group": b"sudo:x:28:localuser\n"})),
            (image, shadow, dict(root, **{"etc/passwd": b""})),
            (image, shadow, dict(root, **{"etc/passwd": root["etc/passwd"].replace(b"1000033:", b"0:", 1)})),
            (b"sudo:x:27:localuser\n", shadow, root),
            (image, b"sudo:!*::localuser\n", root),
            (b"sudo:x:28:\n", shadow, root),
        ):
            with self.subTest():
                with self.assertRaises(BootAuditError) as exc:
                    self.audit(cpio(base + [file_member("etc/group", g), file_member("etc/gshadow", sh)]), source)
                self.assertEqual(exc.exception.total, 2)

    def test_gshadow_native_users_rootfs_membership_is_not_image_grant(self):
        base = [m for m in dracut_members() if m[0] != "usr/lib/dracut/modules.txt"]
        base.append(file_member("usr/lib/dracut/modules.txt", b"base\nsystemd-sysusers\n"))
        image = b"users:x:100:\n"
        shadow = b"users:!*::\n"
        root = {"etc/group": b"users:x:100:localuser\n",
                "etc/passwd": b"localuser:x:1000033:1000033::/home/localuser:/bin/bash\n"}
        reports = []
        with self.assertRaises(BootAuditError) as exc:
            self.audit(cpio(base + [file_member("etc/group", image), file_member("etc/gshadow", shadow)]),
                       root, lambda rule, detail: reports.append(rule))
        self.assertEqual(exc.exception.total, 1)
        self.assertEqual(reports, ["C04.06-E09"])
        for g, sh, source in (
            (image, shadow, dict(root, **{"etc/group": b"users:x:100:localuser,localuser\n"})),
            (image, shadow, dict(root, **{"etc/group": b"users:x:101:localuser\n"})),
            (image, shadow, dict(root, **{"etc/passwd": b""})),
            (image, shadow, dict(root, **{"etc/passwd": root["etc/passwd"].replace(b"1000033:", b"0:", 1)})),
            (b"users:x:100:localuser\n", shadow, root),
            (image, b"users:!*::localuser\n", root),
            (b"users:x:101:\n", shadow, root),
        ):
            with self.subTest():
                with self.assertRaises(BootAuditError) as exc:
                    self.audit(cpio(base + [file_member("etc/group", g), file_member("etc/gshadow", sh)]), source)
                self.assertEqual(exc.exception.total, 2)

    def test_gshadow_membership_diagnostic_uses_fixed_public_classes(self):
        base = [m for m in dracut_members() if m[0] != "usr/lib/dracut/modules.txt"]
        base.append(file_member("usr/lib/dracut/modules.txt", b"base\nsystemd-sysusers\n"))
        for name, gid, label in ((b"users", b"100", "users"),
                                 (b"nogroup", b"65534", "nogroup"),
                                 (b"PRIVATE-FIXTURE", b"123", "other")):
            with self.subTest(label=label):
                group = name + b":x:" + gid + b":"
                with self.assertRaises(BootAuditError) as exc:
                    self.audit(cpio(base + [file_member("etc/group", group + b"\n"),
                                            file_member("etc/gshadow", name + b":!*::\n")]),
                               {"etc/group": (group.replace(b":100:", b":101:") if name == b"users" else group) + b"MEMBER-FIXTURE\n"})
                self.assertEqual(exc.exception.total, 2)
                findings = "\n".join(exc.exception.findings)
                self.assertIn("native group class=" + label, findings)
                self.assertNotIn("PRIVATE-FIXTURE", findings)
                self.assertNotIn("MEMBER-FIXTURE", findings)

    def test_gshadow_source_diagnostics_do_not_expose_record_fields(self):
        base = [m for m in dracut_members() if m[0] != "usr/lib/dracut/modules.txt"]
        base.append(file_member("usr/lib/dracut/modules.txt", b"base\nsystemd-sysusers\n"))
        good = b"daemon:x:1:\n"
        for side in ("image", "rootfs"):
            for bad, reason in (
                (b"daemon:SECRET-FIXTURE:1:\n", "credential field not placeholder"),
                (b"daemon:x:1:SECRET-FIXTURE\n", "nonempty membership"),
                (b"daemon:x:SECRET-FIXTURE:\n", "malformed numeric identity"),
                (b"daemon:x:1000:\n", "unreviewed group identity"),
                (b"", "missing, ambiguous or malformed record"),
            ):
                with self.subTest(side=side, reason=reason):
                    image = bad if side == "image" else good
                    root = bad if side == "rootfs" else good
                    with self.assertRaises(BootAuditError) as exc:
                        self.audit(cpio(base + [file_member("etc/group", image),
                                               file_member("etc/gshadow", b"daemon:!*::\n")]),
                                   {"etc/group": root})
                    self.assertEqual(exc.exception.total, 2)
                    findings = "\n".join(exc.exception.findings)
                    self.assertIn(side + " group source: " + reason, findings)
                    self.assertNotIn("SECRET-FIXTURE", findings)

    def test_native_account_backups_are_scoped_and_credential_free(self):
        base = [m for m in dracut_members() if m[0] != "usr/lib/dracut/modules.txt"]
        base.append(file_member("usr/lib/dracut/modules.txt", b"base\nsystemd\nsystemd-sysusers\n"))
        passwd = b"systemd-network:x:998:998:network:/run/systemd:/usr/sbin/nologin\n"
        group = b"root:x:0:\nadm:x:4:\nsystemd-network:x:998:\n"
        current = [file_member("etc/passwd", passwd), file_member("etc/group", group)]
        # Current databases intentionally remain unreviewed; only backups pass.
        members = base + current + [file_member("etc/passwd-", passwd),
                                    file_member("etc/group-", group)]
        root = {"etc/passwd": passwd, "etc/group": group}
        reports = []
        with self.assertRaises(BootAuditError) as exc:
            self.audit(cpio(members), root, lambda rule, detail: reports.append((rule, detail)))
        self.assertEqual(exc.exception.total, 2)
        self.assertEqual([r for r, _ in reports], ["C04.06-E08", "C04.06-E08"])
        for name, value in (
            ("etc/passwd-", passwd.replace(b":x:", b":!$6$SECRET-FIXTURE:")),
            ("etc/passwd-", passwd.replace(b"998:998", b"0:0")),
            ("etc/passwd-", passwd.replace(b"/usr/sbin/nologin", b"/bin/bash")),
            ("etc/passwd-", passwd.replace(b"/run/systemd", b"/home/private")),
            ("etc/passwd-", passwd.replace(b"systemd-network", b"local-user")),
            ("etc/passwd-", passwd + passwd),
            ("etc/group-", group.replace(b"adm:x:4:", b"adm:x:4:local-user")),
            ("etc/group-", group.replace(b"adm:x:4:", b"adm:x:0:")),
            ("etc/group-", group.replace(b"adm:x:4:", b"adm:SECRET-FIXTURE:4:")),
            ("etc/group-", group.replace(b"adm:x:4:", b"adm:x:1000:")),
        ):
            with self.subTest(path=name):
                variant = [m for m in members if m[0] != name] + [file_member(name, value)]
                reports.clear()
                with self.assertRaises(BootAuditError) as exc:
                    self.audit(cpio(variant), root, lambda rule, detail: reports.append((rule, detail)))
                self.assertEqual(exc.exception.total, 3)
                self.assertNotIn("SECRET-FIXTURE", str(exc.exception) + "\n".join(exc.exception.findings))
                self.assertFalse(any(name in detail for _, detail in reports))
        for altered_root in ({}, dict(root, **{"etc/passwd": passwd.replace(b"network:", b"other:")}),
                             dict(root, **{"etc/group": group + group})):
            with self.assertRaises(BootAuditError) as exc:
                self.audit(cpio(members), altered_root)
            self.assertGreater(exc.exception.total, 2)
        for bad in (link_member("etc/passwd-", b"/etc/passwd"), file_member("etc/passwd-", passwd, links=2)):
            with self.assertRaises(BootAuditError) as exc:
                self.audit(cpio([m for m in members if m[0] != bad[0]] + [bad]), root)
            self.assertEqual(exc.exception.total, 3)
        with self.assertRaises(BootAuditError) as exc:
            self.audit(cpio(dracut_members() + current + [file_member("etc/passwd-", passwd)]), root)
        self.assertIn("account backup native module missing", "\n".join(exc.exception.findings))

    def test_boot_reader_does_not_modify_image(self):
        raw = gzip.compress(cpio(dracut_members()))
        self.path.write_bytes(raw)
        before = self.path.stat()
        self.assertGreater(audit_image(self.path, {}.get, b"canonical hosts\n"), 0)
        after = self.path.stat()
        self.assertEqual(self.path.read_bytes(), raw)
        self.assertEqual((before.st_mode, before.st_size, before.st_mtime_ns),
                         (after.st_mode, after.st_size, after.st_mtime_ns))


@unittest.skipUnless(os.geteuid() == 0, "requires root for ownership checks")
class CleanupTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base / "rootfs"
        self.lease = self.base / "lease"
        self.lease.write_bytes(os.fsencode(self.root))
        self.lease.chmod(0o600)
        for name in ("etc", "usr", "var", "root", "home", "run", "tmp", "var/tmp"):
            (self.root / name).mkdir(parents=True, exist_ok=True)
        self.put("etc/passwd", "root:x:0:0:root:/root:/bin/sh\n")
        self.put("etc/shadow", "root:!:0:0:99999:7:::\n")
        self.put("var/lib/dpkg/status", "Package: dpkg\nStatus: install ok installed\nVersion: 1\n\n")
        self.put("etc/hostname", "builder\n")
        self.put("etc/resolv.conf", "nameserver 10.0.0.2\n")
        self.put("etc/subuid", "# keep\nroot:100000:65536\nuser:200000:65536\n")
        self.put("var/log/test.log", "temporary\n")
        self.put("tmp/.hidden", "temporary\n")
        self.put("usr/sbin/policy-rc.d", "#!/bin/sh\nexit 101\n")

    def put(self, name, content):
        p = self.root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
        return p

    def execute(self, stage, expect=0, **options):
        env = dict(os.environ)
        for key in ("ROOTFS_BUILD_DPKG_OPTIONS", "ROOTFS_REQUIRED_PACKAGES",
                    "ROOTFS_BUILD_APT_CONFIG"):
            env.pop(key, None)
        env["ROOTFS_CLEANUP_LEASE"] = str(self.lease)
        env.update(options)
        result = subprocess.run([sys.executable, str(SCRIPT), stage, str(self.root)],
                                env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, expect, result.stdout + result.stderr)
        return result

    def test_two_passes(self):
        self.execute("t1")
        self.assertTrue((self.root / "usr/sbin/policy-rc.d").exists())
        self.put("etc/hostname", "restored\n")
        self.execute("t2")
        self.execute("t2")
        self.execute("verify")
        self.assertEqual((self.root / "etc/hostname").read_bytes(), b"")
        self.assertEqual((self.root / "etc/subuid").read_text(), "# keep\nuser:200000:65536\n")
        self.assertFalse((self.root / "usr/sbin/policy-rc.d").exists())
        self.assertFalse((self.root / "tmp/.hidden").exists())
        self.assertFalse((self.root / "var/lib/incus").exists())

    def test_split_t1_preserves_build_state_then_converges(self):
        fragment = self.put("etc/dpkg/dpkg.cfg.d/99mmdebstrap", "path-exclude=/usr/share/man/*\n")
        policy = self.root / "usr/sbin/policy-rc.d"
        runtime = self.put("run/lvm/build-state", "in use\n")
        journal = self.put("var/log/journal/build.journal", "temporary\n")
        history = self.put("root/.bash_history", "temporary\n")
        ssh_key = self.put("etc/ssh/ssh_host_fixture", "temporary\n")
        self.put("etc/hosts", "192.0.2.1 builder\n")
        options = {"ROOTFS_BUILD_DPKG_OPTIONS": "path-exclude=/usr/share/man/*"}
        result = self.execute("t1-pre-boot", **options)
        self.assertIn("final inspection pending", result.stdout)
        self.assertNotIn("C01-C09 finished", result.stdout)
        for name in ("etc/hostname", "etc/machine-id", "etc/resolv.conf"):
            self.assertEqual((self.root / name).read_bytes(), b"")
        self.assertNotIn("builder", (self.root / "etc/hosts").read_text())
        self.assertEqual((self.root / "etc/subuid").read_text(), "# keep\nuser:200000:65536\n")
        self.assertFalse(ssh_key.exists())
        for path in (fragment, policy, runtime, journal, history, self.root / "tmp/.hidden"):
            self.assertTrue(path.exists(), str(path))
        self.assertEqual((self.root / "var/log/test.log").read_text(), "temporary\n")

        # Model files regenerated by the intervening startup-image builder.
        self.put("etc/hostname", "regenerated\n")
        self.put("var/log/test.log", "image build log\n")
        self.put("tmp/image-builder", "temporary\n")
        self.execute("t1-post-boot", **options)
        self.assertEqual((self.root / "etc/hostname").read_bytes(), b"")
        self.assertEqual((self.root / "var/log/test.log").read_bytes(), b"")
        for path in (fragment, journal, history, self.root / "tmp/.hidden", self.root / "tmp/image-builder"):
            self.assertFalse(path.exists(), str(path))
        self.assertTrue(policy.exists())
        self.assertTrue(runtime.exists())
        self.execute("t2", **options)
        self.assertFalse(policy.exists())
        self.assertFalse(runtime.exists())
        self.execute("verify", **options)

    def test_split_t1_requires_build_authorization_and_package_state(self):
        for stage in ("t1-pre-boot", "t1-post-boot"):
            with self.subTest(stage=stage):
                self.execute(stage, 95, ROOTFS_CLEANUP_LEASE="")
                self.execute(stage, 95, ROOTFS_REQUIRED_PACKAGES="missing-package")
                self.assertEqual((self.root / "etc/hostname").read_text(), "builder\n")

    def test_pre_boot_defers_but_does_not_approve_existing_images(self):
        image = self.put("boot/initrd.img-test", "intermediate image\n")
        (self.root / "usr/lib/modules/test").mkdir(parents=True)
        self.put("boot/vmlinuz-test", "kernel")
        for stage in ("t1-pre-boot", "t1-pre-boot"):
            result = self.execute(stage)
            self.assertIn("[DEFER]", result.stdout)
            self.assertEqual(image.read_text(), "intermediate image\n")
        # An unrecognized image is never approved by a final stage.
        for stage in ("t1", "t1-post-boot", "t2", "verify"):
            with self.subTest(stage=stage):
                result = self.execute(stage, 95)
                self.assertIn("unsupported initramfs compression", result.stderr)
                self.assertEqual(image.read_text(), "intermediate image\n")

    def test_missing_or_mismatched_authorization(self):
        self.execute("t2", 95, ROOTFS_CLEANUP_LEASE="")
        self.lease.write_text("/not-this-build")
        self.execute("t2", 95)
        self.assertEqual((self.root / "etc/hostname").read_text(), "builder\n")

    def test_verify_read_only(self):
        self.execute("t2")
        p = self.put("etc/hostname", "bad\n")
        self.execute("verify", 95)
        self.assertEqual(p.read_text(), "bad\n")

    def test_links(self):
        p = self.root / "etc/hostname"
        outside = self.base / "outside"
        outside.write_text("untouched")
        p.unlink()
        p.symlink_to(outside)
        self.execute("t2", 95)
        p.unlink()
        os.link(outside, p)
        self.execute("t2", 95)
        self.assertEqual(outside.read_text(), "untouched")
        p.unlink()
        p.write_text("builder")
        outside_dir = self.base / "outside-dir"
        outside_dir.mkdir()
        (self.root / "var/lib/iscsi").symlink_to(outside_dir)
        self.execute("t2", 95)
        self.assertEqual(list(outside_dir.iterdir()), [])

    def test_iscsi_native_identity_preserved_across_versions(self):
        p = self.root / "var/lib/dpkg/status"
        original = p.read_text()
        q = self.put("etc/iscsi/initiatorname.iscsi",
                     "# package-generated identity\nInitiatorName=iqn.example:old\n")
        q.chmod(0o600)
        expected = q.read_bytes()
        metadata = (q.stat().st_uid, q.stat().st_gid, q.stat().st_mode, q.stat().st_mtime_ns)
        for version in ("2.1.11-1+deb13u2", "2.1.13-1", "99.0-1"):
            with self.subTest(version=version):
                p.write_text(original + "Package: open-iscsi\nStatus: install ok installed\nVersion: " + version + "\n\n")
                self.execute("t1")
                self.execute("t2")
                self.execute("verify")
                self.assertEqual(q.read_bytes(), expected)
                self.assertEqual((q.stat().st_uid, q.stat().st_gid, q.stat().st_mode, q.stat().st_mtime_ns), metadata)

    def test_iscsi_missing_identity_not_created(self):
        p = self.root / "var/lib/dpkg/status"
        p.write_text(p.read_text() + "Package: open-iscsi\nStatus: install ok installed\nVersion: 99.0-1\n\n")
        for stage in ("t1", "t2", "verify"):
            self.execute(stage)
            self.assertFalse((self.root / "etc/iscsi/initiatorname.iscsi").exists())

    def test_systemd_log_readme_link_preserved(self):
        target = self.put("usr/share/doc/systemd/README.logs", "Package documentation\n")
        readme = self.root / "var/log/README"
        destination = "../../usr/share/doc/systemd/README.logs"
        readme.symlink_to(destination)
        for stage in ("t1", "t2", "verify"):
            self.execute(stage)
            self.assertTrue(readme.is_symlink())
            self.assertEqual(os.readlink(readme), destination)
            self.assertEqual(target.read_text(), "Package documentation\n")
        self.assertEqual((self.root / "var/log/test.log").read_bytes(), b"")

    def test_systemd_log_readme_filtered_doc_preserved(self):
        readme = self.root / "var/log/README"
        destination = "../../usr/share/doc/systemd/README.logs"
        readme.symlink_to(destination)
        for stage in ("t1", "t2", "verify"):
            self.execute(stage)
            self.assertTrue(readme.is_symlink())
            self.assertFalse(readme.exists())
            self.assertEqual(os.readlink(readme), destination)

    def test_log_readme_unrecognized_link_rejected(self):
        outside = self.base / "outside-doc"
        outside.write_text("untouched")
        readme = self.root / "var/log/README"
        readme.symlink_to(outside)
        for stage in ("t1", "t2", "verify"):
            # Normalize other fixture state before testing read-only mode.
            if stage == "verify":
                readme.unlink()
                self.execute("t2")
                readme.symlink_to(outside)
            result = self.execute(stage, 95)
            self.assertIn("C09.03 unreviewed log README link", result.stderr)
            self.assertEqual(os.readlink(readme), str(outside))
            self.assertEqual(outside.read_text(), "untouched")

    def test_other_log_link_still_rejected(self):
        outside = self.base / "outside-log"
        outside.write_text("untouched")
        log = self.root / "var/log/test.log"
        log.unlink()
        log.symlink_to(outside)
        result = self.execute("t2", 95)
        self.assertIn("expected regular file: var/log/test.log", result.stderr)
        self.assertEqual(outside.read_text(), "untouched")

    def test_unknown_state_and_policy(self):
        p = self.put("etc/hostid", "unreviewed")
        self.execute("t2", 95)
        self.assertEqual(p.read_text(), "unreviewed")
        p.unlink()
        p = self.put("usr/sbin/policy-rc.d", "foreign")
        self.execute("t2", 95)
        self.assertEqual(p.read_text(), "foreign")

    def test_fragment_ownership(self):
        p = self.put("etc/dpkg/dpkg.cfg.d/99mmdebstrap", "path-exclude=/usr/share/man/*\n")
        self.execute("t1", 95)
        self.assertTrue(p.exists())
        self.execute("t1", ROOTFS_BUILD_DPKG_OPTIONS="path-exclude=/usr/share/man/*")
        self.assertFalse(p.exists())

    def test_independent_build_fragment_declarations(self):
        apt_name = "etc/apt/apt.conf.d/90-rootfs-build"
        dpkg_name = "etc/dpkg/dpkg.cfg.d/99mmdebstrap"
        persistent = self.put("etc/apt/apt.conf.d/99mmdebstrap", 'Acquire::Languages "none";\n')
        other = self.put("etc/apt/apt.conf.d/91-product-policy", 'APT::Install-Suggests "1";\n')
        preserved = [(p, p.read_bytes(), p.stat().st_mode, p.stat().st_mtime_ns)
                     for p in (persistent, other)]
        for apt, dpkg in (
            ('Acquire::Languages "none";\nAPT::Install-Recommends "0";',
             "path-exclude=/usr/share/doc/*\npath-include=/usr/share/doc/*/copyright"),
            ('APT::Install-Suggests "0";',
             "path-exclude=/usr/share/man/*"),
        ):
            with self.subTest(apt=apt, dpkg=dpkg):
                a = self.put(apt_name, apt + "\n")
                b = self.put(dpkg_name, dpkg + "\n")
                env = {"ROOTFS_BUILD_APT_CONFIG": apt,
                       "ROOTFS_BUILD_DPKG_OPTIONS": dpkg}
                self.execute("t1-pre-boot", **env)
                self.assertTrue(a.exists())
                self.assertTrue(b.exists())
                self.execute("t1-post-boot", **env)
                self.assertFalse(a.exists())
                self.assertFalse(b.exists())
                # Simulate tool restoration between T1 and T2.
                self.put(apt_name, apt + "\n")
                self.execute("t2", **env)
                self.execute("t2", **env)
                self.execute("verify")
                self.assertFalse(a.exists())
                for path, data, mode, mtime in preserved:
                    self.assertEqual(path.read_bytes(), data)
                    self.assertEqual(path.stat().st_mode, mode)
                    self.assertEqual(path.stat().st_mtime_ns, mtime)

    def test_build_fragments_reject_byte_differences(self):
        for name, key, value in (
            ("etc/apt/apt.conf.d/90-rootfs-build", "ROOTFS_BUILD_APT_CONFIG",
             'APT::Install-Recommends "0";'),
            ("etc/dpkg/dpkg.cfg.d/99mmdebstrap", "ROOTFS_BUILD_DPKG_OPTIONS",
             "path-exclude=/usr/share/doc/*\npath-exclude=/usr/share/man/*"),
        ):
            p = self.root / name
            p.parent.mkdir(parents=True, exist_ok=True)
            for actual in (value, value + "\n\n", "# extra comment\n" + value + "\n",
                           " " + value + "\n", value.replace("\n", "\r\n") + "\r\n"):
                with self.subTest(name=name, actual=actual):
                    p.write_bytes(actual.encode())
                    result = self.execute("t1", 95, **{key: value})
                    self.assertIn("C08.07 foreign build fragment", result.stderr)
                    self.assertEqual(p.read_bytes(), actual.encode())
            p.write_bytes((value + "\n").encode())
            self.execute("t1", **{key: value + "\n"})
            self.assertFalse(p.exists())

    def test_build_fragments_reject_missing_declaration_and_partial_retirement(self):
        dpkg = self.put("etc/dpkg/dpkg.cfg.d/99mmdebstrap", "path-exclude=/usr/share/man/*\n")
        apt = self.put("etc/apt/apt.conf.d/90-rootfs-build", 'APT::Install-Suggests "0";\n')
        env = {"ROOTFS_BUILD_DPKG_OPTIONS": "path-exclude=/usr/share/man/*"}
        result = self.execute("t1", 95, **env)
        self.assertIn("undeclared build fragment", result.stderr)
        self.assertTrue(dpkg.exists())
        self.assertTrue(apt.exists())
        result = self.execute("t1", 95, **env, ROOTFS_BUILD_APT_CONFIG='APT::Install-Suggests "1";')
        self.assertIn("foreign build fragment", result.stderr)
        self.assertTrue(dpkg.exists())
        self.assertTrue(apt.exists())
        self.execute("t1", **env, ROOTFS_BUILD_APT_CONFIG='APT::Install-Suggests "0";')
        self.assertFalse(dpkg.exists())
        self.assertFalse(apt.exists())

    def test_build_fragments_reject_unsafe_file_types_and_metadata(self):
        name = "etc/apt/apt.conf.d/90-rootfs-build"
        value = 'APT::Install-Suggests "0";'
        env = {"ROOTFS_BUILD_APT_CONFIG": value}
        p = self.root / name
        p.parent.mkdir(parents=True)
        outside = self.base / "outside"
        outside.write_text(value + "\n")
        for kind in ("symlink", "hardlink", "directory", "writable", "foreign-owner"):
            with self.subTest(kind=kind):
                if kind == "symlink":
                    p.symlink_to(outside)
                elif kind == "hardlink":
                    os.link(outside, p)
                elif kind == "directory":
                    p.mkdir()
                else:
                    p.write_text(value + "\n")
                    if kind == "writable":
                        p.chmod(0o666)
                    else:
                        os.chown(p, 65534, 65534)
                self.execute("t1", 95, **env)
                self.assertTrue(os.path.lexists(p))
                self.assertEqual(outside.read_text(), value + "\n")
                if kind == "directory":
                    p.rmdir()
                else:
                    p.unlink()

    def test_final_verify_rejects_residual_build_fragments(self):
        self.execute("t1")
        self.execute("t2")
        for name, key, value in (
            ("etc/apt/apt.conf.d/90-rootfs-build", "ROOTFS_BUILD_APT_CONFIG",
             'APT::Install-Suggests "0";'),
            ("etc/dpkg/dpkg.cfg.d/99mmdebstrap", "ROOTFS_BUILD_DPKG_OPTIONS",
             "path-exclude=/usr/share/man/*"),
        ):
            p = self.put(name, value + "\n")
            for env in ({}, {key: value}):
                result = self.execute("verify", 95, **env)
                self.assertIn("residual build fragment", result.stderr)
                self.assertEqual(p.read_text(), value + "\n")
            p.unlink()
        self.execute("verify")

    def test_legacy_build_apt_fragment_not_silently_removed(self):
        value = 'APT::Install-Suggests "0";'
        p = self.put("etc/apt/apt.conf.d/90-vm-sandbox-build", value + "\n")
        for stage in ("t1", "t1-post-boot", "t2"):
            result = self.execute(stage, 95, ROOTFS_BUILD_APT_CONFIG=value)
            self.assertIn("90-vm-sandbox-build", result.stderr)
            self.assertEqual(p.read_text(), value + "\n")
        p.unlink()
        self.execute("t2")
        self.execute("verify")

    def test_mount_guard_includes_same_device_bind_mounts(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("rootfs_cleanup", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        from unittest.mock import patch
        with patch.dict(os.environ, {"ROOTFS_CLEANUP_LEASE": str(self.lease)}):
            cleaner = module.Cleanup(str(self.root), "t1")
        nested = self.root / "tmp/nested"
        cleaner.mounts.append(nested)
        with self.assertRaises(module.Invalid):
            cleaner.empty_dir("test", "tmp")
        self.assertTrue((self.root / "tmp/.hidden").exists())

    def test_stage_mount_boundaries(self):
        import importlib.util
        from unittest.mock import patch
        spec = importlib.util.spec_from_file_location("rootfs_cleanup", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with patch.dict(os.environ, {"ROOTFS_CLEANUP_LEASE": str(self.lease)}):
            # A normal mmdebstrap mount outside the cleanup paths is allowed
            # during every T1 entry point, but never during T2 or verify.
            with patch.object(module, "mountpoints", return_value=[self.root / "proc"]):
                for stage in ("t1", "t1-pre-boot", "t1-post-boot"):
                    with self.subTest(stage=stage):
                        cleaner = module.Cleanup(str(self.root), stage)
                        self.assertTrue(cleaner.inside_mmdebstrap)
                        self.assertFalse(cleaner.offline_stage)
                        cleaner.run()
                for stage in ("t2", "verify"):
                    with self.subTest(stage=stage), self.assertRaisesRegex(module.Invalid, "nested mount"):
                        module.Cleanup(str(self.root), stage)
            # T1's exception for unrelated mounts never permits mutation of
            # a mounted cleanup object.
            for stage in ("t1", "t1-pre-boot", "t1-post-boot"):
                with self.subTest(stage=stage), patch.object(module, "mountpoints",
                                                             return_value=[self.root / "etc/hostname"]):
                    cleaner = module.Cleanup(str(self.root), stage)
                    with self.assertRaisesRegex(module.Invalid, "mounted cleanup path"):
                        cleaner.run()

    def put_boot_image(self, version, image=None):
        (self.root / "usr/lib/modules" / version).mkdir(parents=True)
        self.put("boot/vmlinuz-" + version, "kernel")
        path = self.put("boot/initrd.img-" + version, "")
        path.write_bytes(image if image is not None else cpio(dracut_members()))
        return path

    def test_all_kernel_images_checked_and_read_only(self):
        (self.root / "lib").symlink_to("usr/lib")
        a = self.put_boot_image("6.12-a")
        b = self.put_boot_image("6.12-b", gzip.compress(cpio(dracut_members())))
        originals = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in (a, b)}
        self.execute("t1-pre-boot")
        result = self.execute("t1-post-boot")
        for p in (a, b):
            self.assertIn(p.name + " (dracut,", result.stdout)
        self.execute("t2")
        self.execute("verify")
        for p, original in originals.items():
            self.assertEqual((p.read_bytes(), p.stat().st_mtime_ns), original)
        b.write_bytes(cpio(dracut_members() + [file_member("etc/hostname", b"builder\n")]))
        result = self.execute("verify", 95)
        self.assertIn("initrd.img-6.12-b", result.stderr)
        self.assertIn("nonempty startup identity", result.stderr)

    def test_batch_rejections_across_kernel_images(self):
        a = self.put_boot_image("6.12-a", cpio(dracut_members() + [
            file_member("etc/hostname", b"builder\n"), file_member("etc/unknown-a", b"x")]))
        b = self.put_boot_image("6.12-b", cpio(dracut_members() + [
            file_member("etc/unknown-b", b"x")]))
        c = self.put_boot_image("6.12-c")
        before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in (a, b, c)}
        for stage in ("t1-post-boot", "t2", "verify"):
            result = self.execute(stage, 95)
            self.assertIn("rejected 2 image(s)", result.stderr)
            self.assertIn(a.name + ": REJECT path=etc/hostname", result.stdout)
            self.assertIn(a.name + ": UNKNOWN path=etc/unknown-a", result.stdout)
            self.assertIn(b.name + ": UNKNOWN path=etc/unknown-b", result.stdout)
            self.assertIn(c.name + " (dracut,", result.stdout)
            self.assertNotIn("C01-C09 finished", result.stdout)
        for p, original in before.items():
            self.assertEqual((p.read_bytes(), p.stat().st_mtime_ns), original)

    def test_boot_version_coverage_and_unsupported_artifacts(self):
        self.put_boot_image("6.12-a")
        (self.root / "usr/lib/modules/6.12-b").mkdir()
        self.assertIn("version set mismatch", self.execute("t2", 95).stderr)
        (self.root / "usr/lib/modules/6.12-b").rmdir()
        self.put("boot/vmlinuz-stale", "stale kernel")
        self.assertIn("version set mismatch", self.execute("t2", 95).stderr)
        (self.root / "boot/vmlinuz-stale").unlink()
        firmware = self.root / "boot/firmware"
        firmware.mkdir()
        self.assertIn("image-specific inspection", self.execute("t2", 95).stderr)
        firmware.rmdir()
        self.execute("t2")
        self.execute("verify")

    def test_boot_artifact_rejected(self):
        self.put("boot/initrd.img-test", "old IQN")
        self.execute("t2", 95)


if __name__ == "__main__":
    unittest.main()

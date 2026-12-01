#!/usr/bin/env python3
"""Common Trixie rootfs cleanup, builder-side only (C01-C09).

The caller owns an exclusive build directory. T1 follows package operations;
T1 may be split around the recipe's final startup image generation. T2 follows
mmdebstrap unmount/reaping. Verify is read-only. Only the approved cleanup targets are touched.
No target code is executed; product inspection belongs outside this cleaner.
"""
import argparse
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile

HOSTS = b"127.0.0.1       localhost\n::1             localhost ip6-localhost ip6-loopback\nff02::1         ip6-allnodes\nff02::2         ip6-allrouters\n"
POLICY = b"#!/bin/sh\nexit 101\n"
FRAGMENT = "etc/dpkg/dpkg.cfg.d/99mmdebstrap"
APT_FRAGMENT = "etc/apt/apt.conf.d/90-rootfs-build"
T1_STAGES = ("t1", "t1-pre-boot", "t1-post-boot")
OFFLINE_STAGES = ("t2", "verify")
STAGES = T1_STAGES + OFFLINE_STAGES
HISTORY = (".bash_history", ".sh_history", ".python_history", ".lesshst", ".viminfo")
LOGS = {"var/log": ("dpkg.log", "alternatives.log", "wtmp", "btmp", "lastlog", "faillog"),
        "var/log/apt": ("history.log", "term.log")}


class Invalid(Exception):
    pass


def require(condition, message):
    if not condition:
        raise Invalid(message)


def mountpoints():
    def decode(value):
        return re.sub(r"\\(040|011|012|134)", lambda m: chr(int(m[1], 8)), value)
    points = []
    for line in Path("/proc/self/mountinfo").read_text().splitlines():
        fields = line.split()
        require(len(fields) >= 10 and "-" in fields, "invalid mountinfo")
        points.append(Path(decode(fields[4])))
    require(points, "empty mountinfo")
    return points


class Cleanup:
    def __init__(self, root, stage, options="", apt_config=""):
        supplied = Path(root)
        require(supplied.is_absolute() and ".." not in supplied.parts, "absolute root required")
        self.root = supplied.resolve(strict=True)
        require(self.root == supplied and self.root != Path("/") and self.root.is_dir(),
                "root must be a real canonical directory other than /")
        require(os.geteuid() == 0, "root privileges required")
        require(stage in STAGES, "unknown cleanup stage")
        self.stage = stage
        self.inside_mmdebstrap = stage in T1_STAGES
        self.offline_stage = stage in OFFLINE_STAGES
        self.check = stage == "verify"
        if not self.check:
            # The recipe issues this record only after checking its empty
            # build directory. It must live outside the tree being cleaned.
            lease_name = os.environ.get("ROOTFS_CLEANUP_LEASE", "")
            require(bool(lease_name), "missing exclusive build authorization")
            lease = Path(lease_name)
            require(lease.is_absolute() and lease.resolve(strict=True) == lease
                    and self.root != lease and self.root not in lease.parents,
                    "invalid build authorization path")
            st = lease.lstat()
            require(stat.S_ISREG(st.st_mode) and st.st_uid == 0 and st.st_nlink == 1
                    and stat.S_IMODE(st.st_mode) == 0o600,
                    "invalid build authorization metadata")
            require(lease.read_bytes() == os.fsencode(self.root), "build authorization root mismatch")
        # Recipe-owned literal text, never paths or shell expressions. Empty
        # declarations mean the corresponding temporary policy is not used.
        self.options = options
        self.apt_config = apt_config
        self.mounts = mountpoints()
        self.guard(self.root, self.offline_stage)
        for name in ("etc", "usr", "var"):
            require(self.kind(self.path(name)) == "dir", "missing rootfs directory: " + name)

    def log(self, rule, name, status):
        print("[CLEAN][%s][%s][%s] %s" % (self.stage.upper(), rule, status, name), flush=True)

    def guard(self, path, recursive=False):
        for m in self.mounts:
            if m == self.root or m == path or (m in path.parents and self.root in m.parents):
                raise Invalid("mounted cleanup path: " + str(path.relative_to(self.root)))
            if recursive and path in m.parents:
                raise Invalid("nested mount: " + str(path.relative_to(self.root)))

    @staticmethod
    def kind(path):
        try:
            mode = path.lstat().st_mode
        except FileNotFoundError:
            return None
        if stat.S_ISLNK(mode):
            return "link"
        if stat.S_ISDIR(mode):
            return "dir"
        if stat.S_ISREG(mode):
            return "file"
        return "special"

    def path(self, name):
        rel = Path(name)
        require(not rel.is_absolute() and ".." not in rel.parts and rel.parts, "unsafe relative path")
        here = self.root
        for part in rel.parts[:-1]:
            here /= part
            require(self.kind(here) in (None, "dir"), "unsafe ancestor: " + str(here.relative_to(self.root)))
        p = self.root / rel
        self.guard(p)
        return p

    def regular(self, p):
        require(self.kind(p) == "file", "expected regular file: " + str(p.relative_to(self.root)))
        st = p.stat()
        require(st.st_nlink == 1, "hard-linked file: " + str(p.relative_to(self.root)))
        return st

    def data(self, p):
        self.regular(p)
        return p.read_bytes()

    def text(self, p):
        return self.data(p).decode("utf-8")

    def entries(self, p):
        require(self.kind(p) == "dir", "expected real directory: " + str(p.relative_to(self.root)))
        self.guard(p, True)
        return sorted(p.iterdir())

    def remove(self, rule, name, directory=False):
        p = self.path(name)
        k = self.kind(p)
        if k is None:
            self.log(rule, name, "SKIP")
            return
        require(not self.check, rule + " residual object: " + name)
        require(k in ("file", "link") or (directory and k == "dir"), "unexpected type: " + name)
        self.guard(p, True)
        self.log(rule, name, "ACT")
        if k == "dir":
            shutil.rmtree(p)
        else:
            p.unlink()
        require(self.kind(p) is None, "remove failed: " + name)
        self.log(rule, name, "OK")

    def empty_dir(self, rule, name):
        p = self.path(name)
        if self.kind(p) is None:
            self.log(rule, name, "SKIP")
            return
        items = self.entries(p)
        require(not self.check or not items, rule + " nonempty directory: " + name)
        for item in items:
            self.remove(rule, str(item.relative_to(self.root)), True)
        require(not self.entries(p), "directory remains nonempty: " + name)
        self.log(rule, name, "OK")

    def reset(self, rule, name, content=b"", mode=None, required=False):
        p = self.path(name)
        k = self.kind(p)
        if k is None and not required:
            self.log(rule, name, "SKIP")
            return
        require(k in (None, "file"), "unexpected file type: " + name)
        old = self.regular(p) if k else None
        if mode is None:
            require(old is not None, "missing metadata: " + name)
            owner, group, perm = old.st_uid, old.st_gid, stat.S_IMODE(old.st_mode)
        else:
            owner, group, perm = 0, 0, mode
        same = old is not None and self.data(p) == content and (
            old.st_uid, old.st_gid, stat.S_IMODE(old.st_mode)) == (owner, group, perm)
        require(not self.check or same, rule + " unexpected final state: " + name)
        if not same:
            self.log(rule, name, "ACT")
            if mode is None:
                # Existing single-link file: retain metadata including xattrs.
                with p.open("wb") as out:
                    out.write(content)
            else:
                fd, tmp = tempfile.mkstemp(prefix=".rootfs-clean-", dir=p.parent)
                try:
                    with os.fdopen(fd, "wb") as out:
                        out.write(content)
                        os.fchown(out.fileno(), owner, group)
                        os.fchmod(out.fileno(), perm)
                    os.replace(tmp, p)
                finally:
                    if os.path.lexists(tmp):
                        os.unlink(tmp)
        result = self.regular(p)
        require(self.data(p) == content and (
            result.st_uid, result.st_gid, stat.S_IMODE(result.st_mode)) == (owner, group, perm),
            "final state mismatch: " + name)
        self.log(rule, name, "OK")

    def homes(self):
        # Only root and existing, direct real home directories are in scope.
        # Do not inspect the account database or follow home links.
        homes = ["root"]
        p = self.path("home")
        if self.kind(p) == "dir":
            homes.extend(str(item.relative_to(self.root)) for item in self.entries(p)
                         if self.kind(item) == "dir")
        return homes

    def logs(self):
        # A filename is eligible only by this finite list or its known rotation
        # suffix. Unknown text/binary files, directories and links are untouched.
        for parent, names in LOGS.items():
            p = self.path(parent)
            if self.kind(p) != "dir":
                continue
            for item in sorted(p.iterdir()):
                if self.kind(item) != "file":
                    continue
                rel = str(item.relative_to(self.root))
                if item.name in names:
                    self.reset("C09.03", rel)
                elif rel == "var/log/apt/eipp.log.xz" or any(
                        re.fullmatch(re.escape(name) + r"(?:\.[0-9]+|-[0-9]{8})(?:\.(?:gz|xz|zst|bz2))?",
                                     item.name) for name in names):
                    self.remove("C09.03", rel)

    def reset_or_keep_link(self, rule, name, content=b"", mode=0o644):
        # A link is not an independent copy of the data. Never follow it or
        # evaluate its target here; resolver/link validity is not cleanup.
        if self.kind(self.path(name)) == "link":
            self.log(rule, name, "KEEP")
        else:
            self.reset(rule, name, content, mode, required=True)

    def identity_and_storage(self):
        self.reset("C01.01", "etc/hostname", mode=0o644, required=True)
        self.reset("C01.02", "etc/hosts", HOSTS, 0o644, True)
        self.reset("C01.03", "etc/machine-id", mode=0o644, required=True)
        name = "var/lib/dbus/machine-id"
        if self.kind(self.path(name)) == "file":
            self.remove("C01.04", name)
        else:
            self.log("C01.04", name, "KEEP/SKIP")
        self.remove("C01.05", "var/lib/systemd/random-seed")
        self.remove("C01.06", "etc/machine-info")
        for name in ("etc/hostname-", "etc/hosts-", "etc/machine-id-", "etc/machine-info-"):
            self.remove("C01.07", name)

        # All build networking is complete before this stage.
        self.reset_or_keep_link("C02.01", "etc/resolv.conf")
        for name in ("var/lib/dhcp", "var/lib/dhcpcd"):
            self.empty_dir("C02.02", name)
        self.empty_dir("C02.03", "var/lib/systemd/rfkill")

        ssh = self.path("etc/ssh")
        if self.kind(ssh) is not None:
            for item in self.entries(ssh):
                if item.name.startswith("ssh_host_"):
                    self.remove("C03.01", str(item.relative_to(self.root)))
        homes = self.homes()
        for home in homes:
            for name in ("known_hosts", "known_hosts.old"):
                self.remove("C03.03", home + "/.ssh/" + name)

        # Native IQN and all other iSCSI configuration are out of scope.
        for parent in ("var/lib/iscsi", "etc/iscsi"):
            self.empty_dir("C04.03", parent + "/nodes")
            for child in ("send_targets", "static", "isns", "slp"):
                self.empty_dir("C04.04", parent + "/" + child)
        for name in ("etc/lvm/backup", "etc/lvm/archive"):
            self.empty_dir("C05.03", name)
        if self.offline_stage:
            self.empty_dir("C05.04", "run/lvm")
        return homes

    def service_state(self):
        self.remove("C06.01", "var/lib/incus", True)
        for name in ("var/lib/nfs/sm", "var/lib/nfs/sm.bak"):
            self.empty_dir("C06.03", name)
        self.remove("C06.07", "var/log/journal", True)

    def subordinate_ids(self):
        # C07
        for name in ("etc/subuid", "etc/subgid", "etc/subuid-", "etc/subgid-"):
            p = self.path(name)
            if self.kind(p) is None:
                self.log("C07.01", name, "SKIP")
                continue
            content = self.data(p)
            filtered = b"".join(line for line in content.splitlines(keepends=True)
                                if line.split(b":", 1)[0] != b"root")
            self.reset("C07.01", name, filtered)

    def build_fragment_present(self, name, declared):
        """Validate an explicitly registered temporary policy before removal."""
        p = self.path(name)
        if self.kind(p) is None:
            self.log("C08.07", name, "SKIP")
            return False
        # Only a recipe-declared temporary fragment is in cleanup scope.
        # The outer recipe verifier may not have the recipe's environment.
        if not declared:
            self.log("C08.07", name, "KEEP")
            return False
        require(not self.check, "C08.07 residual build fragment: " + name)
        metadata = self.regular(p)
        require(metadata.st_uid == 0 and metadata.st_gid == 0
                and not (stat.S_IMODE(metadata.st_mode) & 0o022),
                "C08.07 unsafe build fragment ownership or mode: " + name)
        expected = declared.encode("utf-8")
        if not expected.endswith(b"\n"):
            expected += b"\n"
        require(self.data(p) == expected, "C08.07 foreign build fragment: " + name)
        return True

    def retire_build_fragments(self):
        # Only the two declared build paths are eligible.
        fragments = ((FRAGMENT, self.options), (APT_FRAGMENT, self.apt_config))
        # Validate both before deleting either, retaining the offending
        # configuration for diagnosis without logging its contents.
        present = [name for name, declared in fragments
                   if self.build_fragment_present(name, declared)]
        for name in present:
            self.remove("C08.07", name)

    def package_cleanup(self):
        # Native package operations (C03.02, C08.02-04) belong to the recipe.
        self.empty_dir("C08.04", "var/cache/apt/archives/partial")
        self.empty_dir("C08.06", "var/lib/apt/lists")
        self.retire_build_fragments()
        self.remove("C08.08", "etc/build-meta")
        if self.offline_stage:
            name = "usr/sbin/policy-rc.d"
            p = self.path(name)
            if self.kind(p) == "file" and self.data(p) == POLICY:
                self.remove("C08.09", name)
            else:
                self.log("C08.09", name, "KEEP/SKIP")

    def runtime_cleanup(self, homes):
        # mmdebstrap can still need its own temporary files after T1.
        # Clear tmp/var/tmp only after the tool exits, not in its hook.
        if self.offline_stage:
            for name in ("tmp", "var/tmp"):
                self.empty_dir("C09.01", name)
        self.empty_dir("C09.06", "var/crash")
        self.logs()
        for home in homes:
            for name in HISTORY:
                self.remove("C09.04", home + "/" + name)
        self.remove("C09.05", "var/cache/ldconfig/aux-cache")

    def run(self):
        homes = self.identity_and_storage()
        if self.stage == "t1-pre-boot":
            self.subordinate_ids()
            return

        # Re-run pre-boot rules to clear regenerated identity files; the
        # recipe owns startup image generation and product verification.
        self.service_state()
        self.subordinate_ids()
        self.package_cleanup()
        self.runtime_cleanup(homes)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=STAGES)
    parser.add_argument("root")
    args = parser.parse_args()
    try:
        Cleanup(args.root, args.stage,
                os.environ.get("ROOTFS_BUILD_DPKG_OPTIONS", ""),
                os.environ.get("ROOTFS_BUILD_APT_CONFIG", "")).run()
    except (Invalid, OSError, UnicodeError, ValueError) as exc:
        print("[CLEAN][ERR] " + str(exc), file=sys.stderr)
        return 95
    if args.stage == "t1-pre-boot":
        print("[CLEAN][T1-PRE-BOOT][OK] pre-boot cleanup finished; remaining cleanup pending")
    else:
        print("[CLEAN][%s][OK] C01-C09 finished" % args.stage.upper())
    return 0


if __name__ == "__main__":
    sys.exit(main())

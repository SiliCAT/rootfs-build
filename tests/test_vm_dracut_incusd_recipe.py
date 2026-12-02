"""Capture the recipe's real invocation without installing target packages."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

REPOSITORY = Path(__file__).resolve().parents[1]
RECIPE = REPOSITORY / "recipes/amd64/trixie/vm-dracut-incusd/recipe.sh"
VERIFY = RECIPE.with_name("verify.sh")


class VmDracutIncusdRecipeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="vm-dracut-recipe-")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base / "target with space\nand newline"
        self.root.mkdir()
        tools = self.base / "tools"
        tools.mkdir()
        if os.geteuid() != 0:
            self.executable(tools / "id", "#!/bin/sh\nprintf '0\\n'\n")
        self.capture = self.base / "capture.json"
        self.calls = self.base / "calls.jsonl"
        self.executable(tools / "mmdebstrap", "#!" + sys.executable + "\n" + '''
import json, os, sys
from pathlib import Path
lease = Path(os.environ["ROOTFS_CLEANUP_LEASE"])
Path(os.environ["TEST_CAPTURE"]).write_text(json.dumps({
    "args": sys.argv[1:],
    "apt": os.environ["ROOTFS_BUILD_APT_CONFIG"],
    "dpkg": os.environ["ROOTFS_BUILD_DPKG_OPTIONS"],
    "required": os.environ["ROOTFS_REQUIRED_PACKAGES"],
    "cleanup": os.environ["ROOTFS_CLEANUP"],
    "lease": str(lease), "lease_data": lease.read_text(),
    "lease_mode": lease.stat().st_mode & 0o777,
}))
raise SystemExit(int(os.environ["TEST_MM_RC"]))
''')
        self.executable(tools / "python3", "#!" + sys.executable + "\n" + '''
import json, os, sys
from pathlib import Path
with Path(os.environ["TEST_CALLS"]).open("a") as out:
    out.write(json.dumps(sys.argv[1:]) + "\\n")
raise SystemExit(int(os.environ.get("TEST_CLEANUP_RC", "0")))
''')
        self.env = dict(os.environ, PATH=str(tools) + os.pathsep + os.environ["PATH"],
                        TEST_CAPTURE=str(self.capture), TEST_CALLS=str(self.calls),
                        TEST_MM_RC="37")

    @staticmethod
    def executable(path, text):
        path.write_text(text)
        path.chmod(0o755)

    def run_recipe(self, mm_rc=37, cleanup_rc=0):
        result = subprocess.run([str(RECIPE), str(self.root)], cwd="/",
                                env=dict(self.env, TEST_MM_RC=str(mm_rc),
                                         TEST_CLEANUP_RC=str(cleanup_rc)),
                                text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, mm_rc or cleanup_rc, result.stdout + result.stderr)
        capture = json.loads(self.capture.read_text())
        self.assertEqual(capture["lease_data"], str(self.root))
        self.assertEqual(capture["lease_mode"], 0o600)
        self.assertFalse(Path(capture["lease"]).exists())
        return capture

    @staticmethod
    def hooks(capture, kind):
        return [arg.split("=", 1)[1] for arg in capture["args"]
                if arg.startswith("--" + kind + "-hook=")]

    def test_product_policy_and_independent_declarations(self):
        c = self.run_recipe()
        args = c["args"]
        include = next(arg.split("=", 1)[1] for arg in args if arg.startswith("--include="))
        self.assertEqual(include, c["required"])
        self.assertEqual(include.split(), """init systemd systemd-sysv dbus netbase iproute2
            curl sudo tzdata locales dialog apt-utils ca-certificates openssh-server nfs-common
            ifupdown systemd-timesyncd zstd xz-utils lz4 bzip2 gzip iputils-ping procps ethtool
            rsyslog logrotate xfsprogs btrfs-progs e2fsprogs bcache-tools lvm2
            thin-provisioning-tools nbd-client open-iscsi qemu-guest-agent open-vm-tools
            systemd-zram-generator busybox-static rsync dracut dracut-network linux-image-amd64
            firmware-realtek firmware-misc-nonfree ceph-common incus-base apparmor apparmor-utils""".split())
        self.assertEqual(c["apt"], 'Acquire::Languages "none";\nAPT::Install-Recommends "0";\nAPT::Install-Suggests "0";')
        self.assertEqual(c["dpkg"].splitlines(), ["path-exclude=/usr/share/doc/*",
                         "path-exclude=/usr/share/man/*", "path-exclude=/usr/share/locale/*",
                         "path-include=/usr/share/locale/locale.alias"])
        self.assertIn("--dpkgopt=" + c["dpkg"], args)
        self.assertFalse(any(arg.startswith("--aptopt=") for arg in args))
        setup = "\n".join(self.hooks(c, "setup"))
        self.assertIn("etc/apt/apt.conf.d/90-rootfs-build", setup)
        self.assertNotIn("90-vm-sandbox-build", setup)
        self.assertIn("https://pkgs.zabbly.com/incus/lts-6.0", setup)
        self.assertIn("Signed-By:", setup)
        self.assertIn("4EFC590696CB15B87C73A3AD82CC8797C838DCFD", "\n".join(self.hooks(c, "customize")))
        self.assertIn("Package: incus-base incus-client", setup)
        self.assertIn("Pin-Priority: -1", setup)
        self.assertTrue(RECIPE.with_name("zabbly.asc").is_file())
        self.assertNotIn("incus-client", include.split())
        for policy in ('options nbd nbds_max=6', 'network nfs nbd kernel-network-modules shutdown',
                       'network-legacy network-manager connman busybox',
                       'virtio_pci nbd xfs btrfs ext4',
                       'systemd-networkd-wait-online --any --ipv4'):
            self.assertIn(policy, setup)

    def test_native_package_and_boot_hook_order(self):
        c = self.run_recipe()
        hooks = self.hooks(c, "customize")
        package, pre, boot, post = hooks[-4:]
        service = hooks[-5]
        for unit in ("rsyslog.service", "qemu-guest-agent.service", "open-vm-tools.service",
                     "incus.service", "incus.socket", "incus-user.socket", "incus-user.service",
                     "incus-startup.service", "incus-lxcfs.service"):
            self.assertIn('ln -sf /dev/null "$1/etc/systemd/system/' + unit + '"', service)
        self.assertNotIn('.target.wants/', service)
        self.assertNotIn('systemctl disable', service)
        self.assertIn('incus-lxcfs.service', VERIFY.read_text())
        self.assertIn('exit 101', '\n'.join(self.hooks(c, "setup")))
        self.assertIn("apt-get --error-on=any update", package)
        self.assertIn('apt-mark manual "$@"', package)
        self.assertLess(package.index("apt-mark manual"), package.index("apt-get autoremove"))
        self.assertIn("dpkg --audit", package)
        self.assertIn("apt-cache madison", package)
        self.assertIn("1:6.0.*-debian13-*", package)
        self.assertIn("dpkg --compare-versions", package)
        self.assertLess(package.index("apt-cache madison"), package.index("apt-get clean"))
        self.assertEqual(pre, 'python3 "$ROOTFS_CLEANUP" t1-pre-boot "$1"')
        self.assertIn('dracut --force --kver', boot)
        self.assertNotIn("apt-get", boot)
        self.assertIn("dpkg --audit", boot)
        self.assertEqual(post, 'python3 "$ROOTFS_CLEANUP" t1-post-boot "$1"')
        self.assertNotIn("clean_tree", RECIPE.read_text())
        for hook in self.hooks(c, "setup") + hooks:
            subprocess.run(["sh", "-n"], input=hook, text=True, check=True, capture_output=True)
            marker = " <<'EOF'\n"
            if marker in hook:
                body = hook.split(marker, 1)[1].split("\nEOF", 1)[0]
                subprocess.run(["sh", "-n"], input=body, text=True, check=True, capture_output=True)
        subprocess.run(["sh", "-n", str(RECIPE)], check=True, capture_output=True)
        subprocess.run(["bash", "-n", str(VERIFY)], check=True, capture_output=True)

    def test_offline_stages_only_after_success(self):
        self.run_recipe()
        self.assertFalse(self.calls.exists())
        c = self.run_recipe(mm_rc=0)
        calls = [json.loads(line) for line in self.calls.read_text().splitlines()]
        self.assertEqual(calls, [[c["cleanup"], "t2", str(self.root)],
                                 [c["cleanup"], "verify", str(self.root)]])
        self.calls.unlink()
        c = self.run_recipe(mm_rc=0, cleanup_rc=95)
        calls = [json.loads(line) for line in self.calls.read_text().splitlines()]
        self.assertEqual(calls, [[c["cleanup"], "t2", str(self.root)]])


if __name__ == "__main__":
    unittest.main()

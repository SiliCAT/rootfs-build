"""Capture the standalone recipe contract; never run package hooks in these tests."""

import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

REPOSITORY = Path(__file__).resolve().parents[1]
RECIPE = REPOSITORY / "recipes/arm64/trixie/rpi-incusd-zabbly/recipe.sh"


class RpiIncusdZabblyRecipeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="rpi-incusd-tests-")
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.root = self.base / "root with space\nand newline"
        self.root.mkdir()
        self.tools = self.base / "tools"
        self.tools.mkdir()
        self.tool('id', '#!/bin/sh\nprintf "0\\n"\n')
        self.tool('dpkg', '#!/bin/sh\nprintf "%s\\n" "${TEST_ARCH:-arm64}"\n')
        self.tool('mmdebstrap', '''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
Path(os.environ['CAPTURE']).write_text(json.dumps(sys.argv[1:]))
raise SystemExit(37)
''')
        self.environment = dict(os.environ, PATH=str(self.tools)+os.pathsep+os.environ['PATH'],
                                CAPTURE=str(self.base/'args.json'))

    def tool(self, name, contents):
        path = self.tools/name
        path.write_text(contents)
        path.chmod(0o755)

    def capture(self):
        result = subprocess.run([str(RECIPE), str(self.root)], env=self.environment,
                                capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 37, result.stdout+result.stderr)
        return json.loads((self.base/'args.json').read_text())

    def test_package_set_preserves_original_arm_recipe(self):
        args = self.capture()
        packages = next(arg.split('=', 1)[1] for arg in args if arg.startswith('--include=')).split()
        expected = '''init systemd systemd-sysv dbus netbase iproute2 curl sudo tzdata locales
        dialog apt-utils ca-certificates autofs nfs-common ifupdown systemd-timesyncd zstd xz-utils
        lz4 bzip2 gzip iputils-ping procps ethtool xfsprogs btrfs-progs bcache-tools smartmontools mdadm lvm2 thin-provisioning-tools
        ceph-common nbd-client open-iscsi systemd-zram-generator busybox-static rsync rsyslog openssh-server incus-base
        apparmor apparmor-utils linux-image-arm64 linux-headers-arm64 firmware-misc-nonfree dpkg-dev
        dracut dracut-network i2c-tools zfsutils-linux zfs-dkms zfs-zed'''.split()
        self.assertCountEqual(packages, expected)
        self.assertEqual(len(packages), len(set(packages)))
        hooks = '\n'.join(arg for arg in args if arg.startswith('--customize-hook='))
        self.assertIn('install -y --no-install-recommends raspi-firmware', hooks)
        self.assertIn('ln -sf /dev/null "$1/etc/systemd/system/smartmontools.service"', hooks)

    def test_native_directory_and_original_source_suites(self):
        args = self.capture()
        for flag in ('--mode=root', '--format=directory', '--architectures=arm64'):
            self.assertIn(flag, args)
        self.assertEqual(args[-6], str(self.root))
        self.assertEqual(args[-5:], [
            'deb https://deb.debian.org/debian trixie main contrib non-free non-free-firmware',
            'deb https://deb.debian.org/debian trixie-updates main contrib non-free non-free-firmware',
            'deb https://security.debian.org/debian-security trixie-security main contrib non-free non-free-firmware',
            'deb https://deb.debian.org/debian trixie-backports main contrib non-free-firmware',
            'deb-src https://deb.debian.org/debian trixie-backports main contrib non-free-firmware'])

    def test_non_native_builder_is_rejected_before_bootstrap(self):
        result = subprocess.run([str(RECIPE), str(self.root)], env=dict(self.environment, TEST_ARCH='amd64'),
                                capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 95)
        self.assertFalse((self.base/'args.json').exists())

    def test_job_wrapper_rejects_wrong_native_builder_for_each_architecture(self):
        for target, actual, expected in (
                ('arm64-trixie-rpi-incusd-zabbly', 'amd64', 'arm64'),
                ('amd64-trixie-memini', 'arm64', 'amd64')):
            with self.subTest(target=target):
                state = self.base/target
                state.mkdir()
                result = subprocess.run(
                    [str(REPOSITORY/'scripts/run-target.sh'), target, str(state)],
                    env=dict(self.environment, TEST_ARCH=actual), capture_output=True, text=True, timeout=5)
                self.assertEqual(result.returncode, 1, result.stdout+result.stderr)
                self.assertIn(f'Native {expected} builder required', result.stderr)
                self.assertFalse((self.base/'args.json').exists())

    def finalize_fixture(self, package_result):
        for name in ('etc', 'usr', 'var'):
            (package_result/name).mkdir(exist_ok=True)
        # Simulate the filesystem left by successful package installation, then
        # execute the real post-mmdebstrap finalization (without package hooks).
        self.tool('mmdebstrap', '''#!/usr/bin/env python3
import os, shutil, sys
from pathlib import Path
root = Path(sys.argv[sys.argv.index('trixie') + 1])
shutil.copytree(os.environ['PACKAGE_RESULT'], root, dirs_exist_ok=True, symlinks=True)
''')
        return subprocess.run([str(RECIPE), str(self.root)],
                              env=dict(self.environment, PACKAGE_RESULT=str(package_result)),
                              capture_output=True, text=True, timeout=5)

    @unittest.skipUnless(os.geteuid() == 0, 'requires root for finalization ownership checks')
    def test_finalization_removes_package_root_subids_and_preserves_other_entries(self):
        package_result = self.base/'package-result'
        (package_result/'etc').mkdir(parents=True)
        contents = ('# package-generated allocations\nroot:1000000:1000000000\n'
                    'silicat:2000000000:65536\nrootless:2100000000:65536\nroot:100000:65536\n')
        expected = ('# package-generated allocations\nsilicat:2000000000:65536\n'
                    'rootless:2100000000:65536\n')
        for name in ('subuid', 'subgid', 'subuid-', 'subgid-'):
            path = package_result/'etc'/name
            path.write_text(contents)
            path.chmod(0o640)
        result = self.finalize_fixture(package_result)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        for name in ('subuid', 'subgid', 'subuid-', 'subgid-'):
            path = self.root/'etc'/name
            self.assertEqual(path.read_text(), expected)
            self.assertEqual(path.stat().st_mode & 0o777, 0o640)
            self.assertEqual((path.stat().st_uid, path.stat().st_gid), (0, 0))
        self.assertFalse(list((self.root/'etc').glob('.rootfs-subids.*')))

    @unittest.skipUnless(os.geteuid() == 0, 'requires root for finalization ownership checks')
    def test_finalization_does_not_create_missing_subid_files(self):
        package_result = self.base/'package-result'
        package_result.mkdir()
        result = self.finalize_fixture(package_result)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        for name in ('subuid', 'subgid', 'subuid-', 'subgid-'):
            self.assertFalse((self.root/'etc'/name).exists())

    @unittest.skipUnless(os.geteuid() == 0, 'requires root for finalization ownership checks')
    def test_finalization_rejects_subid_symlink_without_changing_its_target(self):
        package_result = self.base/'package-result'
        (package_result/'etc').mkdir(parents=True)
        outside = self.base/'outside'
        outside.write_text('root:1000000:1000000000\n')
        (package_result/'etc/subuid').symlink_to(outside)
        result = self.finalize_fixture(package_result)
        self.assertEqual(result.returncode, 95, result.stdout+result.stderr)
        self.assertIn('expected regular file: etc/subuid', result.stderr)
        self.assertEqual(outside.read_text(), 'root:1000000:1000000000\n')

    def test_hooks_have_valid_shell_syntax_and_no_instance_policies(self):
        args = self.capture()
        for hook in (arg.split('=', 1)[1] for arg in args if re.match('--(?:setup|customize)-hook=', arg)):
            subprocess.run(['sh', '-n'], input=hook, text=True, check=True, capture_output=True)
            marker = "sh -euxs <<'EOF'\n"
            if marker in hook:
                body = hook.split(marker, 1)[1].split('\nEOF', 1)[0]
                subprocess.run(['sh', '-n'], input=body, text=True, check=True, capture_output=True)
            self.assertNotIn('zfs_arc_max', hook)
            self.assertNotIn('/etc/subuid', hook)
            self.assertNotIn('/etc/subgid', hook)
        setup = '\n'.join(arg for arg in args if arg.startswith('--setup-hook='))
        self.assertNotIn('MODULES=most', setup)
        self.assertIn('hostonly="no"', setup)
        self.assertIn('Pin: source-version 2.4.*', setup)
        self.assertIn('99_backports-policy', setup)
        self.assertNotIn('90_zfs', setup)
        self.assertIn('zfs-zed.service', hooks_text := '\n'.join(args))
        self.assertIn('t1-pre-boot', hooks_text)
        self.assertIn('t1-post-boot', hooks_text)
        self.assertIn('dracut --force --kver', hooks_text)
        self.assertNotIn('update-initramfs -u', hooks_text)

    def test_zabbly_scope_and_protected_baseline(self):
        args = self.capture()
        setup = '\n'.join(arg for arg in args if arg.startswith('--setup-hook='))
        hooks = '\n'.join(arg for arg in args if arg.startswith('--customize-hook='))
        self.assertIn('Architectures: arm64', setup)
        self.assertIn('https://pkgs.zabbly.com/incus/lts-6.0', setup)
        self.assertIn('Package: incus-base incus-client\nPin: origin pkgs.zabbly.com\nPin-Priority: 700', setup)
        self.assertIn('Package: *\nPin: origin pkgs.zabbly.com\nPin-Priority: -1', setup)
        self.assertIn('Signed-By: /etc/apt/keyrings/zabbly.asc 4EFC590696CB15B87C73A3AD82CC8797C838DCFD', hooks)
        self.assertIn('trixie/main arm64 Packages', hooks)
        self.assertIn('1:6.0.*-debian13-*', hooks)
        self.assertIn('incus-lxcfs.service', hooks)
        self.assertNotIn('rm -f -- "$1/etc/systemd/system/sockets.target.wants/incus', hooks)
        base = RECIPE.parent.parent / 'rpi-incusd'
        vm = REPOSITORY / 'recipes/amd64/trixie/vm-dracut-incusd'
        self.assertEqual(RECIPE.with_name('zabbly.asc').read_bytes(), (vm/'zabbly.asc').read_bytes())
        self.assertEqual(RECIPE.with_name('verify-initramfs.sh').read_bytes(), (base/'verify-initramfs.sh').read_bytes())
        original = (base/'recipe.sh').read_text()
        derived = RECIPE.read_text()
        for start, end in (
            ('    # [APT/ZFS]', "  ' \\"),
            ('    # Kernel modules / initramfs boot path', "  ' \\"),
            ('    # Directory layout only:', "  ' \\"),
            ('# Audit actual target APT decisions', '# [KERNEL/ZFS]'),
            ('# [KERNEL/ZFS]', '[RPI-INCUSD 3/3]'),
        ):
            # Compare protected sections using the actual hook delimiter, normalizing only log names.
            left = original.split(start, 1)[1].split(end, 1)[0]
            right = derived.replace('RPI-INCUSD-ZABBLY', 'RPI-INCUSD').split(start, 1)[1].split(end, 1)[0]
            self.assertEqual(left, right, start)
        verifier = RECIPE.with_name('verify.sh')
        subprocess.run(['bash', '-n', str(verifier)], check=True, capture_output=True)
        self.assertIn('native activation link changed', verifier.read_text())

    def test_registered_zabbly_target_is_native_and_separate(self):
        registry = json.loads((REPOSITORY/'targets/targets.json').read_text())
        base = registry['arm64-trixie-rpi-incusd']
        variant = registry['arm64-trixie-rpi-incusd-zabbly']
        self.assertEqual(variant, dict(base, name='rpi-incusd-zabbly',
                                       recipe='recipes/arm64/trixie/rpi-incusd-zabbly/recipe.sh'))

    def test_unified_menu_contains_exactly_registered_targets(self):
        registry = json.loads((REPOSITORY/'targets/targets.json').read_text())
        menu = (REPOSITORY/'.github/workflows/rootfs.yml').read_text().split('        options:\n', 1)[1]
        options = re.findall(r'^          - (\S+)$', menu, re.M)
        self.assertCountEqual(options, registry)

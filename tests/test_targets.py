import hashlib
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock


REPOSITORY = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("rootfs_target", REPOSITORY / "scripts/target.py")
TARGET = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(TARGET)
TARGET_ID = "amd64-trixie-memini"


class TargetTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="rootfs-target-tests-")
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)

    def test_registered_memini_target(self):
        target = TARGET.resolve(TARGET_ID)
        self.assertEqual(target["artifact_name"], "rootfs-trixie-amd64-memini")
        self.assertEqual(target["execution"], "native")
        self.assertIn("@sha256:", target["builder_image"])

    def test_registered_vm_incusd_target(self):
        target = TARGET.resolve("amd64-trixie-vm-incusd")
        self.assertEqual(target["artifact_name"], "rootfs-trixie-amd64-vm-incusd")
        self.assertEqual(target["recipe"], "recipes/amd64/trixie/vm-incusd/recipe.sh")
        self.assertEqual(target["platform"], "linux/amd64")

    def test_registered_vm_sandbox_target(self):
        target = TARGET.resolve("amd64-trixie-vm-sandbox")
        self.assertEqual(target["artifact_name"], "rootfs-trixie-amd64-vm-sandbox")
        self.assertEqual(target["recipe"], "recipes/amd64/trixie/vm-sandbox/recipe.sh")
        self.assertEqual(target["platform"], "linux/amd64")

    def test_registered_vm_dracut_sandbox_target(self):
        target = TARGET.resolve("amd64-trixie-vm-dracut-sandbox")
        self.assertEqual(target["artifact_name"], "rootfs-trixie-amd64-vm-dracut-sandbox")
        self.assertEqual(target["recipe"], "recipes/amd64/trixie/vm-dracut-sandbox/recipe.sh")
        self.assertEqual(target["platform"], "linux/amd64")
        with self.assertRaisesRegex(ValueError, "unknown target"):
            TARGET.resolve("amd64-trixie-vm-dracut")

    def test_dracut_sandbox_exports_boot_artifacts(self):
        target_id = "amd64-trixie-vm-dracut-sandbox"
        target = TARGET.resolve(target_id)
        root = self.base / "rootfs"
        output = self.base / "output"
        output.mkdir()
        (root / "boot").mkdir(parents=True)
        for version in ("6.12-fixture-a", "6.12-fixture-b"):
            (root / "lib/modules" / version).mkdir(parents=True)
            for prefix in ("vmlinuz", "initrd.img"):
                name = f"{prefix}-{version}"
                (root / "boot" / name).write_bytes(name.encode())
        report = output / f"{target['artifact_name']}.initramfs.txt"
        with mock.patch.object(TARGET.subprocess, "run", return_value=mock.Mock(stdout=b"fixture report\n")) as run, \
             mock.patch.object(TARGET, "export_rootfs_metadata") as metadata:
            TARGET.export_metadata(target_id, root, output)
        run.assert_called_once_with(
            [str((REPOSITORY / target["recipe"]).with_name("verify-initramfs.sh")), str(root)],
            check=True, stdout=TARGET.subprocess.PIPE)
        self.assertEqual(report.read_bytes(), b"fixture report\n")
        expected = [report.name]
        for version in ("6.12-fixture-a", "6.12-fixture-b"):
            for prefix in ("vmlinuz", "initrd.img"):
                name = f"{prefix}-{version}"
                self.assertEqual((output / name).read_bytes(), name.encode())
                expected.append(name)
        metadata.assert_called_once_with(target, root, output,
                                         extra={"boot_files": expected},
                                         additional_files=[output / name for name in expected])

    def test_registered_vm_dracut_incusd_target(self):
        target = TARGET.resolve("amd64-trixie-vm-dracut-incusd")
        self.assertEqual(target["artifact_name"], "rootfs-trixie-amd64-vm-dracut-incusd")
        self.assertEqual(target["recipe"], "recipes/amd64/trixie/vm-dracut-incusd/recipe.sh")
        self.assertEqual(target["platform"], "linux/amd64")
        with self.assertRaisesRegex(ValueError, "unknown target"):
            TARGET.resolve("amd64-trixie-vm-dracut")

    def test_dracut_incusd_exports_boot_artifacts(self):
        target_id = "amd64-trixie-vm-dracut-incusd"
        target = TARGET.resolve(target_id)
        root = self.base / "rootfs"
        output = self.base / "output"
        output.mkdir()
        (root / "boot").mkdir(parents=True)
        for version in ("6.12-fixture-a", "6.12-fixture-b"):
            (root / "lib/modules" / version).mkdir(parents=True)
            for prefix in ("vmlinuz", "initrd.img"):
                name = f"{prefix}-{version}"
                (root / "boot" / name).write_bytes(name.encode())
        report = output / f"{target['artifact_name']}.initramfs.txt"
        with mock.patch.object(TARGET.subprocess, "run", return_value=mock.Mock(stdout=b"fixture report\n")) as run, \
             mock.patch.object(TARGET, "export_rootfs_metadata") as metadata:
            TARGET.export_metadata(target_id, root, output)
        run.assert_called_once_with(
            [str((REPOSITORY / target["recipe"]).with_name("verify-initramfs.sh")), str(root)],
            check=True, stdout=TARGET.subprocess.PIPE)
        self.assertEqual(report.read_bytes(), b"fixture report\n")
        expected = [report.name]
        for version in ("6.12-fixture-a", "6.12-fixture-b"):
            for prefix in ("vmlinuz", "initrd.img"):
                name = f"{prefix}-{version}"
                self.assertEqual((output / name).read_bytes(), name.encode())
                expected.append(name)
        metadata.assert_called_once_with(target, root, output,
                                         extra={"boot_files": expected},
                                         additional_files=[output / name for name in expected])

    def test_registered_arm64_target_selects_native_arm_backend(self):
        resolved = TARGET.resolve("arm64-trixie-rpi-incusd")
        self.assertEqual(resolved["artifact_name"], "rootfs-trixie-arm64-rpi-incusd")
        self.assertEqual(resolved["recipe"], "recipes/arm64/trixie/rpi-incusd/recipe.sh")
        self.assertEqual(resolved["architecture"], "arm64")
        self.assertEqual(resolved["platform"], "linux/arm64")
        self.assertEqual(resolved["runner"], "ubuntu-24.04-arm")

    def test_crossed_native_runner_is_rejected(self):
        self.registry(runner="ubuntu-24.04-arm")
        with mock.patch.object(TARGET, "REPOSITORY", self.base), self.assertRaisesRegex(ValueError, "unsupported"):
            TARGET.resolve(TARGET_ID)

    def test_unknown_target_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "unknown target"):
            TARGET.resolve("unregistered-target")

    def registry(self, **changes):
        target = json.loads((REPOSITORY / "targets/targets.json").read_text())[TARGET_ID]
        target.update(changes)
        (self.base / "targets").mkdir()
        (self.base / "targets/targets.json").write_text(json.dumps({TARGET_ID: target}))
        recipe = self.base / "recipes/amd64/trixie/memini/recipe.sh"
        recipe.parent.mkdir(parents=True)
        recipe.write_text("#!/bin/sh\nexit 0\n")
        recipe.chmod(0o755)

    def test_recipe_cannot_escape_registry_layout(self):
        self.registry(recipe="../../outside.sh")
        with mock.patch.object(TARGET, "REPOSITORY", self.base), self.assertRaises(ValueError):
            TARGET.resolve(TARGET_ID)

    def test_unsupported_backend_is_rejected(self):
        self.registry(execution="qemu")
        with mock.patch.object(TARGET, "REPOSITORY", self.base), self.assertRaisesRegex(ValueError, "unsupported"):
            TARGET.resolve(TARGET_ID)

    def test_unpinned_builder_is_rejected(self):
        self.registry(builder_image="debian:trixie-slim")
        with mock.patch.object(TARGET, "REPOSITORY", self.base), self.assertRaisesRegex(ValueError, "digest-pinned"):
            TARGET.resolve(TARGET_ID)

    def test_output_injection_is_rejected(self):
        self.registry(runner="ubuntu-24.04\nrunner=other")
        with mock.patch.object(TARGET, "REPOSITORY", self.base), self.assertRaisesRegex(ValueError, "single-line"):
            TARGET.resolve(TARGET_ID)

    def test_metadata_exports_real_package_status_and_checksums(self):
        root = self.base / "rootfs"
        database = root / "var/lib/dpkg"
        database.mkdir(parents=True)
        database.joinpath("status").write_text(
            "Package: zfs-dkms\nStatus: install ok installed\nArchitecture: all\n"
            "Version: 2.3-fixture\nDescription: fixture ZFS package\n\n"
            "Package: removed\nStatus: deinstall ok config-files\nArchitecture: amd64\n"
            "Version: 1\nDescription: fixture removed package\n\n")
        (root / "lib/modules/6.12-fixture-amd64").mkdir(parents=True)
        output = self.base / "output"
        output.mkdir()
        stem = "rootfs-trixie-amd64-memini"
        archive = output / f"{stem}.tar.xz"
        archive.write_bytes(b"metadata unit test: archive was validated by its caller")
        (output / f"{stem}.tar.xz.sha256").write_text(
            f"{hashlib.sha256(archive.read_bytes()).hexdigest()}  {archive.name}\n")
        tools = self.base / "tools"
        tools.mkdir()
        mmdebstrap = tools / "mmdebstrap"
        mmdebstrap.write_text("#!/bin/sh\nprintf 'mmdebstrap version fixture\\n'\n")
        mmdebstrap.chmod(0o755)
        with mock.patch.dict(os.environ, PATH=str(tools) + os.pathsep + os.environ["PATH"],
                             SOURCE_COMMIT="a" * 40, SOURCE_REPOSITORY="test/repo"):
            TARGET.export_metadata(TARGET_ID, root, output)
        metadata = json.loads((output / f"{stem}.build.json").read_text())
        self.assertEqual(metadata["source_commit"], "a" * 40)
        self.assertEqual(metadata["target_kernels"], ["6.12-fixture-amd64"])
        self.assertEqual(metadata["zfs_packages"], {"zfs-dkms": "2.3-fixture"})
        self.assertEqual(metadata["installed_package_count"], 1)
        self.assertFalse(metadata["boot_tested"])
        self.assertEqual((output / f"{stem}.packages.tsv").read_text(),
                         "package\tversion\tarchitecture\nzfs-dkms\t2.3-fixture\tall\n")
        for line in (output / f"{stem}.SHA256SUMS").read_text().splitlines():
            digest, name = line.split("  ", 1)
            self.assertEqual(hashlib.sha256((output / name).read_bytes()).hexdigest(), digest)

    def test_schroot_target_exports_metadata_without_kernel_modules(self):
        target_id = "amd64-trixie-schroot-maintenance"
        target = TARGET.resolve(target_id)
        root = self.base / "rootfs"
        database = root / "var/lib/dpkg"
        database.mkdir(parents=True)
        (database / "status").write_text(
            "Package: incus-client\nStatus: install ok installed\nArchitecture: amd64\n"
            "Version: 1\nDescription: fixture client package\n")
        stem = target["artifact_name"]
        archive = self.base / f"{stem}.tar.xz"
        archive.write_bytes(b"fixture archive")
        (self.base / f"{archive.name}.sha256").write_text("fixture checksum\n")

        run = TARGET.subprocess.run

        def run_tool(args, **kwargs):
            if args[0] == "mmdebstrap":
                return TARGET.subprocess.CompletedProcess(args, 0, stdout="mmdebstrap fixture\n")
            return run(args, **kwargs)

        with mock.patch.object(TARGET.subprocess, "run", side_effect=run_tool):
            TARGET.export_metadata(target_id, root, self.base)
            with self.assertRaisesRegex(ValueError, "no target kernels"):
                TARGET.export_rootfs_metadata(dict(target, requires_kernel=True), root, self.base)

        metadata = json.loads((self.base / f"{stem}.build.json").read_text())
        self.assertEqual(metadata["target_kernels"], [])
        self.assertEqual(metadata["installed_package_count"], 1)

    def test_diagnostics_copy_logs_without_following_rootfs_symlinks(self):
        state = self.base / "state"
        work = state / "work/rootfs-build.fixture"
        work.mkdir(parents=True)
        (work / "build.log").write_text("build log")
        make_log = work / "rootfs/var/lib/dkms/zfs/2.3/build/make.log"
        make_log.parent.mkdir(parents=True)
        make_log.write_text("compiler log")
        installed_log = work / "rootfs/var/lib/dkms/zfs/2.3/6.12-fixture/amd64/log/make.log"
        installed_log.parent.mkdir(parents=True)
        installed_log.write_text("installed module log")
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "dpkg.log").write_text("must not be copied")
        var = work / "rootfs/var"
        (var / "log").symlink_to(outside, target_is_directory=True)
        TARGET.collect_diagnostics(state)
        self.assertEqual((state / "logs/work/rootfs-build.fixture/build.log").read_text(), "build log")
        self.assertEqual((state / "logs" / make_log.relative_to(state)).read_text(), "compiler log")
        self.assertEqual((state / "logs" / installed_log.relative_to(state)).read_text(), "installed module log")
        self.assertFalse((state / "logs/work/rootfs-build.fixture/rootfs/var/log/dpkg.log").exists())


if __name__ == "__main__":
    unittest.main()

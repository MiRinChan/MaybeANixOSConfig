#!/usr/bin/env python3
"""Tests for vm-cgroup-nft-sync.py."""

import importlib.util
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from unittest import mock

SPEC = importlib.util.spec_from_file_location(
    "vm_cgroup_nft_sync",
    Path(__file__).with_name("vm-cgroup-nft-sync.py"),
)
SYNC = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(SYNC)


class VmCgroupNftSyncTests(unittest.TestCase):
    def test_find_vm_cgroups_filters_and_sorts(self):
        with tempfile.TemporaryDirectory() as tmp:
            slice_rel = "user.slice/user-1000.slice/user@1000.service/app.slice"
            slice_dir = Path(tmp) / slice_rel
            slice_dir.mkdir(parents=True)
            for name in [
                "coding-vm-qemu-200.service",
                "audit-vm-qemu-100.service",
                "firefox.service",
                "coding-vm-helper.service",
            ]:
                (slice_dir / name).mkdir()
            (slice_dir / "coding-vm-qemu-999.service").write_text("not a dir\n")

            pattern = re.compile(r"^(coding-vm|audit-vm)-qemu-.*\.service$")
            found = SYNC.find_vm_cgroups(tmp, slice_rel, pattern)
            self.assertEqual(
                found,
                [
                    f"{slice_rel}/audit-vm-qemu-100.service",
                    f"{slice_rel}/coding-vm-qemu-200.service",
                ],
            )

    def test_deepest_existing_path_falls_back_to_existing_ancestor(self):
        with tempfile.TemporaryDirectory() as tmp:
            slice_rel = "user.slice/user-1000.slice/user@1000.service/app.slice"
            existing = Path(tmp) / "user.slice"
            existing.mkdir()
            path, is_slice = SYNC.deepest_existing_path(tmp, slice_rel)
            self.assertEqual(path, str(existing))
            self.assertFalse(is_slice)

            (Path(tmp) / slice_rel).mkdir(parents=True)
            path, is_slice = SYNC.deepest_existing_path(tmp, slice_rel)
            self.assertEqual(path, str(Path(tmp) / slice_rel))
            self.assertTrue(is_slice)

    def test_build_nft_script(self):
        self.assertEqual(
            SYNC.build_nft_script("inet", "ts-priority", "vm_cgroups", []),
            "flush set inet ts-priority vm_cgroups\n",
        )
        self.assertEqual(
            SYNC.build_nft_script(
                "inet",
                "ts-priority",
                "vm_cgroups",
                ["user.slice/coding-vm-qemu-1.service"],
            ),
            (
                "flush set inet ts-priority vm_cgroups\n"
                'add element inet ts-priority vm_cgroups { "user.slice/coding-vm-qemu-1.service" }\n'
            ),
        )

    def test_sync_once_skips_when_already_matching(self):
        with tempfile.TemporaryDirectory() as tmp:
            slice_rel = "user.slice/app.slice"
            cg_name = "coding-vm-qemu-42.service"
            (Path(tmp) / slice_rel / cg_name).mkdir(parents=True)
            pattern = re.compile(r"^(coding-vm|audit-vm)-qemu-.*\.service$")
            with (
                mock.patch.object(
                    SYNC, "read_nft_set", return_value=[f"{slice_rel}/{cg_name}"]
                ),
                mock.patch.object(subprocess, "run") as run_mock,
            ):
                result = SYNC.sync_once(
                    tmp, slice_rel, pattern, "nft", "inet", "ts-priority", "vm_cgroups"
                )
            self.assertEqual(result, [f"{slice_rel}/{cg_name}"])
            run_mock.assert_not_called()

    def test_sync_once_retries_on_disappearing_cgroup(self):
        with tempfile.TemporaryDirectory() as tmp:
            slice_rel = "user.slice/app.slice"
            slice_dir = Path(tmp) / slice_rel
            slice_dir.mkdir(parents=True)
            vanished = slice_dir / "coding-vm-qemu-1.service"
            kept = slice_dir / "audit-vm-qemu-2.service"
            vanished.mkdir()
            kept.mkdir()
            pattern = re.compile(r"^(coding-vm|audit-vm)-qemu-.*\.service$")

            calls = []

            def fake_run(args, input=None, **_kwargs):
                calls.append(input)
                if len(calls) == 1:
                    vanished.rmdir()
                    return subprocess.CompletedProcess(
                        args, 1, stdout="", stderr="Error: No such file or directory\n"
                    )
                return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

            with (
                mock.patch.object(SYNC, "read_nft_set", return_value=[]),
                mock.patch.object(subprocess, "run", side_effect=fake_run),
            ):
                result = SYNC.sync_once(
                    tmp, slice_rel, pattern, "nft", "inet", "ts-priority", "vm_cgroups"
                )
            self.assertEqual(result, [f"{slice_rel}/audit-vm-qemu-2.service"])
            self.assertEqual(len(calls), 2)

    def test_sync_targets_syncs_vm_and_throne_sets_independently(self):
        with tempfile.TemporaryDirectory() as tmp:
            slice_rel = "user.slice/user-1000.slice/user@1000.service/app.slice"
            slice_dir = Path(tmp) / slice_rel
            slice_dir.mkdir(parents=True)
            for name in [
                "coding-vm-qemu-7.service",
                "app-throne@e707adfa.service",
                "app-throne-cli-1234.service",
                "firefox.service",
            ]:
                (slice_dir / name).mkdir()

            targets = [
                ("vm_cgroups", re.compile(r"^(coding-vm|audit-vm)-qemu-.*\.service$")),
                SYNC.parse_extra_set(
                    r"throne_cgroups=^app-[Tt]hrone(@|-).*\.(service|scope)$"
                ),
            ]
            with (
                mock.patch.object(SYNC, "read_nft_set", return_value=[]),
                mock.patch.object(
                    subprocess,
                    "run",
                    return_value=subprocess.CompletedProcess([], 0, "", ""),
                ) as run_mock,
            ):
                results = SYNC.sync_targets(
                    tmp, slice_rel, targets, "nft", "inet", "ts-priority", force=True
                )

            self.assertEqual(
                results,
                {
                    "vm_cgroups": [f"{slice_rel}/coding-vm-qemu-7.service"],
                    "throne_cgroups": [
                        f"{slice_rel}/app-throne-cli-1234.service",
                        f"{slice_rel}/app-throne@e707adfa.service",
                    ],
                },
            )
            self.assertEqual(run_mock.call_count, 2)

    def test_sync_bpf_map_updates_and_deletes_entries(self):
        with tempfile.TemporaryDirectory() as tmp:
            slice_rel = "user.slice/app.slice"
            cg_dir = Path(tmp) / slice_rel / "app-throne@autostart.service"
            cg_dir.mkdir(parents=True)
            cg_id = cg_dir.stat().st_ino
            bpf_map = Path(tmp) / "cgroup_marks"
            bpf_map.write_text("")

            stale_id = 999999
            calls = []

            def fake_run(args, **_kwargs):
                calls.append(args)
                return subprocess.CompletedProcess(args, 0, "", "")

            with (
                mock.patch.object(
                    SYNC, "read_bpf_map", return_value={stale_id: 0x2024}
                ),
                mock.patch.object(subprocess, "run", side_effect=fake_run),
            ):
                result = SYNC.sync_bpf_map(
                    tmp,
                    {"throne_cgroups": [f"{slice_rel}/app-throne@autostart.service"]},
                    [("throne_cgroups", 0x2025)],
                    "bpftool",
                    str(bpf_map),
                )

            self.assertEqual(result, {cg_id: 0x2025})
            self.assertEqual(len(calls), 2)
            self.assertEqual(calls[0][1:5], ["map", "update", "pinned", str(bpf_map)])
            self.assertEqual(calls[1][1:5], ["map", "delete", "pinned", str(bpf_map)])


if __name__ == "__main__":
    unittest.main()

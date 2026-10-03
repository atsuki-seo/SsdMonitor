import os
import unittest
from types import SimpleNamespace

from ssd_monitor import probe

ROOT = os.path.join(os.path.dirname(__file__), "fixtures", "sysroot")


def fake_statvfs(table):
    def statvfs(path):
        if path not in table:
            raise OSError(2, "No such file or directory", path)
        blocks, bfree, bavail = table[path]
        return SimpleNamespace(f_frsize=4096, f_blocks=blocks, f_bfree=bfree, f_bavail=bavail)
    return statvfs


class ParseMountinfoTest(unittest.TestCase):
    def test_fields_and_escapes(self):
        entries = probe.read_mountinfo(ROOT)
        by_mp = probe.mounted_points(entries)
        root = by_mp["/"]
        self.assertEqual((root.major, root.minor, root.fstype, root.source),
                         (259, 2, "ext4", "/dev/nvme0n1p2"))
        self.assertIn("/mnt/my disk", by_mp)
        self.assertEqual(by_mp["/data/snapshots"].root, "/@snap")

    def test_malformed_lines_are_skipped(self):
        entries = probe.parse_mountinfo("garbage\n1 0 8:1 / / rw - ext4 /dev/sda1 rw\n")
        self.assertEqual([e.mount_point for e in entries], ["/"])

    def test_later_entry_wins_for_overmount(self):
        text = ("1 0 8:1 / /mnt rw - ext4 /dev/sda1 rw\n"
                "2 1 8:17 / /mnt rw - ext4 /dev/sdb1 rw\n")
        self.assertEqual(probe.mounted_points(probe.parse_mountinfo(text))["/mnt"].source,
                         "/dev/sdb1")


class ResolveTest(unittest.TestCase):
    def entry(self, mount_point):
        return probe.mounted_points(probe.read_mountinfo(ROOT))[mount_point]

    def test_nvme_partition(self):
        volume = probe.describe(self.entry("/"), ROOT)
        self.assertEqual(volume.device, "nvme0n1p2")
        self.assertEqual(volume.disks, ["nvme0n1"])
        self.assertTrue(volume.is_ssd)
        self.assertEqual(volume.model, "EXAMPLE NVME SSD 1TB")

    def test_lvm_on_dm_crypt_resolves_to_physical_disk(self):
        volume = probe.describe(self.entry("/home"), ROOT)
        self.assertEqual(volume.device, "dm-1")
        self.assertEqual(volume.disks, ["nvme0n1"])
        self.assertTrue(volume.is_ssd)

    def test_dm_crypt_via_mapper_symlink(self):
        volume = probe.describe(self.entry("/crypt"), ROOT)
        self.assertEqual(volume.device, "dm-0")
        self.assertEqual(volume.disks, ["nvme0n1"])

    def test_btrfs_anonymous_device_uses_source(self):
        volume = probe.describe(self.entry("/data"), ROOT)
        self.assertEqual(volume.device, "sdb1")
        self.assertEqual(volume.disks, ["sdb"])
        self.assertTrue(volume.is_ssd)

    def test_hdd_is_not_ssd(self):
        self.assertFalse(probe.describe(self.entry("/mnt/hdd"), ROOT).is_ssd)

    def test_loop_device_is_not_ssd(self):
        self.assertFalse(probe.describe(self.entry("/mnt/img"), ROOT).is_ssd)

    def test_unknown_device(self):
        entry = probe.MountEntry(1, 0, 99, "/", "/x", "ext4", "/dev/nonexistent")
        volume = probe.describe(entry, ROOT)
        self.assertIsNone(volume.device)
        self.assertIsNone(volume.is_ssd)


class DiscoverTest(unittest.TestCase):
    def test_candidates(self):
        mounts = [v.mount_point for v in probe.discover(ROOT)]
        # / dedupes /srv/bind, /data dedupes /data/snapshots;
        # HDD, loop, squashfs, nfs, fuse and tmpfs are excluded.
        self.assertEqual(mounts, ["/", "/data", "/home", "/crypt", "/boot/efi", "/mnt/my disk"])


class MeasureTest(unittest.TestCase):
    def test_values_match_df_formulas(self):
        statvfs = fake_statvfs({"/": (1000, 400, 350)})
        [status] = probe.measure(["/"], ROOT, statvfs=statvfs)
        self.assertTrue(status.available)
        self.assertEqual(status.free_bytes, 350 * 4096)
        self.assertEqual(status.total_bytes, 1000 * 4096)
        self.assertEqual(status.used_bytes, 600 * 4096)
        self.assertAlmostEqual(status.used_fraction, 600 / 950)
        self.assertEqual(status.device, "nvme0n1p2")

    def test_unmounted_target_is_unavailable(self):
        # statvfs would succeed on the bare directory; it must not be consulted.
        statvfs = fake_statvfs({"/mnt/data": (1, 1, 1)})
        [status] = probe.measure(["/mnt/data"], ROOT, statvfs=statvfs)
        self.assertFalse(status.available)

    def test_statvfs_error_is_contained(self):
        statuses = probe.measure(["/home", "/"], ROOT, statvfs=fake_statvfs({"/": (10, 5, 5)}))
        self.assertEqual([s.available for s in statuses], [False, True])

    def test_network_fs_is_never_statted(self):
        def boom(path):
            raise AssertionError("statvfs must not be called for " + path)
        [status] = probe.measure(["/mnt/nas"], ROOT, statvfs=boom)
        self.assertFalse(status.available)

    def test_missing_mountinfo(self):
        with self.assertLogs("ssd_monitor.probe", "WARNING"):
            [status] = probe.measure(["/"], "/nonexistent-root", statvfs=fake_statvfs({}))
        self.assertFalse(status.available)


if __name__ == "__main__":
    unittest.main()

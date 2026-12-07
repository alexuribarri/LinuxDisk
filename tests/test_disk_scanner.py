import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from linuxdisk.core.disk_scanner import DiskScanner


class TestDiskScanner(unittest.TestCase):
    def test_is_device_or_partition_avoids_prefix_collision(self):
        self.assertTrue(DiskScanner._is_device_or_partition("/dev/sda", "/dev/sda"))
        self.assertTrue(DiskScanner._is_device_or_partition("/dev/sda1", "/dev/sda"))
        self.assertTrue(DiskScanner._is_device_or_partition("/dev/sda12", "/dev/sda"))
        self.assertFalse(DiskScanner._is_device_or_partition("/dev/sdaa", "/dev/sda"))
        self.assertFalse(DiskScanner._is_device_or_partition("/dev/sdaa1", "/dev/sda"))

        self.assertTrue(DiskScanner._is_device_or_partition("/dev/nvme0n1p1", "/dev/nvme0n1"))
        self.assertTrue(DiskScanner._is_device_or_partition("/dev/nvme0n1p10", "/dev/nvme0n1"))
        self.assertFalse(DiskScanner._is_device_or_partition("/dev/nvme0n10", "/dev/nvme0n1"))
        self.assertFalse(DiskScanner._is_device_or_partition("/dev/nvme0n10p1", "/dev/nvme0n1"))

    def test_format_bytes(self):
        self.assertEqual(DiskScanner.format_bytes(0), "0 Bytes")
        self.assertEqual(DiskScanner.format_bytes(10_000_000_000_000), "10.0 TB")
        self.assertEqual(DiskScanner.format_bytes(512_000_000_000), "512.0 GB")
        self.assertEqual(DiskScanner.format_bytes(256_000_000), "256.0 MB")

    def test_scan_disks_rotation_and_smart_error_without_false_7200rpm(self):
        scanner = DiskScanner()
        fake_lsblk = [
            {
                "name": "sda",
                "path": "/dev/sda",
                "model": "External HDD",
                "serial": "ABC123",
                "size": 10_000_000_000_000,
                "rota": True,
                "type": "disk",
                "tran": "usb",
                "children": [{"name": "sda1", "mountpoints": ["/media/alex/WD10TB"]}],
            },
            {
                "name": "nvme0n1",
                "path": "/dev/nvme0n1",
                "model": "NVMe SSD",
                "serial": "NVME1",
                "size": 1_000_000_000_000,
                "rota": False,
                "type": "disk",
                "tran": "nvme",
                "children": [{"name": "nvme0n1p1", "mountpoints": ["/"]}],
            },
        ]

        with patch.object(scanner, "_get_lsblk_disks", return_value=fake_lsblk), patch.object(
            scanner.smart_engine, "get_smart_data", return_value=None
        ), patch.object(
            scanner.smart_engine, "get_last_error", return_value="Permission denied"
        ):
            disks = scanner.scan_disks()

        self.assertEqual(len(disks), 2)
        self.assertEqual(disks[0]["rotation"], "HDD (RPM Unknown)")
        self.assertEqual(disks[0]["mounts"], ["/media/alex/WD10TB"])
        self.assertEqual(disks[0]["smart_error"], "Permission denied")
        self.assertEqual(disks[1]["rotation"], "Solid State (SSD)")


if __name__ == "__main__":
    unittest.main()

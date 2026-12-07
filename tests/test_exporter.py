import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from linuxdisk.core.exporter import ListingExporter


class TestListingExporter(unittest.TestCase):
    def test_markdown_when_smart_unavailable_never_claims_good(self):
        disk = {
            "path": "/dev/sda",
            "model": "WD Elements",
            "serial": "WD-999",
            "size_bytes": 10_000_000_000_000,
            "size_formatted": "10.0 TB",
            "rotation": "HDD (RPM Unknown)",
            "transport": "USB",
            "smart": None,
            "smart_error": "Permission denied (run with sudo for S.M.A.R.T. access)",
        }
        md = ListingExporter.generate_markdown(disk, {})
        self.assertIn("UNKNOWN — S.M.A.R.T. Unavailable", md)
        self.assertNotIn("[GOOD", md)
        self.assertNotIn("0 = Perfect", md)
        self.assertIn("Permission denied", md)

    def test_markdown_zero_power_on_hours_not_na(self):
        disk = {
            "path": "/dev/nvme0n1",
            "model": "Brand New SSD",
            "serial": "SN-001",
            "size_bytes": 1_000_000_000_000,
            "size_formatted": "1.0 TB",
            "rotation": "Solid State (SSD)",
            "transport": "NVME",
            "smart": {
                "smart_available": True,
                "health_grade": "GOOD",
                "health_score": 100,
                "power_on_hours": 0,
                "power_cycles": 1,
                "temperature": 32,
                "reallocated_sectors": 0,
                "pending_sectors": 0,
                "uncorrectable_sectors": 0,
                "firmware": "1.0",
                "interface": "NVMe",
            },
        }
        md = ListingExporter.generate_markdown(disk, {})
        self.assertIn("**[GOOD 100%]**", md)
        self.assertIn("0 hrs (0 days / 0.0 yrs)", md)
        self.assertIn("1 times", md)

    def test_markdown_includes_benchmark_meta_and_warnings(self):
        disk = {
            "path": "/dev/sda",
            "model": "WD Red",
            "serial": "S1",
            "size_bytes": 4_000_000_000_000,
            "size_formatted": "4.0 TB",
            "rotation": "5400 RPM",
            "transport": "SATA",
            "smart": {"smart_available": True, "health_grade": "GOOD", "health_score": 100},
        }
        bench = {
            "_meta": {
                "target_dir": "/tmp",
                "fstype": "tmpfs",
                "backing_disk": None,
                "disk_mismatch": True,
                "direct_io": False,
            },
            "SEQ1M_Q8T1": {
                "profile": {"name": "SEQ1M Q8T1"},
                "read_mbs": 500.5,
                "write_mbs": 420.0,
                "read_iops": 500.5,
                "write_iops": 420.0,
            },
        }
        md = ListingExporter.generate_markdown(disk, bench)
        self.assertIn("Buffered Fallback", md)
        self.assertIn("Warning:", md)
        self.assertIn("500.5 MB/s", md)
        self.assertNotIn("_meta", md)


if __name__ == "__main__":
    unittest.main()

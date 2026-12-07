import json
import os
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from linuxdisk.core.smart_engine import SmartEngine


class TestSmartEngine(unittest.TestCase):
    def setUp(self):
        self.engine = SmartEngine()
        self.engine.smartctl_path = "/usr/sbin/smartctl"

    def test_parse_healthy_ata_hdd(self):
        sample = {
            "smartctl": {"exit_status": 0},
            "device": {"name": "/dev/sda", "type": "sat"},
            "model_name": "WDC WD100EFGX-68B9N0",
            "serial_number": "WD-12345",
            "firmware_version": "81.00A81",
            "user_capacity": {"bytes": 10_000_831_348_736},
            "rotation_rate": 5400,
            "smart_status": {"passed": True},
            "temperature": {"current": 34},
            "power_on_time": {"hours": 1200},
            "power_cycle_count": 42,
            "ata_smart_attributes": {
                "table": [
                    {"id": 5, "name": "Reallocated_Sector_Ct", "value": 100, "worst": 100, "thresh": 140, "raw": {"value": 0, "string": "0"}},
                    {"id": 197, "name": "Current_Pending_Sector", "value": 100, "worst": 100, "thresh": 0, "raw": {"value": 0, "string": "0"}},
                    {"id": 198, "name": "Offline_Uncorrectable", "value": 100, "worst": 100, "thresh": 0, "raw": {"value": 0, "string": "0"}},
                ]
            },
        }
        # Note: value 100 <= thresh 140 on ID 5 would be threshold breach; make value 200 for healthy WD drive
        sample["ata_smart_attributes"]["table"][0]["value"] = 200
        sample["ata_smart_attributes"]["table"][0]["worst"] = 200

        parsed = self.engine._parse_json(sample, "/dev/sda")
        self.assertIsNotNone(parsed)
        self.assertTrue(parsed["smart_available"])
        self.assertEqual(parsed["health_grade"], "GOOD")
        self.assertEqual(parsed["health_score"], 100)
        self.assertEqual(parsed["rotation_rate"], "5400 RPM")
        self.assertEqual(parsed["interface"], "USB (SAT)")
        self.assertEqual(parsed["power_on_hours"], 1200)
        self.assertEqual(parsed["temperature"], 34)
        self.assertEqual(parsed["reallocated_sectors"], 0)
        self.assertEqual(parsed["smart_attributes"][0]["raw_hex"], "0x000000000000")

    def test_unknown_rotation_rate_does_not_claim_7200_rpm(self):
        sample = {
            "smartctl": {"exit_status": 0},
            "device": {"name": "/dev/sdb", "type": "sat"},
            "model_name": "WD Elements 10TB",
            "smart_status": {"passed": True},
        }
        parsed = self.engine._parse_json(sample, "/dev/sdb")
        self.assertIsNotNone(parsed)
        self.assertIsNone(parsed["rotation_rate"])

    def test_ata_threshold_failure_and_sata_ssd_wear(self):
        sample = {
            "smartctl": {"exit_status": 16},
            "device": {"name": "/dev/sdc", "type": "ata"},
            "model_name": "Samsung SSD 860 EVO",
            "rotation_rate": 0,
            "smart_status": {"passed": True},
            "ata_smart_attributes": {
                "table": [
                    {"id": 177, "name": "Wear_Leveling_Count", "value": 8, "worst": 8, "thresh": 0, "raw": {"value": 920, "string": "920"}},
                    {"id": 187, "name": "Reported_Uncorrect", "value": 99, "worst": 99, "thresh": 0, "raw": {"value": 3, "string": "3"}},
                ]
            },
        }
        parsed = self.engine._parse_json(sample, "/dev/sdc")
        self.assertEqual(parsed["health_grade"], "CAUTION")
        self.assertLessEqual(parsed["health_score"], 8)
        self.assertEqual(parsed["rotation_rate"], "Solid State (SSD)")

        # Now breach a threshold
        sample["ata_smart_attributes"]["table"][0]["thresh"] = 10
        parsed_bad = self.engine._parse_json(sample, "/dev/sdc")
        self.assertEqual(parsed_bad["health_grade"], "BAD")
        self.assertEqual(parsed_bad["smart_attributes"][0]["status"], "BAD")

    def test_nvme_parsing_and_decimal_tb(self):
        # 2,000,000,000 data units * 512,000 bytes = 1,024,000,000,000,000 bytes = 1024.00 TB (decimal)
        # 1,953,125 data units * 512,000 bytes = 1,000,000,000,000 bytes = 1.00 TB (decimal)
        sample = {
            "smartctl": {"exit_status": 0},
            "device": {"name": "/dev/nvme0n1", "type": "nvme"},
            "model_name": "WD_BLACK SN850X",
            "smart_status": {"passed": True},
            "nvme_smart_health_information_log": {
                "critical_warning": 0,
                "temperature": 41,
                "available_spare": 100,
                "available_spare_threshold": 10,
                "percentage_used": 5,
                "data_units_read": 1_953_125,
                "data_units_written": 3_906_250,
                "power_cycles": 15,
                "power_on_hours": 0,
                "media_errors": 0,
            },
        }
        parsed = self.engine._parse_json(sample, "/dev/nvme0n1")
        self.assertEqual(parsed["health_grade"], "GOOD")
        self.assertEqual(parsed["health_score"], 95)
        self.assertEqual(parsed["power_on_hours"], 0)
        by_name = {a["name"]: a for a in parsed["smart_attributes"]}
        self.assertEqual(by_name["Total Host Reads"]["raw_formatted"], "1.00 TB")
        self.assertEqual(by_name["Total Host Writes (TBW)"]["raw_formatted"], "2.00 TB")

    @patch("linuxdisk.core.smart_engine.subprocess.run")
    def test_usb_sat_fallback_triggers_when_default_fails(self, mock_run):
        fail_json = json.dumps({
            "smartctl": {
                "exit_status": 2,
                "messages": [{"string": "/dev/sdb: Unknown USB bridge [0x1058:0x25a3]"}],
            },
            "device": {"name": "/dev/sdb", "type": "unknown"},
        })
        sat_json = json.dumps({
            "smartctl": {"exit_status": 0},
            "device": {"name": "/dev/sdb", "type": "sat"},
            "model_name": "WDC WD100EMAZ",
            "smart_status": {"passed": True},
            "power_on_time": {"hours": 3210},
            "ata_smart_attributes": {
                "table": [
                    {"id": 5, "name": "Reallocated_Sector_Ct", "value": 100, "worst": 100, "thresh": 5, "raw": {"value": 0, "string": "0"}}
                ]
            },
        })

        mock_run.side_effect = [
            MagicMock(returncode=2, stdout=fail_json, stderr=""),
            MagicMock(returncode=0, stdout=sat_json, stderr=""),
        ]

        parsed = self.engine.get_smart_data("/dev/sdb")
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["model"], "WDC WD100EMAZ")
        self.assertEqual(parsed["power_on_hours"], 3210)
        self.assertEqual(mock_run.call_count, 2)
        self.assertIn("-d", mock_run.call_args_list[1][0][0])
        self.assertIn("sat", mock_run.call_args_list[1][0][0])

    @patch("linuxdisk.core.smart_engine.subprocess.run")
    def test_permission_denied_returns_none_without_retrying(self, mock_run):
        perm_json = json.dumps({
            "smartctl": {
                "exit_status": 2,
                "messages": [{"string": "Smartctl open device: /dev/sda failed: Permission denied"}],
            },
            "device": {"name": "/dev/sda", "type": "scsi"},
        })
        mock_run.return_value = MagicMock(returncode=2, stdout=perm_json, stderr="")

        parsed = self.engine.get_smart_data("/dev/sda")
        self.assertIsNone(parsed)
        self.assertEqual(mock_run.call_count, 1)
        self.assertIn("Permission denied", self.engine.get_last_error("/dev/sda"))

    def test_extract_poh_packed_value(self):
        self.assertEqual(SmartEngine._extract_poh(1234, "1234"), 1234)
        self.assertEqual(SmartEngine._extract_poh(123456789012, "4521h+12m+00.000s"), 4521)


if __name__ == "__main__":
    unittest.main()

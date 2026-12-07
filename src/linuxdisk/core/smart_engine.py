import json
import os
import re
import shutil
import subprocess
from typing import Any, Dict, List, Optional


class SmartEngine:
    """Core S.M.A.R.T. querying and parsing engine for Linux storage devices."""

    # SATA SSD wear attributes where normalized current value represents % life remaining (100 -> 0)
    SSD_LIFE_REMAINING_IDS = {177, 202, 231, 233}

    def __init__(self):
        self.smartctl_path = self._find_smartctl()
        self.last_errors: Dict[str, str] = {}

    @staticmethod
    def _find_smartctl() -> Optional[str]:
        found = shutil.which("smartctl")
        if found:
            return found
        for candidate in ("/usr/sbin/smartctl", "/sbin/smartctl", "/usr/local/sbin/smartctl"):
            if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                return candidate
        return None

    def get_last_error(self, device_path: str) -> Optional[str]:
        return self.last_errors.get(device_path)

    def get_smart_data(self, device_path: str) -> Optional[Dict[str, Any]]:
        """Queries smartctl in JSON mode with automatic SAT fallback for external USB drives."""
        self.last_errors.pop(device_path, None)
        if not self.smartctl_path:
            self.last_errors[device_path] = "smartctl not installed (install smartmontools)"
            return None

        # Try default, then SAT (SCSI-ATA translation for USB), then auto, then scsi
        attempts = [
            [self.smartctl_path, "-j", "-a", device_path],
            [self.smartctl_path, "-j", "-a", "-d", "sat", device_path],
            [self.smartctl_path, "-j", "-a", "-d", "auto", device_path],
            [self.smartctl_path, "-j", "-a", "-d", "scsi", device_path],
        ]

        last_err = None
        best_partial: Optional[Dict[str, Any]] = None

        for cmd in attempts:
            try:
                res = subprocess.run(cmd, capture_output=True, text=True, timeout=8)
                if not res.stdout:
                    if res.stderr:
                        last_err = res.stderr.strip().splitlines()[0]
                    continue

                data = json.loads(res.stdout)
                exit_status = data.get("smartctl", {}).get("exit_status", res.returncode)
                messages = data.get("smartctl", {}).get("messages", []) or []
                msg_text = "; ".join(
                    m.get("string", "").strip()
                    for m in messages
                    if isinstance(m, dict) and m.get("string")
                )

                # If permission denied, retrying with different -d flags will not help
                if "permission denied" in msg_text.lower() or "operation not permitted" in msg_text.lower():
                    self.last_errors[device_path] = "Permission denied (run with sudo for S.M.A.R.T. access)"
                    return None

                parsed = self._parse_json(data, device_path)
                if parsed:
                    if parsed.get("smart_available"):
                        return parsed
                    # Keep partial device info only if smartctl did not fail to open the device
                    if (exit_status & 0x03) == 0 and parsed.get("model") != "Unknown Drive":
                        best_partial = best_partial or parsed

                if msg_text:
                    last_err = msg_text
            except subprocess.TimeoutExpired:
                last_err = "smartctl timed out"
                continue
            except Exception as e:
                last_err = str(e)
                continue

        if best_partial is not None:
            if last_err:
                self.last_errors[device_path] = last_err
            return best_partial

        self.last_errors[device_path] = last_err or "S.M.A.R.T. data unavailable for this device"
        return None

    def _parse_json(self, json_data: Dict[str, Any], device_path: str) -> Optional[Dict[str, Any]]:
        if not isinstance(json_data, dict):
            return None

        exit_status = json_data.get("smartctl", {}).get("exit_status", 0)
        has_ata_table = bool(json_data.get("ata_smart_attributes", {}).get("table"))
        has_nvme_log = bool(json_data.get("nvme_smart_health_information_log"))
        has_smart_status = isinstance(json_data.get("smart_status"), dict) and "passed" in json_data["smart_status"]
        has_model = bool(json_data.get("model_name"))

        smart_available = has_ata_table or has_nvme_log or has_smart_status

        # If device open failed and we got neither identity nor S.M.A.R.T. data, reject this attempt
        if not smart_available and (not has_model or (exit_status & 0x03) != 0):
            return None

        model = json_data.get("model_name") or "Unknown Drive"
        serial = json_data.get("serial_number") or "Unknown"
        firmware = json_data.get("firmware_version") or "Unknown"

        # Capacity
        capacity_bytes = 0
        user_cap = json_data.get("user_capacity", {})
        if isinstance(user_cap, dict) and "bytes" in user_cap:
            capacity_bytes = user_cap["bytes"]

        # Rotation Rate (avoid falsely assuming 7200 RPM when unspecified)
        rot = json_data.get("rotation_rate")
        if rot == 0:
            rotation_rate: Optional[str] = "Solid State (SSD)"
        elif isinstance(rot, int) and rot > 0:
            rotation_rate = f"{rot} RPM"
        elif "nvme" in device_path.lower():
            rotation_rate = "Solid State (SSD)"
        else:
            rotation_rate = None

        # Interface
        dev_type = json_data.get("device", {}).get("type", "").lower()
        if "nvme" in dev_type or "nvme" in device_path.lower():
            interface = "NVMe"
            rotation_rate = "Solid State (SSD)"
        elif "sat" in dev_type:
            interface = "USB (SAT)"
        elif "ata" in dev_type:
            interface = "SATA"
        elif "scsi" in dev_type:
            interface = "SCSI / USB"
        else:
            interface = "SATA / USB"

        # Temperature
        temperature: Optional[int] = None
        temp_dict = json_data.get("temperature", {})
        if isinstance(temp_dict, dict) and isinstance(temp_dict.get("current"), (int, float)):
            temperature = int(temp_dict["current"])

        # Power On Hours & Cycles
        power_on_hours: Optional[int] = None
        power_cycles: Optional[int] = None
        poh_dict = json_data.get("power_on_time", {})
        if isinstance(poh_dict, dict) and isinstance(poh_dict.get("hours"), (int, float)):
            power_on_hours = int(poh_dict["hours"])

        if isinstance(json_data.get("power_cycle_count"), (int, float)):
            power_cycles = int(json_data["power_cycle_count"])

        # Parse ATA Attributes Table
        attributes: List[Dict[str, Any]] = []
        reallocated_count = 0
        pending_count = 0
        uncorrectable_count = 0
        reported_uncorr_count = 0
        threshold_failures: List[str] = []
        sata_ssd_life: Optional[int] = None

        ata_table = json_data.get("ata_smart_attributes", {}).get("table", []) or []
        for row in ata_table:
            attr_id = row.get("id")
            if not isinstance(attr_id, int):
                continue
            name = row.get("name", f"Attribute {attr_id}")
            current = row.get("value", 100)
            worst = row.get("worst", 100)
            thresh = row.get("thresh", 0)

            raw = row.get("raw", {})
            raw_val = raw.get("value", 0) if isinstance(raw, dict) else 0
            if not isinstance(raw_val, int):
                try:
                    raw_val = int(raw_val)
                except Exception:
                    raw_val = 0
            raw_str = raw.get("string", str(raw_val)) if isinstance(raw, dict) else str(raw_val)

            status = "GOOD"
            interpretation = ""
            is_critical = False

            # Inspect critical HDD / SSD health metrics
            if attr_id == 5:  # Reallocated Sectors Count
                is_critical = True
                reallocated_count = raw_val
                if raw_val > 0:
                    status = "BAD" if raw_val > 20 else "CAUTION"
                    interpretation = f"{raw_val} bad sectors reallocated."
                else:
                    interpretation = "0 bad sectors (Pristine condition)"
            elif attr_id == 197:  # 0xC5 Current Pending Sector Count
                is_critical = True
                pending_count = raw_val
                if raw_val > 0:
                    status = "CAUTION"
                    interpretation = f"{raw_val} unstable sectors pending relocation."
                else:
                    interpretation = "0 pending sectors (Stable)"
            elif attr_id == 198:  # 0xC6 Offline Uncorrectable
                is_critical = True
                uncorrectable_count = raw_val
                if raw_val > 0:
                    status = "BAD"
                    interpretation = f"{raw_val} uncorrectable sectors."
                else:
                    interpretation = "0 uncorrectable errors"
            elif attr_id == 187:  # Reported Uncorrectable Errors
                is_critical = True
                reported_uncorr_count = raw_val
                if raw_val > 0:
                    status = "BAD" if raw_val > 10 else "CAUTION"
                    interpretation = f"{raw_val} reported uncorrectable errors."
                else:
                    interpretation = "0 reported uncorrectable errors"
            elif attr_id == 199:  # UDMA CRC Error Count
                if raw_val > 0:
                    status = "CAUTION"
                    interpretation = f"{raw_val} interface CRC errors (check SATA/USB cable)."
            elif attr_id in self.SSD_LIFE_REMAINING_IDS and isinstance(current, int):
                is_critical = True
                if sata_ssd_life is None or current < sata_ssd_life:
                    sata_ssd_life = max(0, min(100, current))
                if current <= max(thresh, 1):
                    status = "BAD"
                    interpretation = f"{current}% SSD life remaining (critical)."
                elif current <= 10:
                    status = "CAUTION"
                    interpretation = f"{current}% SSD life remaining (low)."
                else:
                    interpretation = f"{current}% SSD life remaining"
            elif attr_id == 9:  # Power On Hours
                if power_on_hours is None:
                    power_on_hours = self._extract_poh(raw_val, raw_str)
            elif attr_id == 12:  # Power Cycles
                if power_cycles is None:
                    power_cycles = raw_val
            elif attr_id == 194:  # 0xC2 Temperature
                if temperature is None:
                    t_candidate = raw_val & 0xFF
                    if 0 <= t_candidate <= 120:
                        temperature = t_candidate

            # General ATA normalized threshold check (when smartctl indicates threshold failure)
            when_failed = row.get("when_failed", "")
            if when_failed == "now" or (isinstance(thresh, int) and thresh > 0 and isinstance(current, int) and current <= thresh):
                status = "BAD"
                is_critical = True
                threshold_failures.append(f"{name} (ID {attr_id:02X}: {current} <= {thresh})")
                if not interpretation:
                    interpretation = f"Attribute below failure threshold ({current} <= {thresh})."

            attributes.append({
                "id": attr_id,
                "id_hex": f"{attr_id:02X}",
                "name": name,
                "current": current,
                "worst": worst,
                "threshold": thresh,
                "raw_value": raw_val,
                "raw_hex": f"0x{raw_val & 0xFFFFFFFFFFFF:012X}",
                "raw_formatted": raw_str,
                "is_critical": is_critical,
                "status": status,
                "interpretation": interpretation,
            })

        # Parse NVMe Health Information Log (if NVMe SSD)
        nvme_log = json_data.get("nvme_smart_health_information_log", {}) or {}
        nvme_wear = 0
        nvme_spare = 100
        nvme_spare_thresh = 10
        nvme_media_errors = 0
        nvme_crit_warning = 0

        if nvme_log:
            interface = "NVMe"
            rotation_rate = "Solid State (SSD)"
            if "temperature" in nvme_log and isinstance(nvme_log["temperature"], (int, float)):
                temperature = int(nvme_log["temperature"])
            if "critical_warning" in nvme_log:
                nvme_crit_warning = int(nvme_log["critical_warning"])
            if "percentage_used" in nvme_log:
                nvme_wear = int(nvme_log["percentage_used"])
                attributes.append({
                    "id": 1,
                    "id_hex": "01",
                    "name": "Percentage Used (Wear Level)",
                    "current": max(0, 100 - nvme_wear),
                    "worst": max(0, 100 - nvme_wear),
                    "threshold": 0,
                    "raw_value": nvme_wear,
                    "raw_hex": f"0x{nvme_wear:012X}",
                    "raw_formatted": f"{nvme_wear}%",
                    "is_critical": True,
                    "status": "BAD" if nvme_wear >= 100 else ("CAUTION" if nvme_wear >= 90 else "GOOD"),
                    "interpretation": f"{max(0, 100 - nvme_wear)}% life remaining",
                })
            if "available_spare" in nvme_log:
                nvme_spare = int(nvme_log["available_spare"])
                nvme_spare_thresh = int(nvme_log.get("available_spare_threshold", 10))
                attributes.append({
                    "id": 2,
                    "id_hex": "02",
                    "name": "Available Spare Blocks",
                    "current": nvme_spare,
                    "worst": nvme_spare,
                    "threshold": nvme_spare_thresh,
                    "raw_value": nvme_spare,
                    "raw_hex": f"0x{nvme_spare:012X}",
                    "raw_formatted": f"{nvme_spare}%",
                    "is_critical": True,
                    "status": "BAD" if nvme_spare <= nvme_spare_thresh else ("CAUTION" if nvme_spare <= nvme_spare_thresh + 10 else "GOOD"),
                    "interpretation": "Flash reserve capacity",
                })
            if "media_errors" in nvme_log:
                nvme_media_errors = int(nvme_log["media_errors"])
                uncorrectable_count = nvme_media_errors
                attributes.append({
                    "id": 5,
                    "id_hex": "05",
                    "name": "Media and Data Integrity Errors",
                    "current": 100 if nvme_media_errors == 0 else 0,
                    "worst": 100 if nvme_media_errors == 0 else 0,
                    "threshold": 0,
                    "raw_value": nvme_media_errors,
                    "raw_hex": f"0x{nvme_media_errors:012X}",
                    "raw_formatted": str(nvme_media_errors),
                    "is_critical": True,
                    "status": "BAD" if nvme_media_errors > 0 else "GOOD",
                    "interpretation": "0 media errors" if nvme_media_errors == 0 else f"{nvme_media_errors} media errors",
                })
            if "data_units_read" in nvme_log:
                dur = int(nvme_log["data_units_read"])
                tb_read = (dur * 1000 * 512) / (1000**4)
                attributes.append({
                    "id": 3,
                    "id_hex": "03",
                    "name": "Total Host Reads",
                    "current": 100,
                    "worst": 100,
                    "threshold": 0,
                    "raw_value": dur,
                    "raw_hex": f"0x{dur:012X}",
                    "raw_formatted": f"{tb_read:.2f} TB",
                    "is_critical": False,
                    "status": "GOOD",
                    "interpretation": "Lifetime data read",
                })
            if "data_units_written" in nvme_log:
                duw = int(nvme_log["data_units_written"])
                tb_written = (duw * 1000 * 512) / (1000**4)
                attributes.append({
                    "id": 4,
                    "id_hex": "04",
                    "name": "Total Host Writes (TBW)",
                    "current": 100,
                    "worst": 100,
                    "threshold": 0,
                    "raw_value": duw,
                    "raw_hex": f"0x{duw:012X}",
                    "raw_formatted": f"{tb_written:.2f} TB",
                    "is_critical": False,
                    "status": "GOOD",
                    "interpretation": "Lifetime data written",
                })
            if "power_on_hours" in nvme_log:
                power_on_hours = int(nvme_log["power_on_hours"])
            if "power_cycles" in nvme_log:
                power_cycles = int(nvme_log["power_cycles"])

        # Health Grade Calculation
        reasons: List[str] = []
        if not smart_available:
            health_grade = "UNKNOWN"
            health_score: Optional[int] = None
            reasons.append("S.M.A.R.T. telemetry is unavailable or disabled on this drive.")
        else:
            health_grade = "GOOD"
            if nvme_log:
                health_score = max(0, 100 - nvme_wear)
            elif sata_ssd_life is not None:
                health_score = sata_ssd_life
            else:
                health_score = 100

            smart_passed = json_data.get("smart_status", {}).get("passed", True)
            if smart_passed is False or nvme_crit_warning > 0:
                health_grade = "BAD"
                health_score = min(health_score, 20)
                reasons.append("Critical: S.M.A.R.T. overall health check failed!")

            if threshold_failures:
                health_grade = "BAD"
                health_score = min(health_score, 25)
                reasons.append("Threshold failure: " + ", ".join(threshold_failures))

            if nvme_log:
                if nvme_wear >= 100:
                    health_grade = "BAD"
                    health_score = min(health_score, 10)
                    reasons.append(f"NVMe wear level reached {nvme_wear}%.")
                elif nvme_wear >= 90 and health_grade != "BAD":
                    health_grade = "CAUTION"
                    reasons.append(f"NVMe wear level is high ({nvme_wear}%).")

                if nvme_spare <= nvme_spare_thresh:
                    health_grade = "BAD"
                    health_score = min(health_score, 25)
                    reasons.append(f"Available spare ({nvme_spare}%) below threshold ({nvme_spare_thresh}%).")
            elif sata_ssd_life is not None:
                if sata_ssd_life <= 1:
                    health_grade = "BAD"
                    health_score = min(health_score, 10)
                    reasons.append(f"SATA SSD remaining life critically low ({sata_ssd_life}%).")
                elif sata_ssd_life <= 10 and health_grade != "BAD":
                    health_grade = "CAUTION"
                    reasons.append(f"SATA SSD remaining life is low ({sata_ssd_life}%).")

            if reallocated_count > 0:
                if reallocated_count > 20:
                    health_grade = "BAD"
                    health_score = min(health_score, 40)
                    reasons.append(f"Critical: {reallocated_count} Reallocated Sectors detected.")
                else:
                    if health_grade != "BAD":
                        health_grade = "CAUTION"
                    health_score = min(health_score, 75)
                    reasons.append(f"Warning: {reallocated_count} Reallocated Sectors detected.")

            if pending_count > 0:
                if health_grade != "BAD":
                    health_grade = "CAUTION"
                health_score = min(health_score, 70)
                reasons.append(f"{pending_count} Unstable Pending Sectors.")

            if uncorrectable_count > 0:
                health_grade = "BAD"
                health_score = min(health_score, 35)
                reasons.append(f"{uncorrectable_count} Uncorrectable / Media Errors.")

            if reported_uncorr_count > 0:
                if reported_uncorr_count > 10:
                    health_grade = "BAD"
                    health_score = min(health_score, 40)
                else:
                    if health_grade != "BAD":
                        health_grade = "CAUTION"
                    health_score = min(health_score, 80)
                reasons.append(f"{reported_uncorr_count} Reported Uncorrectable Errors (ID 187).")

            if not reasons:
                reasons.append("All S.M.A.R.T. health parameters verified optimal. 0 bad sectors.")

        return {
            "device": device_path,
            "smart_available": smart_available,
            "model": model,
            "serial": serial,
            "firmware": firmware,
            "capacity_bytes": capacity_bytes,
            "interface": interface,
            "rotation_rate": rotation_rate,
            "temperature": temperature,
            "power_on_hours": power_on_hours,
            "power_cycles": power_cycles,
            "reallocated_sectors": reallocated_count if smart_available else None,
            "pending_sectors": pending_count if smart_available else None,
            "uncorrectable_sectors": uncorrectable_count if smart_available else None,
            "health_grade": health_grade,
            "health_score": health_score,
            "health_reasons": reasons,
            "smart_attributes": attributes,
        }

    @staticmethod
    def _extract_poh(raw_val: int, raw_str: str) -> int:
        """Extracts power-on hours safely even when vendor raw values pack extra bytes."""
        if raw_val > 2_000_000 and raw_str:
            m = re.match(r"^\s*(\d+)", raw_str)
            if m:
                return int(m.group(1))
            return raw_val & 0xFFFF
        return raw_val

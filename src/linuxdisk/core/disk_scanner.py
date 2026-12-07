from concurrent.futures import ThreadPoolExecutor
import glob
import json
import os
import re
import subprocess
from typing import Any, Dict, List, Optional

from .smart_engine import SmartEngine


class DiskScanner:
    """Discovers and inspects physical storage disks and mounted filesystems on Linux."""

    def __init__(self):
        self.smart_engine = SmartEngine()

    def scan_disks(self) -> List[Dict[str, Any]]:
        lsblk_disks = self._get_lsblk_disks()

        if lsblk_disks:
            paths = [
                item.get("path") or f"/dev/{item.get('name')}"
                for item in lsblk_disks
            ]
            smart_results = self._query_smart_parallel([p for p in paths if p])

            disks: List[Dict[str, Any]] = []
            for item in lsblk_disks:
                path = item.get("path") or f"/dev/{item.get('name')}"
                if not path:
                    continue

                smart_info = smart_results.get(path)
                smart_error = self.smart_engine.get_last_error(path)

                # Capacity
                size_bytes = item.get("size") or 0
                if smart_info and smart_info.get("capacity_bytes"):
                    size_bytes = smart_info["capacity_bytes"]

                # Model
                model = item.get("model") or "Storage Disk"
                if smart_info and smart_info.get("model") and smart_info["model"] != "Unknown Drive":
                    model = smart_info["model"]

                # Serial
                serial = item.get("serial") or "Unknown"
                if smart_info and smart_info.get("serial") and smart_info["serial"] != "Unknown":
                    serial = smart_info["serial"]

                # Rotation / Type (never assume 7200 RPM when unknown)
                is_rotational = item.get("rota")
                if smart_info and smart_info.get("rotation_rate"):
                    rotation = smart_info["rotation_rate"]
                elif is_rotational is False or "nvme" in path.lower():
                    rotation = "Solid State (SSD)"
                elif is_rotational is True:
                    rotation = "HDD (RPM Unknown)"
                else:
                    rotation = "Unknown"

                # Transport
                tran = item.get("tran") or ("nvme" if "nvme" in path.lower() else "sata/usb")

                # Mountpoints
                mounts = self._collect_mountpoints(item)

                disks.append({
                    "path": path,
                    "name": item.get("name", os.path.basename(path)),
                    "model": model.strip(),
                    "serial": serial.strip(),
                    "size_bytes": size_bytes,
                    "size_formatted": self.format_bytes(size_bytes),
                    "rotation": rotation,
                    "transport": tran.upper(),
                    "mounts": mounts,
                    "smart": smart_info,
                    "smart_error": smart_error,
                })
            return disks

        # Fallback via /sys/block
        return self._fallback_sysfs_scan()

    def _query_smart_parallel(self, paths: List[str]) -> Dict[str, Optional[Dict[str, Any]]]:
        if not paths:
            return {}
        if len(paths) == 1:
            return {paths[0]: self.smart_engine.get_smart_data(paths[0])}

        results: Dict[str, Optional[Dict[str, Any]]] = {}
        max_workers = min(len(paths), 6)
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            future_map = {pool.submit(self.smart_engine.get_smart_data, p): p for p in paths}
            for fut, path in future_map.items():
                try:
                    results[path] = fut.result()
                except Exception:
                    results[path] = None
        return results

    def _get_lsblk_disks(self) -> List[Dict[str, Any]]:
        try:
            cmd = ["lsblk", "-J", "-b", "-o", "NAME,PATH,MODEL,SERIAL,SIZE,ROTA,TYPE,TRAN,MOUNTPOINTS"]
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
            if res.returncode == 0 and res.stdout:
                data = json.loads(res.stdout)
                devices = data.get("blockdevices", [])
                # Only keep real physical disks (type == "disk")
                return [
                    d for d in devices
                    if d.get("type") == "disk"
                    and not d.get("name", "").startswith(("loop", "zram", "ram", "sr", "fd"))
                ]
        except Exception:
            pass
        return []

    def _collect_mountpoints(self, device_node: Dict[str, Any]) -> List[str]:
        mounts: List[str] = []

        def _walk(node: Dict[str, Any]):
            raw_mounts = node.get("mountpoints") or [node.get("mountpoint")]
            for m in raw_mounts:
                if m and isinstance(m, str) and not m.startswith("[") and m not in mounts:
                    mounts.append(m)
            for child in node.get("children", []) or []:
                if isinstance(child, dict):
                    _walk(child)

        _walk(device_node)
        return mounts

    @staticmethod
    def _is_device_or_partition(mount_dev: str, disk_path: str) -> bool:
        """Checks if mount_dev is disk_path itself or one of its partitions without prefix collisions."""
        if mount_dev == disk_path:
            return True
        if not mount_dev.startswith(disk_path):
            return False
        suffix = mount_dev[len(disk_path):]
        # nvme0n1p1, mmcblk0p1 -> p + digits; sda1, vda2 -> digits only (not sdaa!)
        if disk_path[-1].isdigit():
            return bool(re.fullmatch(r"p\d+", suffix))
        return bool(re.fullmatch(r"\d+", suffix))

    def _fallback_sysfs_scan(self) -> List[Dict[str, Any]]:
        proc_mounts: Dict[str, List[str]] = {}
        try:
            with open("/proc/mounts", "r") as f:
                for line in f:
                    parts = line.split()
                    if len(parts) >= 2 and parts[0].startswith("/dev/"):
                        proc_mounts.setdefault(parts[0], []).append(parts[1])
        except Exception:
            pass

        sys_paths = sorted(
            glob.glob("/sys/block/sd*")
            + glob.glob("/sys/block/nvme*n*")
            + glob.glob("/sys/block/mmcblk*")
            + glob.glob("/sys/block/vd*")
        )
        dev_paths = [f"/dev/{os.path.basename(sp)}" for sp in sys_paths]
        smart_results = self._query_smart_parallel(dev_paths)

        disks: List[Dict[str, Any]] = []
        for sys_path, dev_path in zip(sys_paths, dev_paths):
            name = os.path.basename(sys_path)
            smart_info = smart_results.get(dev_path)
            smart_error = self.smart_engine.get_last_error(dev_path)

            size_bytes = 0
            size_file = os.path.join(sys_path, "size")
            if os.path.exists(size_file):
                try:
                    with open(size_file, "r") as f:
                        sectors = int(f.read().strip() or 0)
                        size_bytes = sectors * 512
                except Exception:
                    pass

            is_rotational: Optional[bool] = None
            rota_file = os.path.join(sys_path, "queue", "rotational")
            if os.path.exists(rota_file):
                try:
                    with open(rota_file, "r") as f:
                        is_rotational = f.read().strip() == "1"
                except Exception:
                    pass

            if smart_info and smart_info.get("rotation_rate"):
                rotation = smart_info["rotation_rate"]
            elif is_rotational is False or "nvme" in name or "mmcblk" in name:
                rotation = "Solid State (SSD)"
            elif is_rotational is True:
                rotation = "HDD (RPM Unknown)"
            else:
                rotation = "Unknown"

            mounts: List[str] = []
            for mdev, mpaths in proc_mounts.items():
                if self._is_device_or_partition(mdev, dev_path):
                    for mp in mpaths:
                        if mp not in mounts:
                            mounts.append(mp)

            disks.append({
                "path": dev_path,
                "name": name,
                "model": (smart_info.get("model") if smart_info else None) or "Disk",
                "serial": (smart_info.get("serial") if smart_info else None) or "Unknown",
                "size_bytes": size_bytes,
                "size_formatted": self.format_bytes(size_bytes),
                "rotation": rotation,
                "transport": "NVME" if "nvme" in name else ("MMC" if "mmcblk" in name else "SATA/USB"),
                "mounts": mounts,
                "smart": smart_info,
                "smart_error": smart_error,
            })
        return disks

    @staticmethod
    def resolve_path_backing_info(target_path: str) -> Dict[str, Optional[str]]:
        """
        Determines the filesystem type, mount source, and underlying physical disk
        for a given directory path (e.g. to prevent accidentally benchmarking tmpfs or OS SSD).
        """
        result: Dict[str, Optional[str]] = {
            "fstype": None,
            "source": None,
            "disk_path": None,
        }
        try:
            real_path = os.path.realpath(target_path)
            # Use findmnt if available (part of util-linux alongside lsblk)
            res = subprocess.run(
                ["findmnt", "-n", "-o", "SOURCE,FSTYPE", "--target", real_path],
                capture_output=True,
                text=True,
                timeout=3,
            )
            if res.returncode == 0 and res.stdout.strip():
                parts = res.stdout.strip().split(None, 1)
                source = parts[0]
                fstype = parts[1] if len(parts) > 1 else None
                result["source"] = source
                result["fstype"] = fstype

                # Strip btrfs subvolume suffix like /dev/nvme0n1p2[/@home]
                dev_source = source.split("[", 1)[0]
                if dev_source.startswith("/dev/"):
                    pk = subprocess.run(
                        ["lsblk", "-n", "-o", "PKNAME", dev_source],
                        capture_output=True,
                        text=True,
                        timeout=3,
                    )
                    if pk.returncode == 0 and pk.stdout.strip():
                        # Handle stacked devices (e.g. LVM/dm-crypt) by walking up if needed
                        parent_name = pk.stdout.strip().splitlines()[0].strip()
                        if parent_name:
                            result["disk_path"] = f"/dev/{parent_name}"
                    else:
                        result["disk_path"] = dev_source
        except Exception:
            pass
        return result

    @staticmethod
    def format_bytes(bytes_val: int) -> str:
        if not bytes_val:
            return "0 Bytes"
        tb = bytes_val / (1000**4)
        gb = bytes_val / (1000**3)
        mb = bytes_val / (1000**2)
        if tb >= 1.0:
            return f"{tb:.1f} TB"
        elif gb >= 1.0:
            return f"{gb:.1f} GB"
        elif mb >= 1.0:
            return f"{mb:.1f} MB"
        return f"{bytes_val} B"

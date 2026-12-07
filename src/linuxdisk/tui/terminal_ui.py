import os
import sys
from typing import Any, Dict, List

from .. import __version__
from ..core.benchmark_engine import BenchmarkEngine
from ..core.disk_scanner import DiskScanner
from ..core.exporter import ListingExporter


class TerminalUI:
    """Interactive, colorized terminal UI for LinuxDisk (works over SSH and headless servers)."""

    # ANSI Colors
    C_RESET = "\033[0m"
    C_BOLD = "\033[1m"
    C_DIM = "\033[2m"
    C_GREEN = "\033[92m"
    C_YELLOW = "\033[93m"
    C_RED = "\033[91m"
    C_BLUE = "\033[94m"
    C_CYAN = "\033[96m"
    C_WHITE = "\033[97m"
    C_BG_BLUE = "\033[44m"

    def __init__(self):
        self.scanner = DiskScanner()
        self.bench_engine = BenchmarkEngine()
        self.benchmark_results_by_disk: Dict[str, Dict[str, Any]] = {}

    def run(self):
        disks = self.scanner.scan_disks()
        try:
            while True:
                self._clear_screen()
                self._print_header()

                if not disks:
                    print(f"\n{self.C_RED}No physical disks detected.{self.C_RESET}")
                    print("Make sure you run with appropriate disk permissions (sudo).")
                    input("\nPress Enter to exit...")
                    return

                print(f"\n{self.C_BOLD}Available Disks:{self.C_RESET}")
                for idx, d in enumerate(disks):
                    smart = d.get("smart") or {}
                    smart_ok = bool(smart.get("smart_available"))
                    grade = smart.get("health_grade", "UNKNOWN") if smart_ok else "UNKNOWN"
                    grade_color = self._grade_color(grade)
                    print(
                        f"  [{self.C_CYAN}{idx + 1}{self.C_RESET}] {self.C_BOLD}{d['model']}{self.C_RESET} "
                        f"({d['size_formatted']}) - {d['path']} [{grade_color}{grade}{self.C_RESET}]"
                    )

                print(f"\n  [{self.C_CYAN}r{self.C_RESET}] Rescan Disks")
                print(f"  [{self.C_RED}q{self.C_RESET}] Quit")
                choice = input(f"\n{self.C_BOLD}Select a disk (1-{len(disks)}), r, or q: {self.C_RESET}").strip().lower()

                if choice == "q":
                    break
                if choice == "r":
                    print("\nScanning disks...")
                    disks = self.scanner.scan_disks()
                    continue

                if choice.isdigit() and 1 <= int(choice) <= len(disks):
                    self._show_disk_menu(disks[int(choice) - 1])
        except (KeyboardInterrupt, EOFError):
            print(f"\n{self.C_DIM}Exiting LinuxDisk.{self.C_RESET}")

    def _grade_color(self, grade: str) -> str:
        if grade == "GOOD":
            return self.C_GREEN
        if grade == "BAD":
            return self.C_RED
        if grade == "CAUTION":
            return self.C_YELLOW
        return self.C_DIM

    def _show_disk_menu(self, disk: Dict[str, Any]):
        disk_path = disk["path"]
        while True:
            self._clear_screen()
            self._print_header()
            smart = disk.get("smart") or {}
            smart_ok = bool(smart.get("smart_available"))

            grade = smart.get("health_grade", "UNKNOWN") if smart_ok else "UNKNOWN"
            score = smart.get("health_score") if smart_ok else None
            grade_color = self._grade_color(grade)
            health_str = f"{grade} {score}%" if score is not None else grade

            temp = smart.get("temperature")
            poh = smart.get("power_on_hours")
            temp_str = f"{temp} °C" if temp is not None else "-- °C"
            poh_str = f"{poh} hrs" if poh is not None else "--"

            print(f"{self.C_BOLD}Selected Drive:{self.C_RESET} {self.C_CYAN}{disk.get('model')}{self.C_RESET} ({disk_path})")
            print(f"Serial: {disk.get('serial', 'N/A')} | Size: {disk['size_formatted']} | Speed: {disk['rotation']}")
            print(f"Health: [{grade_color}{self.C_BOLD}{health_str}{self.C_RESET}] | Temp: {temp_str} | Power-On: {poh_str}")

            if smart_ok:
                realloc = smart.get("reallocated_sectors", 0)
                pending = smart.get("pending_sectors", 0)
                uncorr = smart.get("uncorrectable_sectors", 0)
                print(
                    f"Bad Sectors (05): {self.C_GREEN if realloc == 0 else self.C_RED}{realloc}{self.C_RESET} | "
                    f"Pending (C5): {self.C_GREEN if pending == 0 else self.C_YELLOW}{pending}{self.C_RESET} | "
                    f"Uncorrectable (C6): {self.C_GREEN if uncorr == 0 else self.C_RED}{uncorr}{self.C_RESET}"
                )
            else:
                err = disk.get("smart_error") or "Run with sudo to read S.M.A.R.T. health."
                print(f"{self.C_YELLOW}S.M.A.R.T. unavailable: {err}{self.C_RESET}")

            print(f"\n{self.C_BOLD}Actions:{self.C_RESET}")
            print(f"  [{self.C_CYAN}1{self.C_RESET}] View Full S.M.A.R.T. Attributes Table")
            print(f"  [{self.C_CYAN}2{self.C_RESET}] Run Speed Benchmark (CrystalDiskMark tests)")
            print(f"  [{self.C_CYAN}3{self.C_RESET}] Generate Marketplace Proof Certificate (Markdown)")
            print(f"  [{self.C_CYAN}4{self.C_RESET}] Back to Disks List")

            act = input(f"\n{self.C_BOLD}Choose action (1-4): {self.C_RESET}").strip()

            if act == "1":
                self._show_smart_table(smart)
            elif act == "2":
                self._run_tui_benchmark(disk)
            elif act == "3":
                bench = self.benchmark_results_by_disk.get(disk_path, {})
                print("\n" + ListingExporter.generate_markdown(disk, bench))
                input("\nPress Enter to continue...")
            elif act == "4":
                break

    def _run_tui_benchmark(self, disk: Dict[str, Any]):
        disk_path = disk["path"]
        mounts = sorted(disk.get("mounts", []), key=lambda m: (1 if m.startswith("/boot") else 0))
        writable_mounts = [m for m in mounts if os.path.exists(m) and os.access(m, os.W_OK)]
        default_target = writable_mounts[0] if writable_mounts else ""

        if default_target:
            prompt = f"\nTarget directory [{default_target}]: "
        else:
            print(f"\n{self.C_YELLOW}Warning: No writable mounted partition detected for {disk_path}.{self.C_RESET}")
            prompt = "Enter target directory (or leave blank to cancel): "

        target = input(prompt).strip() or default_target
        if not target:
            return

        backing = DiskScanner.resolve_path_backing_info(target)
        backing_disk = backing.get("disk_path")
        fstype = backing.get("fstype")
        if fstype in ("tmpfs", "ramfs"):
            confirm = input(
                f"{self.C_YELLOW}Warning: '{target}' is on {fstype} (RAM), not {disk_path}. Continue? (y/N): {self.C_RESET}"
            ).strip().lower()
            if confirm != "y":
                return
        elif backing_disk and backing_disk != disk_path:
            confirm = input(
                f"{self.C_YELLOW}Warning: '{target}' is on {backing_disk}, not {disk_path}. Continue? (y/N): {self.C_RESET}"
            ).strip().lower()
            if confirm != "y":
                return

        size_input = input("Test size in MB (64/128/256/512) [256]: ").strip() or "256"
        try:
            size_mb = int(size_input)
        except ValueError:
            size_mb = 256

        print(f"\n{self.C_BOLD}Running benchmark on {target} ({size_mb} MB)... Press Ctrl+C to cancel.{self.C_RESET}")

        def on_prog(msg, prog, _res):
            pct = int(prog * 100)
            sys.stdout.write(f"\r  [{pct:3d}%] {msg:<55}")
            sys.stdout.flush()

        try:
            res = self.bench_engine.run_benchmark(
                target,
                size_mb,
                on_prog,
                expected_disk_path=disk_path,
            )
            if res:
                self.benchmark_results_by_disk[disk_path] = res
            print("\n\n" + ListingExporter.generate_markdown(disk, self.benchmark_results_by_disk.get(disk_path, {})))
        except KeyboardInterrupt:
            self.bench_engine.stop()
            print(f"\n\n{self.C_YELLOW}Benchmark cancelled by user.{self.C_RESET}")

        input("\nPress Enter to continue...")

    def _show_smart_table(self, smart: Dict[str, Any]):
        hex_mode = False
        while True:
            self._clear_screen()
            mode_label = "Hex" if hex_mode else "Dec"
            print(f"{self.C_BOLD}=== S.M.A.R.T. ATTRIBUTES TABLE (Raw: {mode_label}) ==={self.C_RESET}\n")
            attrs = smart.get("smart_attributes", [])
            if not attrs:
                print("No S.M.A.R.T. table returned for this drive.")
            else:
                print(f"{'ID':<6} {'Attribute Name':<32} {'Cur':<6} {'Wor':<6} {'Thr':<6} {'Raw Value':<18} {'Status'}")
                print("-" * 84)
                for a in attrs:
                    status_color = self._grade_color(a["status"])
                    raw_val = a.get("raw_hex") if hex_mode else a.get("raw_formatted", "")
                    name = a["name"][:31]
                    print(
                        f"{a['id_hex']:<6} {name:<32} {str(a['current']):<6} {str(a['worst']):<6} "
                        f"{str(a['threshold']):<6} {str(raw_val):<18} {status_color}{a['status']}{self.C_RESET}"
                    )

            cmd = input("\nPress [h] to toggle Hex/Dec or [Enter] to return: ").strip().lower()
            if cmd == "h":
                hex_mode = not hex_mode
            else:
                break

    def _clear_screen(self):
        sys.stdout.write("\033[2J\033[H")
        sys.stdout.flush()

    def _print_header(self):
        print(
            f"{self.C_BG_BLUE}{self.C_WHITE}{self.C_BOLD}"
            f"   💾 LinuxDisk v{__version__} — CrystalDisk Unified Suite for Ubuntu / Linux   "
            f"{self.C_RESET}\n"
        )

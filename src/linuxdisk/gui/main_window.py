import os
import pwd
import shutil
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Any, Dict, List, Optional, Tuple

from .. import __version__
from ..core.benchmark_engine import BenchmarkEngine
from ..core.disk_scanner import DiskScanner
from ..core.exporter import ListingExporter


class LinuxDiskGUI:
    """Modern Dark-Themed CrystalDisk GUI for Ubuntu / Linux Desktop."""

    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title(f"LinuxDisk v{__version__} — CrystalDisk Suite for Linux")
        self.root.geometry("1020x740")
        self.root.minsize(900, 620)
        self.root.configure(bg="#1e1e24")

        self.scanner = DiskScanner()
        self.bench_engine = BenchmarkEngine()
        self.disks: List[Dict[str, Any]] = []
        self.selected_disk: Optional[Dict[str, Any]] = None
        self.benchmark_results_by_disk: Dict[str, Dict[str, Any]] = {}
        self.is_benchmarking = False
        self.active_bench_disk_path: Optional[str] = None
        self.raw_hex_mode = False
        self.user_home, self.caller_uid, self.caller_gid = self._resolve_caller_identity()

        self._setup_styles()
        self._build_layout()
        self.refresh_disks()

    @staticmethod
    def _resolve_caller_identity() -> Tuple[str, Optional[int], Optional[int]]:
        caller = os.environ.get("SUDO_USER")
        if not caller and os.environ.get("PKEXEC_UID"):
            try:
                pw = pwd.getpwuid(int(os.environ["PKEXEC_UID"]))
                return pw.pw_dir, pw.pw_uid, pw.pw_gid
            except Exception:
                pass
        if caller:
            try:
                pw = pwd.getpwnam(caller)
                return pw.pw_dir, pw.pw_uid, pw.pw_gid
            except Exception:
                pass
        return os.path.expanduser("~"), None, None

    def _setup_styles(self):
        style = ttk.Style()
        style.theme_use("clam")

        # Dark theme palette
        self.bg_dark = "#18181c"
        self.bg_card = "#24242c"
        self.bg_highlight = "#2e2e38"
        self.fg_primary = "#ffffff"
        self.fg_secondary = "#a0a0b0"
        self.accent_blue = "#3b82f6"
        self.accent_green = "#10b981"
        self.accent_teal = "#14b8a6"
        self.accent_yellow = "#eab308"
        self.accent_red = "#ef4444"

        style.configure("TFrame", background=self.bg_dark)
        style.configure("Card.TFrame", background=self.bg_card, relief="flat")
        style.configure("TNotebook", background=self.bg_dark, borderwidth=0)
        style.configure(
            "TNotebook.Tab",
            background=self.bg_card,
            foreground=self.fg_secondary,
            padding=[16, 8],
            font=("Helvetica", 11, "bold"),
        )
        style.map(
            "TNotebook.Tab",
            background=[("selected", self.accent_blue)],
            foreground=[("selected", "#ffffff")],
        )

        style.configure(
            "Treeview",
            background=self.bg_card,
            foreground=self.fg_primary,
            fieldbackground=self.bg_card,
            rowheight=24,
            font=("Helvetica", 10),
        )
        style.configure(
            "Treeview.Heading",
            background=self.bg_highlight,
            foreground=self.fg_primary,
            font=("Helvetica", 10, "bold"),
        )
        style.map(
            "Treeview",
            background=[("selected", self.accent_blue)],
            foreground=[("selected", "#ffffff")],
        )

    def _build_layout(self):
        # Top Header Bar
        header = tk.Frame(self.root, bg=self.bg_dark, height=45)
        header.pack(fill="x", padx=16, pady=8)

        lbl_title = tk.Label(
            header, text="💾 LinuxDisk", font=("Helvetica", 16, "bold"), fg=self.fg_primary, bg=self.bg_dark
        )
        lbl_title.pack(side="left")

        lbl_ver = tk.Label(
            header,
            text=f"v{__version__}",
            font=("Helvetica", 9, "bold"),
            fg=self.fg_secondary,
            bg=self.bg_card,
            padx=6,
            pady=2,
        )
        lbl_ver.pack(side="left", padx=(8, 0), pady=4)

        is_root = os.geteuid() == 0 if hasattr(os, "geteuid") else False
        perm_text = "🔒 Sudo Mode (Full Access)" if is_root else "⚠️ Standard User (Run with sudo for full S.M.A.R.T.)"
        perm_color = self.accent_green if is_root else self.accent_yellow
        lbl_perm = tk.Label(header, text=perm_text, font=("Helvetica", 9, "bold"), fg=perm_color, bg=self.bg_dark)
        lbl_perm.pack(side="left", padx=12, pady=4)

        self.btn_rescan = tk.Button(
            header,
            text="🔄 Rescan Disks",
            command=self.refresh_disks,
            bg=self.bg_card,
            fg=self.fg_primary,
            relief="flat",
            padx=10,
            pady=4,
            cursor="hand2",
        )
        self.btn_rescan.pack(side="right")

        # Main Body Splitter (Sidebar + Detail)
        body = tk.Frame(self.root, bg=self.bg_dark)
        body.pack(fill="both", expand=True, padx=16, pady=(0, 16))

        # Left Sidebar (Disks List)
        sidebar = tk.Frame(body, bg=self.bg_card, width=250)
        sidebar.pack(side="left", fill="y", padx=(0, 12))
        sidebar.pack_propagate(False)

        lbl_disks = tk.Label(
            sidebar, text="PHYSICAL DISKS", font=("Helvetica", 9, "bold"), fg=self.fg_secondary, bg=self.bg_card
        )
        lbl_disks.pack(anchor="w", padx=12, pady=(12, 6))

        self.disk_listbox = tk.Listbox(
            sidebar,
            bg=self.bg_card,
            fg=self.fg_primary,
            selectbackground=self.accent_blue,
            selectforeground="#ffffff",
            borderwidth=0,
            highlightthickness=0,
            font=("Helvetica", 10),
        )
        self.disk_listbox.pack(fill="both", expand=True, padx=8, pady=4)
        self.disk_listbox.bind("<<ListboxSelect>>", self._on_disk_selected)

        # Right Detail Notebook (Tabs)
        self.notebook = ttk.Notebook(body)
        self.notebook.pack(side="right", fill="both", expand=True)

        self.tab_health = tk.Frame(self.notebook, bg=self.bg_dark)
        self.tab_bench = tk.Frame(self.notebook, bg=self.bg_dark)
        self.tab_proof = tk.Frame(self.notebook, bg=self.bg_dark)

        self.notebook.add(self.tab_health, text="🩺 Health & S.M.A.R.T.")
        self.notebook.add(self.tab_bench, text="⚡ Speed Benchmark")
        self.notebook.add(self.tab_proof, text="📦 Selling Proof")

        self._build_health_tab()
        self._build_benchmark_tab()
        self._build_proof_tab()

    def _build_health_tab(self):
        # Top Diagnostic Card
        top_card = tk.Frame(self.tab_health, bg=self.bg_card, padx=16, pady=16)
        top_card.pack(fill="x", padx=8, pady=8)

        # Health Shield Badge
        self.lbl_health_badge = tk.Label(
            top_card,
            text="SCANNING\n--",
            font=("Helvetica", 14, "bold"),
            fg=self.fg_secondary,
            bg=self.bg_highlight,
            padx=16,
            pady=12,
            width=10,
        )
        self.lbl_health_badge.pack(side="left", padx=(0, 16))

        # Drive Info Grid
        info_frame = tk.Frame(top_card, bg=self.bg_card)
        info_frame.pack(side="left", fill="both", expand=True)

        self.lbl_model = tk.Label(
            info_frame, text="Scanning drives...", font=("Helvetica", 14, "bold"), fg=self.fg_primary, bg=self.bg_card
        )
        self.lbl_model.pack(anchor="w")

        self.lbl_specs = tk.Label(
            info_frame,
            text="Capacity: -- | Interface: -- | Speed: --",
            font=("Helvetica", 10),
            fg=self.fg_secondary,
            bg=self.bg_card,
        )
        self.lbl_specs.pack(anchor="w", pady=(2, 6))

        self.lbl_runtime = tk.Label(
            info_frame,
            text="Power-On Hours: -- | Power Cycles: -- | Temp: --",
            font=("Helvetica", 10, "bold"),
            fg=self.fg_primary,
            bg=self.bg_card,
        )
        self.lbl_runtime.pack(anchor="w")

        self.lbl_smart_note = tk.Label(
            info_frame, text="", font=("Helvetica", 9), fg=self.accent_yellow, bg=self.bg_card
        )
        self.lbl_smart_note.pack(anchor="w", pady=(4, 0))

        # Critical HDD Health Indicators (ID 05, C5, C6)
        crit_frame = tk.Frame(self.tab_health, bg=self.bg_dark)
        crit_frame.pack(fill="x", padx=8, pady=4)

        self.card_realloc = self._create_crit_card(crit_frame, "Reallocated Bad Sectors (05)", "--")
        self.card_pending = self._create_crit_card(crit_frame, "Pending Sectors (C5)", "--")
        self.card_uncorr = self._create_crit_card(crit_frame, "Uncorrectable Errors (C6)", "--")

        # S.M.A.R.T. Table Toolbar (Search, Filter, Hex/Dec Toggle)
        table_hdr = tk.Frame(self.tab_health, bg=self.bg_dark)
        table_hdr.pack(fill="x", padx=8, pady=(8, 4))

        lbl_table = tk.Label(
            table_hdr,
            text="S.M.A.R.T. ATTRIBUTES",
            font=("Helvetica", 9, "bold"),
            fg=self.fg_secondary,
            bg=self.bg_dark,
        )
        lbl_table.pack(side="left")

        self.btn_hex_toggle = tk.Button(
            table_hdr,
            text="Raw: Dec",
            font=("Helvetica", 9),
            bg=self.bg_card,
            fg=self.fg_primary,
            relief="flat",
            padx=8,
            pady=2,
            cursor="hand2",
            command=self._toggle_raw_format,
        )
        self.btn_hex_toggle.pack(side="right", padx=(6, 0))

        self.smart_filter_var = tk.StringVar(value="All")
        cmb_filter = ttk.Combobox(
            table_hdr,
            textvariable=self.smart_filter_var,
            values=["All", "Critical", "Warnings/Errors"],
            width=14,
            state="readonly",
        )
        cmb_filter.pack(side="right", padx=(6, 0))
        cmb_filter.bind("<<ComboboxSelected>>", lambda _e: self._populate_smart_table())

        self.smart_search_var = tk.StringVar()
        self.smart_search_var.trace_add("write", lambda *_args: self._populate_smart_table())
        ent_search = tk.Entry(
            table_hdr,
            textvariable=self.smart_search_var,
            bg=self.bg_card,
            fg=self.fg_primary,
            insertbackground="#ffffff",
            relief="flat",
            width=20,
            font=("Helvetica", 9),
        )
        ent_search.pack(side="right", padx=(6, 0))

        tk.Label(table_hdr, text="Search:", font=("Helvetica", 9), fg=self.fg_secondary, bg=self.bg_dark).pack(
            side="right"
        )

        # S.M.A.R.T. Attribute Table with Scrollbar
        tree_container = tk.Frame(self.tab_health, bg=self.bg_dark)
        tree_container.pack(fill="both", expand=True, padx=8, pady=4)

        columns = ("id", "name", "current", "worst", "thresh", "raw", "status")
        self.tree_smart = ttk.Treeview(tree_container, columns=columns, show="headings", height=10)
        self.tree_smart.heading("id", text="ID")
        self.tree_smart.heading("name", text="Attribute Name")
        self.tree_smart.heading("current", text="Current")
        self.tree_smart.heading("worst", text="Worst")
        self.tree_smart.heading("thresh", text="Threshold")
        self.tree_smart.heading("raw", text="Raw Value")
        self.tree_smart.heading("status", text="Status")

        self.tree_smart.column("id", width=45, anchor="center")
        self.tree_smart.column("name", width=230)
        self.tree_smart.column("current", width=65, anchor="center")
        self.tree_smart.column("worst", width=65, anchor="center")
        self.tree_smart.column("thresh", width=70, anchor="center")
        self.tree_smart.column("raw", width=135, anchor="center")
        self.tree_smart.column("status", width=80, anchor="center")

        self.tree_smart.tag_configure("GOOD", foreground=self.fg_primary)
        self.tree_smart.tag_configure("CAUTION", foreground=self.accent_yellow)
        self.tree_smart.tag_configure("BAD", foreground=self.accent_red)

        smart_scroll = ttk.Scrollbar(tree_container, orient="vertical", command=self.tree_smart.yview)
        self.tree_smart.configure(yscrollcommand=smart_scroll.set)

        self.tree_smart.pack(side="left", fill="both", expand=True)
        smart_scroll.pack(side="right", fill="y")

    def _create_crit_card(self, parent: tk.Frame, title: str, default_text: str) -> tk.Label:
        box = tk.Frame(parent, bg=self.bg_card, padx=12, pady=8)
        box.pack(side="left", fill="x", expand=True, padx=4)

        t_lbl = tk.Label(box, text=title, font=("Helvetica", 9), fg=self.fg_secondary, bg=self.bg_card)
        t_lbl.pack(anchor="w")

        v_lbl = tk.Label(box, text=default_text, font=("Helvetica", 11, "bold"), fg=self.fg_secondary, bg=self.bg_card)
        v_lbl.pack(anchor="w", pady=(2, 0))
        return v_lbl

    def _build_benchmark_tab(self):
        ctrl_bar = tk.Frame(self.tab_bench, bg=self.bg_card, padx=12, pady=10)
        ctrl_bar.pack(fill="x", padx=8, pady=8)

        self.btn_run_bench = tk.Button(
            ctrl_bar,
            text="▶ ALL",
            font=("Helvetica", 11, "bold"),
            bg=self.accent_teal,
            fg="#ffffff",
            padx=16,
            pady=4,
            relief="flat",
            cursor="hand2",
            command=self._toggle_benchmark,
        )
        self.btn_run_bench.pack(side="left", padx=(0, 16))

        tk.Label(ctrl_bar, text="Size (MB):", font=("Helvetica", 10), fg=self.fg_secondary, bg=self.bg_card).pack(
            side="left"
        )
        self.bench_size_var = tk.StringVar(value="256")
        cmb_size = ttk.Combobox(
            ctrl_bar, textvariable=self.bench_size_var, values=["64", "128", "256", "512"], width=5, state="readonly"
        )
        cmb_size.pack(side="left", padx=(4, 12))

        tk.Label(ctrl_bar, text="Target:", font=("Helvetica", 10), fg=self.fg_secondary, bg=self.bg_card).pack(
            side="left"
        )
        self.target_dir_var = tk.StringVar(value="")
        self.cmb_target = ttk.Combobox(ctrl_bar, textvariable=self.target_dir_var, values=[], width=22)
        self.cmb_target.pack(side="left", padx=(4, 4))

        btn_browse = tk.Button(
            ctrl_bar,
            text="Browse...",
            font=("Helvetica", 9),
            bg=self.bg_highlight,
            fg=self.fg_primary,
            padx=6,
            pady=2,
            relief="flat",
            command=self._browse_target_folder,
        )
        btn_browse.pack(side="left", padx=(0, 12))

        self.lbl_bench_status = tk.Label(
            ctrl_bar, text="Ready", font=("Helvetica", 10), fg=self.fg_secondary, bg=self.bg_card
        )
        self.lbl_bench_status.pack(side="left", padx=4)

        self.lbl_target_warn = tk.Label(
            self.tab_bench, text="", font=("Helvetica", 9), fg=self.accent_yellow, bg=self.bg_dark, anchor="w"
        )
        self.lbl_target_warn.pack(fill="x", padx=12)

        # Progress bar
        self.progress_bench = ttk.Progressbar(self.tab_bench, orient="horizontal", mode="determinate")
        self.progress_bench.pack(fill="x", padx=8, pady=4)

        # Benchmark Matrix Header
        hdr_row = tk.Frame(self.tab_bench, bg=self.bg_dark, padx=12)
        hdr_row.pack(fill="x", padx=8, pady=(6, 0))
        tk.Label(hdr_row, text="PROFILE", font=("Helvetica", 9, "bold"), fg=self.fg_secondary, bg=self.bg_dark, width=42, anchor="w").pack(side="left")
        tk.Label(hdr_row, text="READ", font=("Helvetica", 9, "bold"), fg=self.accent_teal, bg=self.bg_dark, width=18).pack(side="left", padx=8)
        tk.Label(hdr_row, text="WRITE", font=("Helvetica", 9, "bold"), fg=self.accent_blue, bg=self.bg_dark, width=18).pack(side="left", padx=8)

        # Benchmark Matrix Frame (CrystalDiskMark Layout)
        matrix = tk.Frame(self.tab_bench, bg=self.bg_dark)
        matrix.pack(fill="both", expand=True, padx=8, pady=4)

        self.bench_score_widgets = {}
        for profile in BenchmarkEngine.TEST_PROFILES:
            pid = profile["id"]
            row_frame = tk.Frame(matrix, bg=self.bg_card, padx=12, pady=8)
            row_frame.pack(fill="x", pady=4)

            lbl_pname = tk.Label(
                row_frame,
                text=profile["name"],
                font=("Helvetica", 11, "bold"),
                fg=self.fg_primary,
                bg=self.bg_card,
                width=16,
                anchor="w",
            )
            lbl_pname.pack(side="left")

            lbl_sub = tk.Label(
                row_frame,
                text=profile["sub"],
                font=("Helvetica", 9),
                fg=self.fg_secondary,
                bg=self.bg_card,
                width=24,
                anchor="w",
            )
            lbl_sub.pack(side="left")

            read_box = tk.Label(
                row_frame,
                text="-- MB/s",
                font=("Helvetica", 14, "bold"),
                fg=self.accent_teal,
                bg=self.bg_highlight,
                width=14,
                pady=6,
            )
            read_box.pack(side="left", padx=8)

            write_box = tk.Label(
                row_frame,
                text="-- MB/s",
                font=("Helvetica", 14, "bold"),
                fg=self.accent_blue,
                bg=self.bg_highlight,
                width=14,
                pady=6,
            )
            write_box.pack(side="left", padx=8)

            self.bench_score_widgets[pid] = {"read": read_box, "write": write_box}

    def _browse_target_folder(self):
        d = filedialog.askdirectory(title="Select Target Folder to Benchmark", initialdir=self.user_home)
        if d:
            self.target_dir_var.set(d)

    def _build_proof_tab(self):
        top_bar = tk.Frame(self.tab_proof, bg=self.bg_dark)
        top_bar.pack(fill="x", padx=8, pady=8)

        btn_copy = tk.Button(
            top_bar,
            text="📋 Copy Markdown for eBay/Reddit",
            font=("Helvetica", 10, "bold"),
            bg=self.accent_blue,
            fg="#ffffff",
            padx=12,
            pady=6,
            relief="flat",
            cursor="hand2",
            command=self._copy_markdown,
        )
        btn_copy.pack(side="left")

        btn_save = tk.Button(
            top_bar,
            text="💾 Save Report (.md)",
            font=("Helvetica", 10),
            bg=self.bg_card,
            fg=self.fg_primary,
            padx=12,
            pady=6,
            relief="flat",
            cursor="hand2",
            command=self._save_report,
        )
        btn_save.pack(side="left", padx=12)

        proof_container = tk.Frame(self.tab_proof, bg=self.bg_dark)
        proof_container.pack(fill="both", expand=True, padx=8, pady=4)

        self.txt_proof = tk.Text(
            proof_container,
            bg=self.bg_card,
            fg=self.fg_primary,
            insertbackground="#ffffff",
            borderwidth=0,
            padx=12,
            pady=12,
            font=("Courier", 10),
            state="disabled",
        )
        proof_scroll = ttk.Scrollbar(proof_container, orient="vertical", command=self.txt_proof.yview)
        self.txt_proof.configure(yscrollcommand=proof_scroll.set)

        self.txt_proof.pack(side="left", fill="both", expand=True)
        proof_scroll.pack(side="right", fill="y")

    def _set_proof_text(self, md: str):
        self.txt_proof.config(state="normal")
        self.txt_proof.delete("1.0", tk.END)
        self.txt_proof.insert("1.0", md)
        self.txt_proof.config(state="disabled")

    def _toggle_raw_format(self):
        self.raw_hex_mode = not self.raw_hex_mode
        self.btn_hex_toggle.config(text="Raw: Hex" if self.raw_hex_mode else "Raw: Dec")
        self._populate_smart_table()

    def _populate_smart_table(self):
        for row in self.tree_smart.get_children():
            self.tree_smart.delete(row)

        if not self.selected_disk:
            return
        smart = self.selected_disk.get("smart") or {}
        query = self.smart_search_var.get().strip().lower()
        mode = self.smart_filter_var.get()

        for attr in smart.get("smart_attributes", []):
            if mode == "Critical" and not attr.get("is_critical"):
                continue
            if mode == "Warnings/Errors" and attr.get("status") == "GOOD":
                continue
            if query:
                hay = f"{attr.get('id_hex', '')} {attr.get('id', '')} {attr.get('name', '')}".lower()
                if query not in hay:
                    continue

            raw_display = attr.get("raw_hex") if self.raw_hex_mode else attr.get("raw_formatted")
            status = attr.get("status", "GOOD")
            tag = status if status in ("GOOD", "CAUTION", "BAD") else "GOOD"
            self.tree_smart.insert(
                "",
                tk.END,
                values=(
                    attr["id_hex"],
                    attr["name"],
                    attr["current"],
                    attr["worst"],
                    attr["threshold"],
                    raw_display,
                    status,
                ),
                tags=(tag,),
            )

    def refresh_disks(self):
        self.btn_rescan.config(state="disabled", text="⏳ Scanning...")
        self.lbl_model.config(text="Scanning physical disks...")

        def _scan_worker():
            disks = self.scanner.scan_disks()
            self.root.after(0, lambda: self._on_disks_scanned(disks))

        threading.Thread(target=_scan_worker, daemon=True).start()

    def _on_disks_scanned(self, disks: List[Dict[str, Any]]):
        self.disks = disks
        self.btn_rescan.config(state="normal", text="🔄 Rescan Disks")
        self.disk_listbox.delete(0, tk.END)
        for d in self.disks:
            smart = d.get("smart") or {}
            grade = smart.get("health_grade") if smart.get("smart_available") else "?"
            badge = "✓" if grade == "GOOD" else ("!" if grade == "CAUTION" else ("✗" if grade == "BAD" else "?"))
            self.disk_listbox.insert(tk.END, f"[{badge}] {d['model']} ({d['size_formatted']})")
        if self.disks:
            self.disk_listbox.selection_set(0)
            self._display_disk(self.disks[0])
        else:
            self.lbl_model.config(text="No physical disks found")

    def _on_disk_selected(self, _event):
        sel = self.disk_listbox.curselection()
        if sel and sel[0] < len(self.disks):
            self._display_disk(self.disks[sel[0]])

    def _display_disk(self, disk: Dict[str, Any]):
        self.selected_disk = disk
        smart = disk.get("smart") or {}
        smart_available = bool(smart.get("smart_available"))
        disk_bench = self.benchmark_results_by_disk.get(disk["path"], {})

        # Reset or populate benchmark score boxes for the selected disk
        for pid, widgets in self.bench_score_widgets.items():
            rdata = disk_bench.get(pid, {}) if isinstance(disk_bench.get(pid), dict) else {}
            r_val = rdata.get("read_mbs")
            w_val = rdata.get("write_mbs")
            widgets["read"].config(text=f"{r_val:.1f} MB/s" if r_val is not None else "-- MB/s")
            widgets["write"].config(text=f"{w_val:.1f} MB/s" if w_val is not None else "-- MB/s")

        # Update available target directories (prioritize writable mounts on THIS disk)
        mounts = sorted(disk.get("mounts", []), key=lambda m: (1 if m.startswith("/boot") else 0))
        disk_writable_mounts = [m for m in mounts if os.path.exists(m) and os.access(m, os.W_OK)]

        avail_targets = list(dict.fromkeys(disk_writable_mounts + [self.user_home, "/tmp"]))
        self.cmb_target["values"] = avail_targets

        best_target = ""
        for m in disk_writable_mounts:
            try:
                if shutil.disk_usage(m).free >= 64 * 1024 * 1024:
                    best_target = m
                    break
            except Exception:
                pass

        if best_target:
            self.target_dir_var.set(best_target)
            self.lbl_target_warn.config(text="")
        else:
            self.target_dir_var.set(disk_writable_mounts[0] if disk_writable_mounts else "")
            self.lbl_target_warn.config(
                text=f"⚠️ No writable mounted partition with >=64 MB free found on {disk['path']}. Mount it or browse to a folder on this drive before benchmarking."
            )

        # Top diagnostic card
        if smart_available:
            grade = smart.get("health_grade", "UNKNOWN")
            score = smart.get("health_score")
            badge_text = f"{grade}\n{score}%" if score is not None else f"{grade}\n--"
            if grade == "GOOD":
                fg, bg = self.accent_green, "#0d281e"
            elif grade == "BAD":
                fg, bg = self.accent_red, "#2e1215"
            else:
                fg, bg = self.accent_yellow, "#2e2712"
            self.lbl_health_badge.config(text=badge_text, fg=fg, bg=bg)
            self.lbl_smart_note.config(text="")
        else:
            self.lbl_health_badge.config(text="UNKNOWN\nN/A", fg=self.fg_secondary, bg=self.bg_highlight)
            err = disk.get("smart_error") or "Run with sudo to read S.M.A.R.T. health."
            self.lbl_smart_note.config(text=f"⚠️ S.M.A.R.T. unavailable: {err}")

        self.lbl_model.config(text=disk.get("model", "Storage Device"))
        self.lbl_specs.config(
            text=f"Path: {disk['path']} | Serial: {disk.get('serial', 'N/A')} | Size: {disk['size_formatted']} | {disk['rotation']}"
        )

        poh = smart.get("power_on_hours")
        poh_str = f"{poh} hrs ({poh // 24} days)" if isinstance(poh, int) else "N/A"
        temp = smart.get("temperature")
        temp_str = f"{temp} °C / {int(temp * 9 / 5 + 32)} °F" if temp is not None else "-- °C"
        cycles = smart.get("power_cycles")
        cycles_str = str(cycles) if cycles is not None else "N/A"
        self.lbl_runtime.config(text=f"Power-On Time: {poh_str} | Cycles: {cycles_str} | Temp: {temp_str}")

        # Critical indicators
        if smart_available:
            realloc = smart.get("reallocated_sectors", 0)
            pending = smart.get("pending_sectors", 0)
            uncorr = smart.get("uncorrectable_sectors", 0)

            self.card_realloc.config(
                text=f"{realloc} Bad Sectors",
                fg=self.accent_green if realloc == 0 else (self.accent_red if realloc > 20 else self.accent_yellow),
            )
            self.card_pending.config(
                text=f"{pending} Pending",
                fg=self.accent_green if pending == 0 else self.accent_yellow,
            )
            self.card_uncorr.config(
                text=f"{uncorr} Errors",
                fg=self.accent_green if uncorr == 0 else self.accent_red,
            )
        else:
            self.card_realloc.config(text="N/A (No S.M.A.R.T.)", fg=self.fg_secondary)
            self.card_pending.config(text="N/A (No S.M.A.R.T.)", fg=self.fg_secondary)
            self.card_uncorr.config(text="N/A (No S.M.A.R.T.)", fg=self.fg_secondary)

        self._populate_smart_table()

        # Update Proof Markdown
        md = ListingExporter.generate_markdown(disk, disk_bench)
        self._set_proof_text(md)

    def _toggle_benchmark(self):
        if self.is_benchmarking:
            self.bench_engine.stop()
            self.btn_run_bench.config(text="⏳ Stopping...", state="disabled", bg=self.bg_highlight)
            self.lbl_bench_status.config(text="Stopping benchmark...")
            return

        target_dir = self.target_dir_var.get().strip()
        if not target_dir:
            messagebox.showwarning(
                "No Target Folder",
                "Please select a mounted target directory on the drive you want to benchmark.",
            )
            return

        active_disk_path = self.selected_disk["path"] if self.selected_disk else None

        # Verify that target_dir actually lives on the selected disk (and isn't tmpfs/wrong disk)
        if active_disk_path and os.path.exists(target_dir):
            backing = DiskScanner.resolve_path_backing_info(target_dir)
            backing_disk = backing.get("disk_path")
            fstype = backing.get("fstype")
            if fstype in ("tmpfs", "ramfs"):
                proceed = messagebox.askyesno(
                    "RAM Filesystem Warning",
                    f"'{target_dir}' is on '{fstype}' (RAM), not on {active_disk_path}.\n"
                    "Benchmarking it will measure RAM speed rather than disk speed.\n\nContinue anyway?",
                )
                if not proceed:
                    return
            elif backing_disk and backing_disk != active_disk_path:
                proceed = messagebox.askyesno(
                    "Disk Mismatch Warning",
                    f"'{target_dir}' resides on {backing_disk}, NOT the selected disk ({active_disk_path}).\n"
                    "Results will measure the wrong drive.\n\nContinue anyway?",
                )
                if not proceed:
                    return

        try:
            size_mb = int(self.bench_size_var.get())
        except ValueError:
            size_mb = 256

        self.is_benchmarking = True
        self.active_bench_disk_path = active_disk_path
        self.btn_run_bench.config(text="⏹ STOP", bg=self.accent_red, state="normal")
        self.progress_bench["value"] = 0

        def run_thread():
            def on_progress(msg, prog, results):
                # Copy snapshot to avoid cross-thread dict mutation while Tk renders
                snap = {k: (dict(v) if isinstance(v, dict) else v) for k, v in results.items()}
                self.root.after(0, lambda: self._update_bench_ui(active_disk_path, msg, prog, snap))

            try:
                res = self.bench_engine.run_benchmark(
                    target_dir,
                    size_mb,
                    on_progress,
                    expected_disk_path=active_disk_path,
                )
                if active_disk_path and res:
                    self.benchmark_results_by_disk[active_disk_path] = res
            except Exception as e:
                self.bench_engine.last_error = str(e)
            finally:
                self.root.after(0, self._finish_benchmark)

        threading.Thread(target=run_thread, daemon=True).start()

    def _update_bench_ui(self, bench_disk_path: Optional[str], msg: str, progress: float, results: Dict[str, Any]):
        self.lbl_bench_status.config(text=msg)
        self.progress_bench["value"] = progress * 100

        # Only update score boxes if the user is still viewing the disk being benchmarked
        if not self.selected_disk or self.selected_disk.get("path") != bench_disk_path:
            return

        for pid, rdata in results.items():
            if pid in self.bench_score_widgets and isinstance(rdata, dict):
                w_read = self.bench_score_widgets[pid]["read"]
                w_write = self.bench_score_widgets[pid]["write"]

                if rdata.get("read_mbs") is not None:
                    w_read.config(text=f"{rdata['read_mbs']:.1f} MB/s")
                if rdata.get("write_mbs") is not None:
                    w_write.config(text=f"{rdata['write_mbs']:.1f} MB/s")

    def _finish_benchmark(self):
        self.is_benchmarking = False
        self.active_bench_disk_path = None
        self.btn_run_bench.config(text="▶ ALL", bg=self.accent_teal, state="normal")

        if self.selected_disk:
            disk_bench = self.benchmark_results_by_disk.get(self.selected_disk["path"], {})
            md = ListingExporter.generate_markdown(self.selected_disk, disk_bench)
            self._set_proof_text(md)

        if self.bench_engine.last_error:
            messagebox.showerror("Benchmark Error", self.bench_engine.last_error)

    def _copy_markdown(self):
        content = self.txt_proof.get("1.0", tk.END)
        self.root.clipboard_clear()
        self.root.clipboard_append(content)
        messagebox.showinfo("Copied", "Markdown certificate copied to clipboard!")

    def _save_report(self):
        content = self.txt_proof.get("1.0", tk.END)
        path = filedialog.asksaveasfilename(
            initialdir=self.user_home,
            defaultextension=".md",
            filetypes=[("Markdown", "*.md"), ("Text File", "*.txt")],
        )
        if path:
            try:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(content)
                # Restore ownership to the non-root caller when running under sudo/pkexec
                if (
                    hasattr(os, "geteuid")
                    and os.geteuid() == 0
                    and self.caller_uid is not None
                    and self.caller_gid is not None
                ):
                    try:
                        os.chown(path, self.caller_uid, self.caller_gid)
                    except Exception:
                        pass
                messagebox.showinfo("Saved", f"Report saved to {path}")
            except Exception as e:
                messagebox.showerror("Save Error", f"Could not save report: {e}")

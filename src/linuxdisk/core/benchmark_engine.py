from concurrent.futures import ThreadPoolExecutor
import mmap
import os
import queue
import random
import secrets
import shutil
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from .disk_scanner import DiskScanner


class BenchmarkEngine:
    """High-performance unbuffered storage benchmark engine for Linux (CrystalDiskMark equivalent)."""

    TEST_PROFILES = [
        {"id": "SEQ1M_Q8T1", "name": "SEQ1M Q8T1", "block_size": 1024 * 1024, "queue": 8, "sub": "Sequential 1MiB (Q=8)"},
        {"id": "SEQ1M_Q1T1", "name": "SEQ1M Q1T1", "block_size": 1024 * 1024, "queue": 1, "sub": "Sequential 1MiB (Q=1)"},
        {"id": "RND4K_Q32T1", "name": "RND4K Q32T1", "block_size": 4 * 1024, "queue": 32, "sub": "Random 4KiB (Q=32)"},
        {"id": "RND4K_Q1T1", "name": "RND4K Q1T1", "block_size": 4 * 1024, "queue": 1, "sub": "Random 4KiB (Q=1)"},
    ]

    def __init__(self):
        self.should_stop = False
        self.last_error: Optional[str] = None
        self.last_direct_io: Optional[bool] = None

    def stop(self):
        self.should_stop = True

    def run_benchmark(
        self,
        target_dir: str,
        test_size_mb: int = 512,
        progress_cb: Optional[Callable[[str, float, Dict[str, Any]], None]] = None,
        expected_disk_path: Optional[str] = None,
    ) -> Dict[str, Any]:
        self.should_stop = False
        self.last_error = None
        self.last_direct_io = None
        results: Dict[str, Any] = {}

        # Ensure target directory exists
        if not os.path.exists(target_dir):
            try:
                os.makedirs(target_dir, exist_ok=True)
            except Exception as e:
                self.last_error = f"Cannot access target directory: {e}"
                if progress_cb:
                    progress_cb(f"Error: {self.last_error}", 0.0, {})
                return {}

        if not os.path.isdir(target_dir):
            self.last_error = f"Target path is not a directory: {target_dir}"
            if progress_cb:
                progress_cb(f"Error: {self.last_error}", 0.0, {})
            return {}

        # Resolve backing filesystem / physical disk to detect tmpfs or disk mismatches
        backing = DiskScanner.resolve_path_backing_info(target_dir)
        backing_disk = backing.get("disk_path")
        fstype = backing.get("fstype")
        disk_mismatch = bool(
            expected_disk_path
            and (
                (backing_disk and backing_disk != expected_disk_path)
                or (not backing_disk and fstype in ("tmpfs", "ramfs"))
            )
        )

        # Cap test size for responsiveness (64MB to 512MB)
        actual_mb = max(64, min(int(test_size_mb), 512))

        # Check available free disk space before creating test file
        try:
            usage = shutil.disk_usage(target_dir)
            required_bytes = actual_mb * 1024 * 1024
            if usage.free < required_bytes:
                free_mb = usage.free / (1024 * 1024)
                self.last_error = (
                    f"Insufficient disk space on {target_dir}: "
                    f"{free_mb:.1f} MB free, but {actual_mb} MB required."
                )
                if progress_cb:
                    progress_cb(f"Error: {self.last_error}", 0.0, {})
                return {}
        except Exception:
            pass

        # Use an unpredictable filename created exclusively (prevents symlink attacks on /tmp as root)
        temp_file = os.path.join(target_dir, f".linuxdisk_bench_{os.getpid()}_{secrets.token_hex(8)}.tmp")
        create_flags = os.O_RDWR | os.O_CREAT | os.O_EXCL
        if hasattr(os, "O_NOFOLLOW"):
            create_flags |= os.O_NOFOLLOW

        try:
            probe_fd = os.open(temp_file, create_flags, 0o600)
            try:
                os.write(probe_fd, b"test")
            finally:
                os.close(probe_fd)
            os.remove(temp_file)
        except Exception as e:
            self.last_error = f"Target directory is not writable ({e}). Select a mounted folder with write access."
            if progress_cb:
                progress_cb(f"Error: {self.last_error}", 0.0, {})
            return {}

        total_tests = len(self.TEST_PROFILES) * 2
        completed_steps = 0
        used_direct_all = True

        results["_meta"] = {
            "target_dir": target_dir,
            "fstype": fstype,
            "backing_disk": backing_disk,
            "expected_disk": expected_disk_path,
            "disk_mismatch": disk_mismatch,
            "direct_io": True,
        }

        try:
            for profile in self.TEST_PROFILES:
                if self.should_stop:
                    break

                pid = profile["id"]
                results[pid] = {
                    "profile": profile,
                    "read_mbs": None,
                    "write_mbs": None,
                    "read_iops": None,
                    "write_iops": None,
                    "read_lat_us": None,
                    "write_lat_us": None,
                }

                # 1. Write Test
                profile_mb = min(actual_mb, 64) if "RND" in pid else actual_mb
                if progress_cb:
                    progress_cb(f"Writing {profile['name']} ({profile_mb}MB)...", completed_steps / total_tests, results)

                try:
                    write_res, write_direct = self._execute_write(temp_file, profile, profile_mb)
                    if not write_direct:
                        used_direct_all = False
                        results["_meta"]["direct_io"] = False
                    if write_res:
                        results[pid]["write_mbs"] = write_res["mbs"]
                        results[pid]["write_iops"] = write_res["iops"]
                        results[pid]["write_lat_us"] = write_res["lat_us"]
                except Exception as e:
                    self.last_error = f"Write error on {profile['name']}: {e}"
                    break

                completed_steps += 1
                if self.should_stop:
                    break

                # 2. Read Test
                if progress_cb:
                    progress_cb(f"Reading {profile['name']}...", completed_steps / total_tests, results)

                try:
                    read_res, read_direct = self._execute_read(temp_file, profile, profile_mb)
                    if not read_direct:
                        used_direct_all = False
                        results["_meta"]["direct_io"] = False
                    if read_res:
                        results[pid]["read_mbs"] = read_res["mbs"]
                        results[pid]["read_iops"] = read_res["iops"]
                        results[pid]["read_lat_us"] = read_res["lat_us"]
                except Exception as e:
                    self.last_error = f"Read error on {profile['name']}: {e}"

                completed_steps += 1
        finally:
            self.last_direct_io = used_direct_all
            results["_meta"]["direct_io"] = used_direct_all
            # Always clean up temporary test file (including on KeyboardInterrupt or errors)
            try:
                if os.path.exists(temp_file):
                    os.remove(temp_file)
            except Exception:
                pass

        if progress_cb:
            if self.should_stop:
                msg = "Benchmark Cancelled"
            elif self.last_error:
                msg = f"Finished ({self.last_error})"
            elif not used_direct_all:
                msg = "Finished (Buffered Fallback — O_DIRECT unsupported on target)"
            else:
                msg = "Benchmark Finished (Direct I/O)"
            progress_cb(msg, 1.0 if not self.should_stop else 0.0, results)

        return results

    def _open_direct(self, filepath: str, flags: int) -> Tuple[int, bool]:
        """
        Opens file attempting O_DIRECT with a 4K-aligned probe, falling back to O_SYNC
        if direct I/O is not supported (e.g., tmpfs or certain FUSE filesystems).
        Returns (fd, used_direct_io).
        """
        safe_flags = flags
        if hasattr(os, "O_NOFOLLOW"):
            safe_flags |= os.O_NOFOLLOW

        if hasattr(os, "O_DIRECT"):
            fd = -1
            probe_buf = None
            try:
                fd = os.open(filepath, safe_flags | os.O_DIRECT, 0o600)
                probe_buf = mmap.mmap(-1, 4096)
                if flags & (os.O_WRONLY | os.O_RDWR):
                    os.pwrite(fd, probe_buf, 0)
                    if flags & os.O_TRUNC:
                        os.ftruncate(fd, 0)
                else:
                    os.preadv(fd, [probe_buf], 0)
                return fd, True
            except Exception:
                if fd >= 0:
                    try:
                        os.close(fd)
                    except Exception:
                        pass
            finally:
                if probe_buf is not None:
                    try:
                        probe_buf.close()
                    except Exception:
                        pass

        # When retrying without O_DIRECT after O_EXCL created the file on first attempt,
        # drop O_EXCL so fallback open succeeds on the already-created temp file.
        fallback_flags = safe_flags & ~os.O_EXCL
        return os.open(filepath, fallback_flags | os.O_SYNC, 0o600), False

    @staticmethod
    def _pwrite_all(fd: int, buf: mmap.mmap, offset: int, size: int) -> int:
        written = os.pwrite(fd, buf, offset)
        if written >= size or written <= 0:
            return written
        total = written
        view = memoryview(buf)
        try:
            while total < size:
                w = os.pwrite(fd, view[total:size], offset + total)
                if w <= 0:
                    break
                total += w
        finally:
            view.release()
        return total

    @staticmethod
    def _pread_all(fd: int, buf: mmap.mmap, offset: int, size: int) -> int:
        r = os.preadv(fd, [buf], offset)
        if r >= size or r <= 0:
            return r
        total = r
        view = memoryview(buf)
        try:
            while total < size:
                chunk = os.preadv(fd, [view[total:size]], offset + total)
                if chunk <= 0:
                    break
                total += chunk
        finally:
            view.release()
        return total

    def _execute_write(
        self, filepath: str, profile: Dict[str, Any], total_mb: int
    ) -> Tuple[Optional[Dict[str, float]], bool]:
        block_size = profile["block_size"]
        queue_depth = max(1, int(profile.get("queue", 1)))
        total_bytes = total_mb * 1024 * 1024
        total_blocks = max(1, total_bytes // block_size)

        # Prepare 4K page-aligned buffer via anonymous mmap (required for Linux O_DIRECT)
        aligned_buf = mmap.mmap(-1, block_size)
        aligned_buf.write(os.urandom(block_size))

        flags = os.O_RDWR | os.O_CREAT | os.O_TRUNC
        fd, used_direct = self._open_direct(filepath, flags)

        try:
            is_random = "RND" in profile["id"]

            # Pre-allocate BEFORE timing so fallocate overhead doesn't pollute write throughput
            if is_random:
                try:
                    os.posix_fallocate(fd, 0, total_bytes)
                    os.fsync(fd)
                except Exception:
                    pass

            written_bytes = 0
            op_count = 0
            total_op_lat_s = 0.0
            start_time = time.perf_counter()

            if is_random:
                count = min(total_blocks, 4096)
                offsets = [random.randint(0, max(0, total_blocks - 1)) * block_size for _ in range(count)]
                if queue_depth > 1:
                    worker_count = min(queue_depth, 32)

                    def _write_at(off: int) -> Tuple[int, float]:
                        if self.should_stop:
                            return 0, 0.0
                        t0 = time.perf_counter()
                        w = self._pwrite_all(fd, aligned_buf, off, block_size)
                        return w, time.perf_counter() - t0

                    with ThreadPoolExecutor(max_workers=worker_count) as pool:
                        for w, dt in pool.map(_write_at, offsets):
                            if w > 0:
                                written_bytes += w
                                op_count += 1
                                total_op_lat_s += dt
                else:
                    for offset in offsets:
                        if self.should_stop:
                            break
                        t0 = time.perf_counter()
                        w = self._pwrite_all(fd, aligned_buf, offset, block_size)
                        dt = time.perf_counter() - t0
                        if w > 0:
                            written_bytes += w
                            op_count += 1
                            total_op_lat_s += dt
            else:
                offsets = [idx * block_size for idx in range(total_blocks)]
                if queue_depth > 1:
                    worker_count = min(queue_depth, 8)

                    def _seq_write_at(off: int) -> Tuple[int, float]:
                        if self.should_stop:
                            return 0, 0.0
                        t0 = time.perf_counter()
                        w = self._pwrite_all(fd, aligned_buf, off, block_size)
                        return w, time.perf_counter() - t0

                    with ThreadPoolExecutor(max_workers=worker_count) as pool:
                        for w, dt in pool.map(_seq_write_at, offsets):
                            if w > 0:
                                written_bytes += w
                                op_count += 1
                                total_op_lat_s += dt
                else:
                    for offset in offsets:
                        if self.should_stop:
                            break
                        t0 = time.perf_counter()
                        w = self._pwrite_all(fd, aligned_buf, offset, block_size)
                        dt = time.perf_counter() - t0
                        if w > 0:
                            written_bytes += w
                            op_count += 1
                            total_op_lat_s += dt

            os.fsync(fd)
            if hasattr(os, "posix_fadvise"):
                try:
                    os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
                except Exception:
                    pass

            elapsed = time.perf_counter() - start_time
            if elapsed < 0.001 or written_bytes == 0:
                return {"mbs": 0.0, "iops": 0.0, "lat_us": 0.0}, used_direct

            mbs = (written_bytes / (1024 * 1024)) / elapsed
            ops = written_bytes / block_size
            iops = ops / elapsed
            lat_us = (total_op_lat_s / max(op_count, 1)) * 1_000_000.0

            return {"mbs": mbs, "iops": iops, "lat_us": lat_us}, used_direct
        finally:
            os.close(fd)
            aligned_buf.close()

    def _execute_read(
        self, filepath: str, profile: Dict[str, Any], total_mb: int
    ) -> Tuple[Optional[Dict[str, float]], bool]:
        if not os.path.exists(filepath):
            return None, True

        block_size = profile["block_size"]
        queue_depth = max(1, int(profile.get("queue", 1)))
        file_size = os.path.getsize(filepath)
        if file_size == 0:
            return None, True

        total_blocks = max(1, file_size // block_size)
        fd, used_direct = self._open_direct(filepath, os.O_RDONLY)

        # Invalidate page cache before reading to minimize cache hits
        if hasattr(os, "posix_fadvise"):
            try:
                os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
            except Exception:
                pass

        try:
            is_random = "RND" in profile["id"]
            read_bytes = 0
            op_count = 0
            total_op_lat_s = 0.0

            if is_random:
                count = min(total_blocks, 4096)
                offsets = [random.randint(0, max(0, total_blocks - 1)) * block_size for _ in range(count)]
                worker_count = min(queue_depth, 32)
            else:
                offsets = [idx * block_size for idx in range(total_blocks)]
                worker_count = min(queue_depth, 8)

            start_time = time.perf_counter()

            if worker_count > 1:
                # Lease one exclusive aligned mmap buffer per concurrent worker to avoid buffer races
                buf_pool: queue.Queue = queue.Queue()
                all_bufs: List[mmap.mmap] = []
                for _ in range(worker_count):
                    b = mmap.mmap(-1, block_size)
                    all_bufs.append(b)
                    buf_pool.put(b)

                try:
                    def _read_at(off: int) -> Tuple[int, float]:
                        if self.should_stop:
                            return 0, 0.0
                        buf = buf_pool.get()
                        try:
                            t0 = time.perf_counter()
                            r = self._pread_all(fd, buf, off, block_size)
                            return r, time.perf_counter() - t0
                        finally:
                            buf_pool.put(buf)

                    with ThreadPoolExecutor(max_workers=worker_count) as pool:
                        for r, dt in pool.map(_read_at, offsets):
                            if r > 0:
                                read_bytes += r
                                op_count += 1
                                total_op_lat_s += dt
                finally:
                    for b in all_bufs:
                        b.close()
            else:
                aligned_buf = mmap.mmap(-1, block_size)
                try:
                    for offset in offsets:
                        if self.should_stop:
                            break
                        t0 = time.perf_counter()
                        r = self._pread_all(fd, aligned_buf, offset, block_size)
                        dt = time.perf_counter() - t0
                        if r == 0:
                            break
                        if r > 0:
                            read_bytes += r
                            op_count += 1
                            total_op_lat_s += dt
                finally:
                    aligned_buf.close()

            elapsed = time.perf_counter() - start_time
            if elapsed < 0.001 or read_bytes == 0:
                return {"mbs": 0.0, "iops": 0.0, "lat_us": 0.0}, used_direct

            mbs = (read_bytes / (1024 * 1024)) / elapsed
            ops = read_bytes / block_size
            iops = ops / elapsed
            lat_us = (total_op_lat_s / max(op_count, 1)) * 1_000_000.0

            return {"mbs": mbs, "iops": iops, "lat_us": lat_us}, used_direct
        finally:
            os.close(fd)

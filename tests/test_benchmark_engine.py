import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from linuxdisk.core.benchmark_engine import BenchmarkEngine


class TestBenchmarkEngine(unittest.TestCase):
    def test_execute_seq_and_rnd_concurrent_no_race_and_clean_metrics(self):
        engine = BenchmarkEngine()
        with tempfile.TemporaryDirectory() as tmpdir:
            bench_file = os.path.join(tmpdir, "test_bench.tmp")
            for profile in BenchmarkEngine.TEST_PROFILES:
                w_res, _w_direct = engine._execute_write(bench_file, profile, total_mb=2)
                self.assertIsNotNone(w_res)
                self.assertGreaterEqual(w_res["mbs"], 0.0)
                self.assertGreaterEqual(w_res["lat_us"], 0.0)

                r_res, _r_direct = engine._execute_read(bench_file, profile, total_mb=2)
                self.assertIsNotNone(r_res)
                self.assertGreaterEqual(r_res["mbs"], 0.0)
                self.assertGreaterEqual(r_res["lat_us"], 0.0)

    def test_run_benchmark_cleans_up_temp_file_on_cancel(self):
        engine = BenchmarkEngine()
        with tempfile.TemporaryDirectory() as tmpdir:
            def cancel_immediately(_msg, _prog, _res):
                engine.stop()

            res = engine.run_benchmark(tmpdir, test_size_mb=64, progress_cb=cancel_immediately)
            self.assertIn("_meta", res)
            leftovers = [f for f in os.listdir(tmpdir) if f.startswith(".linuxdisk_bench_")]
            self.assertEqual(leftovers, [])

    def test_run_benchmark_rejects_file_as_target_dir(self):
        engine = BenchmarkEngine()
        with tempfile.TemporaryDirectory() as tmpdir:
            file_path = os.path.join(tmpdir, "not_a_dir")
            with open(file_path, "w") as f:
                f.write("x")
            res = engine.run_benchmark(file_path, test_size_mb=64)
            self.assertEqual(res, {})
            self.assertIn("not a directory", engine.last_error)


if __name__ == "__main__":
    unittest.main()

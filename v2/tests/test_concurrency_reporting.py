"""只验证验收统计不会把过期/停止结果当有效，避免对性能作模拟承诺。"""

import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from verify_concurrent_sessions import Metrics
from inspect_concurrent_run import inspect


class ReportingTests(unittest.TestCase):
    def test_expired_and_stop_results_stay_in_latency_denominator_without_speech(self):
        metrics = Metrics()
        message = {"status": "ok", "speech": {"text": "controlled"}, "risk": None}
        metrics.counts["accepted"] = 4
        metrics.result(100, message, False, .1)
        metrics.result(501, message, False, .2)
        metrics.result(200, {**message, "status": "expired", "speech": None}, False, .3)
        metrics.result(100, message, True, .4)
        report = metrics.summary(1)
        self.assertEqual(report["counts"]["timely"], 1)
        self.assertEqual(report["counts"]["would_speak"], 1)
        self.assertEqual(report["counts"]["expired_union"], 2)
        self.assertEqual(report["timely_per_accepted"], .25)
        self.assertEqual(report["expired_per_result"], .5)
        self.assertEqual(report["age_p95_bucket_upper_ms"], 750)
        self.assertEqual(sum(report["age_bucket_counts"].values()), 4)
        metrics.result(100, message, False, .45)
        self.assertEqual(metrics.covered_windows, 1)
        metrics.result(100, message, False, .6)
        self.assertEqual(metrics.covered_windows, 2)

    def test_live_reader_uses_observed_resource_denominator_and_tolerates_partial_tail(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            rows = [{"event": "resources", "elapsed_s": 120, "worker_rss_mib": 100,
                     "worker_cpu_one_core_percent": None},
                    {"event": "resources", "elapsed_s": 130, "worker_rss_mib": 102,
                     "worker_cpu_one_core_percent": 10},
                    {"event": "resources", "elapsed_s": 1000, "worker_rss_mib": 110,
                     "worker_cpu_one_core_percent": 20}]
            (root / "report.jsonl").write_text("\n".join(json.dumps(row) for row in rows) + '\n{"event":', encoding="utf-8")
            report = inspect(root)
            self.assertEqual(report["status"], "running_or_interrupted")
            self.assertFalse(report["duration_gate_2h"])
            self.assertEqual(report["resource_mean"]["worker_cpu_one_core_percent"], 15)
            self.assertEqual(report["resource_max"]["worker_rss_mib"], 110)
            self.assertEqual(report["memory_plateau_comparison"]["worker_rss_mib"]["mean_2_to_12_min"], 101)
            rows.append({"event": "completed", "sustained_seconds": 7200, "duration_gate_2h": True})
            (root / "report.jsonl").write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
            self.assertEqual(inspect(root)["status"], "awaiting_shutdown")
            rows.append({"event": "shutdown", "worker_exited": True})
            (root / "report.jsonl").write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
            self.assertEqual(inspect(root)["status"], "completed")

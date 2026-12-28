"""流式读取本机并发验收记录；可用于运行中监看，不输出令牌/图像/用户ID。"""

import argparse
from collections import deque
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys


def inspect(directory):
    latest, last, completed, failed, shutdown, endpoint = None, None, None, None, False, None
    resource_count, totals, value_counts, peaks, floors = 0, {}, {}, {}, {}
    early, tail = deque(maxlen=60), deque(maxlen=60)
    recoveries, recovery_count = deque(maxlen=64), 0
    with (directory / "report.jsonl").open(encoding="utf-8") as stream:
        for line in stream:
            try:
                row = json.loads(line)
            except ValueError:
                continue  # 只读监看可碰到尚未写完的一行。
            event = row.get("event")
            if event == "resources":
                resource_count += 1
                last = row
                tail.append(row)
                if 120 <= row["elapsed_s"] < 720:
                    early.append(row)
                for key, value in row.items():
                    if isinstance(value, (float, int)) and key != "elapsed_s":
                        totals[key] = totals.get(key, 0) + value
                        value_counts[key] = value_counts.get(key, 0) + 1
                        peaks[key] = max(peaks.get(key, value), value)
                        floors[key] = min(floors.get(key, value), value)
            elif event == "progress":
                latest = row
            elif event == "ready":
                endpoint = row.get("base_url")
            elif event == "recovery":
                recoveries.append(row)
                recovery_count += 1
            elif event == "completed":
                completed = row
            elif event == "failed":
                failed = row
            elif event == "shutdown":
                shutdown = row.get("worker_exited") is True
    def mean(rows, key):
        values = [row[key] for row in rows if isinstance(row.get(key), (int, float))]
        return round(sum(values)/len(values), 3) if values else None
    plateau = {}
    for key in ("worker_rss_mib", "parent_api_and_load_generator_rss_mib", "gpu_device_used_mib"):
        baseline, ending = mean(early, key), mean(tail, key)
        plateau[key] = {"mean_2_to_12_min": baseline, "mean_last_60_samples": ending,
                        "delta_mib": round(ending-baseline, 3) if baseline is not None and ending is not None else None}
    if failed:
        status = "failed"
    elif completed:
        status = "completed" if shutdown else "awaiting_shutdown"
    else:
        status = "running_or_interrupted"
    output = {"status": status,
        "base_url": endpoint,
        "elapsed_s": completed["sustained_seconds"] if completed else last["elapsed_s"] if last else None,
        "worker_exited": shutdown, "recoveries": list(recoveries), "recovery_count": recovery_count,
        "users": (completed or latest or {}).get("users"),
        "duration_gate_2h": (completed or {}).get("duration_gate_2h", False),
        "draft_realtime_target_met": (completed or {}).get("draft_realtime_target_met"),
        "result_count_jain_fairness": (completed or {}).get("result_count_jain_fairness"),
        "resource_samples": resource_count, "resource_latest": last,
        "resource_mean": {key: round(total/value_counts[key], 3) for key, total in totals.items()},
        "resource_min": floors, "resource_max": peaks, "memory_plateau_comparison": plateau,
        "resource_scope": "parent=API+load generator; GPU=device including other apps; RSS=working set, not private allocation",
        "error": failed}
    database = directory / "demo.sqlite3"
    if database.is_file():
        try:
            with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as connection:
                rows = connection.execute("""SELECT u.subject, SUM(s.frames_received), SUM(s.frames_processed),
                    SUM(s.frames_dropped), COUNT(*) FROM assist_sessions s JOIN users u ON u.id=s.user_id
                    WHERE u.subject IN ('demo-a','demo-b') AND s.state IN ('ended','interrupted') GROUP BY u.subject""").fetchall()
            output["finalized_session_counts"] = {"A" if row[0] == "demo-a" else "B": {
                "received": row[1], "processed": row[2], "dropped_pending": row[3], "sessions": row[4]} for row in rows}
            values = [row[2] for row in rows]
            output["finalized_processing_jain_fairness"] = sum(values)**2/(2*sum(value**2 for value in values)) if len(values) == 2 and sum(values) else None
        except sqlite3.Error:
            output["finalized_session_counts"] = "not_available"
    return output


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        output = inspect(args.run_dir)
        print(json.dumps(output, ensure_ascii=False, indent=2))
        return 1 if output["status"] in ("failed", "awaiting_shutdown") else 0
    except (OSError, ValueError, KeyError):
        print(json.dumps({"status": "report_unavailable", "action": "检查本机隔离运行目录；不输出私有文件内容"}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

"""Print turn timings from the telemetry database.

Usage: python -m pip_gateway.report [DB_PATH] [--session ID] [--csv]
"""

import argparse
import csv
import json
import sqlite3
import sys

COLUMNS = ["outcome", "speech_us", "endpointing_us", "stt_us", "stt_rtf", "nod_submit_us", "nod_queue_us",
           "nod_ttft_us", "nod_total_us", "tts_ttfa_us", "e2e_us", "interruption_us", "streamed", "tool_steps"]


def fmt(column: str, value, status: str | None) -> str:
    if value is None:
        return status or "-"
    if column.endswith("_us"):
        return f"{value / 1e6:.2f}s" if value >= 100_000 else f"{value / 1e3:.1f}ms"
    if isinstance(value, float):
        return f"{value:.3f}"
    return str(value)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("db", nargs="?", default="/data/telemetry.sqlite")
    parser.add_argument("--session")
    parser.add_argument("--csv", action="store_true")
    args = parser.parse_args()

    conn = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    sql = "SELECT * FROM turns"
    params: tuple = ()
    if args.session:
        sql += " WHERE session_id = ?"
        params = (args.session,)
    rows = conn.execute(sql + " ORDER BY started_at", params).fetchall()

    if args.csv:
        writer = csv.writer(sys.stdout)
        writer.writerow(["turn_id", "session_id", "started_at", *COLUMNS])
        for r in rows:
            writer.writerow([r["id"], r["session_id"], r["started_at"], *(r[c] for c in COLUMNS)])
        return

    print("  ".join(f"{c:>14}" for c in ["started_at", *COLUMNS]))
    for r in rows:
        status = json.loads(r["metric_status"])
        cells = [r["started_at"][11:19]] + [fmt(c, r[c], status.get(c)) for c in COLUMNS]
        print("  ".join(f"{c:>14}" for c in cells))


if __name__ == "__main__":
    main()

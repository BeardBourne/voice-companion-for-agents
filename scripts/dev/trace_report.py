#!/usr/bin/env python3
"""Summarise the metadata-only MessageDisplay trace.

Reads ~/.voice-companion/<session>.jsonl (or --dir/--file) and reports, per
assistant message: batch count, index integrity, final-batch count, delta
sizes, stream span, inter-batch gaps, and hook durations. No text is read or
printed because none is stored.

Usage:
  python3 scripts/dev/trace_report.py            # last 10 messages
  python3 scripts/dev/trace_report.py --all
  python3 scripts/dev/trace_report.py --json
  python3 scripts/dev/trace_report.py --dir /tmp/vc-trace
"""
import argparse
import glob
import json
import math
import os
import sys
import time

DEFAULT_DIR = os.path.expanduser("~/.voice-companion/trace")


def _percentile(values, pct):
    if not values:
        return None
    ordered = sorted(values)
    idx = int(round((pct / 100.0) * (len(ordered) - 1)))
    return ordered[max(0, min(idx, len(ordered) - 1))]


def _fmt(value, digits=1):
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def _load(paths):
    records = []
    for path in paths:
        try:
            with open(path, "r", encoding="utf-8") as handle:
                for line in handle:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        record = json.loads(line)
                    except ValueError:
                        continue
                    if record.get("event") != "MessageDisplay":
                        continue
                    records.append(record)
        except OSError:
            continue
    return records


def _group(records):
    groups = {}
    for record in records:
        key = (
            record.get("session_id") or "unknown",
            record.get("turn_id") or "unknown",
            record.get("message_id") or "unknown",
        )
        groups.setdefault(key, []).append(record)
    return groups


def _summarise(key, rows):
    rows = sorted(
        rows,
        key=lambda r: (
            r.get("index") if isinstance(r.get("index"), int) else 10**9,
            r.get("hook_start") or 0,
        ),
    )
    times = [float(r.get("hook_start") or 0) for r in rows]
    gaps = [b - a for a, b in zip(times, times[1:]) if b >= a]
    durations = [float(r.get("duration_ms") or 0) for r in rows]
    indices = [r.get("index") for r in rows]
    expected = list(range(len(rows)))
    index_ok = all(isinstance(i, int) for i in indices) and sorted(indices) == expected
    final_rows = [r for r in rows if r.get("final")]
    chars = sum(int(r.get("delta_chars") or 0) for r in rows)
    return {
        "session_id": key[0],
        "turn_id": key[1],
        "message_id": key[2],
        "batches": len(rows),
        "index_ok": index_ok,
        "final_count": len(final_rows),
        "final_empty": bool(final_rows and int(final_rows[-1].get("delta_chars") or 0) == 0),
        "chars": chars,
        "first_delta": int(rows[0].get("delta_chars") or 0) if rows else 0,
        "max_delta": max((int(r.get("delta_chars") or 0) for r in rows), default=0),
        "span_s": (max(times) - min(times)) if times else 0.0,
        "gap_p50_ms": (_percentile(gaps, 50) or 0.0) * 1000.0,
        "gap_p95_ms": (_percentile(gaps, 95) or 0.0) * 1000.0,
        "hook_p50_ms": _percentile(durations, 50),
        "hook_p95_ms": _percentile(durations, 95),
        "hook_max_ms": max(durations) if durations else None,
        "started": min(times) if times else 0.0,
        "ended": max(times) if times else 0.0,
        "async": all(bool(r.get("async")) for r in rows),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", default=DEFAULT_DIR)
    parser.add_argument("--file", action="append", default=[])
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    paths = args.file or sorted(glob.glob(os.path.join(os.path.expanduser(args.dir), "*.jsonl")))
    records = _load(paths)
    if not records:
        print(f"No trace records in {os.path.expanduser(args.dir)}")
        print("MessageDisplay hooks fire only in interactive sessions. Start a new session after installing the hook.")
        return 0

    summaries = [_summarise(key, rows) for key, rows in _group(records).items()]
    summaries.sort(key=lambda s: s["ended"], reverse=True)
    shown = summaries if args.all else summaries[: max(0, args.limit)]

    if args.json:
        print(json.dumps({"files": len(paths), "messages": len(summaries), "shown": shown}, indent=2))
        return 0

    print(f"{len(paths)} session file(s), {len(records)} batch records, {len(summaries)} message(s)")
    print()
    header = (
        f"{'started':<9} {'batches':>7} {'idx':>4} {'final':>5} {'chars':>7} "
        f"{'span_s':>7} {'gap50':>7} {'gap95':>7} {'hook50':>7} {'hook95':>7} "
        f"{'async':>5} {'first':>6} {'max':>6}  message"
    )
    print(header)
    print("-" * len(header))
    for summary in shown:
        started = time.strftime("%H:%M:%S", time.localtime(summary["started"]))
        print(
            f"{started:<9} {summary['batches']:>7} "
            f"{'ok' if summary['index_ok'] else 'BAD':>4} "
            f"{summary['final_count']:>5} {summary['chars']:>7} "
            f"{summary['span_s']:>7.1f} {summary['gap_p50_ms']:>7.0f} {summary['gap_p95_ms']:>7.0f} "
            f"{_fmt(summary['hook_p50_ms']):>7} {_fmt(summary['hook_p95_ms']):>7} "
            f"{'yes' if summary['async'] else 'no':>5} "
            f"{summary['first_delta']:>6} {summary['max_delta']:>6}  "
            f"{(summary['message_id'] or '')[:8]}"
        )

    print()
    multi = [s for s in summaries if s["batches"] > 1]
    print(f"Messages with more than one batch: {len(multi)}/{len(summaries)}")
    if multi:
        spans = [s["span_s"] for s in multi]
        firsts = [s["first_delta"] for s in multi]
        print(
            f"  multi-batch span: p50={_fmt(_percentile(spans, 50))}s "
            f"p95={_fmt(_percentile(spans, 95))}s; "
            f"first batch chars p50={_fmt(_percentile(firsts, 50))}"
        )
    if any(s["final_count"] != 1 for s in summaries):
        print("WARNING: at least one message does not have exactly one final batch.")
    if any(not s["index_ok"] for s in summaries):
        print("WARNING: at least one message has non-contiguous or duplicate batch indices.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

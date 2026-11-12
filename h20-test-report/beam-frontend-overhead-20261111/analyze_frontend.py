"""Attribute the residual Outside time to frontend CPU spans.

Reads one beam_frontend_overhead output directory: ``summary.json`` for the
paired E2E/Forward/Outside rows, plus ``frontend-probe/*.json`` for the
zero-sync frontend spans recorded in the serving process.

The control RPC drains once after warmup and once after the measured samples,
so each cell yields two files: a short warmup file and a full measurement
file. Only measurement files are analysed, matched to cells in wire order.

Spans nest:

    execute                         <- gRPC handler envelope
      build_batch
      submit_once
      wait_final                    <- includes every CUDA interval
      build_response
      close

``wait_final`` is reported both gross and net of the paired Forward time,
because the CUDA intervals sit inside it. Everything else is a leaf.

Usage: python analyze_frontend.py <out-dir> [default|binary]
"""

import glob
import json
import os
import statistics
import sys

MS = 1e6
LEAVES = ("build_batch", "submit_once", "build_response", "close")


def load_groups(out_dir):
    """Return measurement groups (row lists) in drain order."""
    groups = []
    for path in sorted(glob.glob(os.path.join(out_dir, "frontend-probe", "*.json"))):
        with open(path) as handle:
            rows = json.load(handle)
        if rows:
            groups.append(rows)
    if not groups:
        return []
    largest = max(len(g) for g in groups)
    # Warmup groups are an order of magnitude shorter than measurement groups.
    return [g for g in groups if len(g) >= largest * 0.9]


def span_totals(spans):
    totals = {}
    for name, t0, t1 in spans:
        totals[name] = totals.get(name, 0.0) + (t1 - t0) / MS
    return totals


def line(label, values, note=""):
    values = sorted(values)
    n = len(values)
    if not n:
        return
    p99 = values[min(n - 1, int(n * 0.99))]
    print(
        f"{label:22s} {statistics.mean(values):9.3f} "
        f"{values[n // 2]:9.3f} {p99:9.3f}  {note}"
    )


def main():
    out_dir = sys.argv[1]
    wire = sys.argv[2] if len(sys.argv) > 2 else "default"
    cell = f"L4097-B4-N1000-{wire}"

    summary = json.load(open(os.path.join(out_dir, "summary.json")))
    groups = load_groups(out_dir)
    if not groups:
        raise SystemExit(f"no measurement groups in {out_dir}/frontend-probe")
    index = 0 if wire == "default" else 1
    if index >= len(groups):
        raise SystemExit(f"only {len(groups)} measurement group(s)")
    rows = [span_totals(row["spans"]) for row in groups[index]]

    samples = [s for s in summary["samples"] if s["cell"] == cell]
    e2e = [s["e2e_ms"] for s in samples]
    forward = [sum(seg["ms"] for seg in s["segments"]) for s in samples]

    print(f"cell={cell}  frontend rows={len(rows)}  paired samples={len(e2e)}")
    print()
    print(f"{'span':22s} {'mean':>9s} {'p50':>9s} {'p99':>9s}")
    line("execute (gross)", [r.get("execute", 0.0) for r in rows], "gRPC envelope")
    for name in LEAVES:
        line(name, [r.get(name, 0.0) for r in rows])
    wait = [r.get("wait_final", 0.0) for r in rows]
    line("wait_final (gross)", wait, "includes all CUDA intervals")

    n = min(len(wait), len(forward))
    net_wait = [wait[i] - forward[i] for i in range(n)]
    line("wait_final (net)", net_wait, "minus paired Forward")

    exec_gross = [r.get("execute", 0.0) for r in rows]
    residual = []
    for i in range(min(len(wait), len(exec_gross))):
        leaves = sum(rows[i].get(name, 0.0) for name in LEAVES)
        # execute = leaves + wait_final(gross) + residual; the CUDA intervals
        # live inside wait_final, so gross (not net) is what closes the loop.
        residual.append(exec_gross[i] - leaves - wait[i])
    print()
    line("execute residual", residual, "gross - leaves - wait_final(gross)")
    print()
    print(f"client E2E mean            {statistics.mean(e2e):9.3f}")
    print(
        f"client - execute           "
        f"{statistics.mean(e2e) - statistics.mean(exec_gross):9.3f}  <- RPC encode/transport + IPC boundary"
    )


if __name__ == "__main__":
    main()

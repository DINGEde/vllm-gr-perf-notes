"""Segment table for every cell of a beam_frontend_overhead summary."""

import json
import statistics
import sys

data = json.load(open(sys.argv[1]))
header = f"{'cell':30s} {'e2e':>7s} {'fwd':>7s} {'out':>6s} |"
for stage in range(3):
    for kind in ("execute", "sample"):
        header += f" s{stage}{kind[:3]:>4s}"
print(header)
for cell in data["cells"]:
    rows = [s for s in data["samples"] if s["cell"] == cell["tag"]]
    means = cell["means"]
    segments = [statistics.mean(row["segments"][i]["ms"] for row in rows) for i in range(6)]
    line = (
        f"{cell['tag']:30s} {means['e2e_ms']:7.2f} {means['forward_ms']:7.2f} "
        f"{means['outside_ms']:6.2f} |"
    )
    for value in segments:
        line += f" {value:8.2f}"
    print(line)

"""Print the beam_frontend_overhead summary rows as a compact table."""

import json
import sys

path = sys.argv[1]
data = json.load(open(path))
print("status", data.get("status"), "cells", len(data.get("cells", [])))
print(f"{'cell':34s} {'outside_mean':>13s} {'outside_p99':>12s} {'fwd_mean':>9s} {'e2e_mean':>9s}")
for cell in data.get("cells", []):
    means = cell["means"]
    p99s = cell["p99s"]
    print(
        f"{cell['tag']:34s} "
        f"{means['outside_ms']:13.3f} {p99s['outside_ms']:12.3f} "
        f"{means['forward_ms']:9.3f} {means['e2e_ms']:9.3f}"
    )

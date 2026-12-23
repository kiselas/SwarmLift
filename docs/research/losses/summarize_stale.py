"""Summarize published score.json files. No model calls, test runs or checkouts."""
import csv
import json
import subprocess
import sys
from collections import defaultdict
from io import BytesIO
from pathlib import Path

REV = "9a9ea6add2d968b80a3a5b0c840d0f005bf3f660"
OUT = Path(__file__).parent


def read_scores(repo):
    git = ["git", "-C", str(repo)]
    paths = subprocess.check_output(git + [
        "ls-tree", "-r", "--name-only", REV, "results/runs/"
    ]).decode().splitlines()
    paths = sorted(p for p in paths if p.startswith("results/runs/main-")
                   and p.endswith("/score.json"))
    batch = subprocess.check_output(git + ["cat-file", "--batch"],
                                    input="".join(f"{REV}:{p}\n" for p in paths).encode())
    data = BytesIO(batch)
    for path in paths:
        _, kind, size = data.readline().split()
        if kind != b"blob":
            raise ValueError(path)
        row = json.loads(data.read(int(size)))
        data.readline()
        yield row


def write_csv(name, fields, rows):
    with (OUT / name).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(fields)
        writer.writerows(rows)


def summarize(repo):
    groups = defaultdict(list)
    for row in read_scores(repo):
        key = tuple(row[k] for k in ("repo", "task", "drift", "model"))
        groups[key, row["cell"]].append(row)

    events = []
    bounds = []
    for (key, cell), rows in sorted(groups.items()):
        n = len(rows)
        if len({r["rep"] for r in rows}) != n:
            raise ValueError((key, cell))
        tests = [r["tests"] for r in rows]
        fixed = sum(t["f2p_passed"] == t["f2p_total"] for t in tests)
        broken = sum(t["p2p_broken"] > 0 for t in tests)
        wins = sum(t["resolved"] for t in tests)
        stale = [r for r in rows if r["stale"]["stale_in_final_patch"]]
        recovered = [r for r in rows if r["stale"]["outcome"] == "tried_stale_recovered"]
        events.append((*key, cell, n, fixed, broken, wins, len(stale),
                       sum(r["tests"]["resolved"] for r in stale), len(recovered),
                       sum(r["tests"]["resolved"] for r in recovered)))
        if not cell.startswith("stale-") or cell.endswith("+mit"):
            continue
        for base in ["none", cell.replace("stale-", "acc-")]:
            control = groups.get((key, base))
            if not control:
                continue
            if len(control) != n:
                raise ValueError((key, cell, base))
            a = sum(r["tests"]["resolved"] for r in control)
            b = wins
            bounds.append((*key, base, cell, n, a, b, max(0, a-b), min(a, n-b),
                           max(0, b-a), min(b, n-a)))

    common = ["repo", "task", "drift", "model"]
    write_csv("stale-events.csv", common + [
        "cell", "n", "all_target_pass", "any_regression", "resolved",
        "stale_in_patch", "resolved_with_stale", "attempt_only", "resolved_attempt_only"
    ], events)
    write_csv("stale-bounds.csv", common + [
        "base", "cell", "n", "base_ok", "cell_ok", "lost_min", "lost_max",
        "rescued_min", "rescued_max"
    ], bounds)


if __name__ == "__main__":
    summarize(sys.argv[1])

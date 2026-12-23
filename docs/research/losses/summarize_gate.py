"""Tabulate published SWE-Gate evaluations without reading or executing patch code."""
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
import csv
import json
from itertools import permutations
from pathlib import Path
from urllib.request import urlopen

REV = "5f303b30dd53af3499d05558cfd82eda641be22b"
ROOT = f"https://raw.githubusercontent.com/DeepSoftwareAnalytics/SWE-Gate/{REV}/data/model_predictions"
MODELS = ["gpt-5.5", "gpt-5.4-mini", "deepseek-v4-flash", "gpt-4o-mini"]
OUT = Path(__file__).parent


def read(key):
    condition, model = key
    result = {}
    with urlopen(f"{ROOT}/{condition}_constraints/{model}.jsonl", timeout=40) as stream:
        for line in stream:
            row = json.loads(line)
            identity = (row["repo_id"], row["instance_id"])
            ev = row["evaluation"]
            if identity in result or ev["both_passed"] != bool(
                    ev["functional_test_passed"] and ev["constraint_test_passed"]):
                raise ValueError((key, identity))
            result[identity] = ("J" if ev["both_passed"] else
                                "F" if ev["functional_test_passed"] else "X")
    return key, result


def summarize():
    keys = [(c, m) for m in MODELS for c in ("no", "with")]
    with ThreadPoolExecutor(max_workers=4) as pool:
        data = dict(pool.map(read, keys))
    ids = sorted(data[keys[0]])
    if len(ids) != 303 or any(sorted(v) != ids for v in data.values()):
        raise ValueError("Incompatible task sets")
    with (OUT / "gate-paired.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(["repo", "instance_id"] + [f"{m}_{c}" for c, m in keys])
        for identity in ids:
            writer.writerow([*identity, *(data[k][identity] for k in keys)])
    with (OUT / "gate-matrix.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        pairs = [a + b for a in "XFJ" for b in "XFJ"]
        writer.writerow(["model", *pairs])
        for m in MODELS:
            counts = Counter(data["no", m][i] + data["with", m][i] for i in ids)
            writer.writerow([m, *(counts[k] for k in pairs)])

    # A retrospective ceiling and a fixed selector. No access to J versus F at selection.
    with (OUT / "gate-order.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(["condition", "priority", "no_functional", "only_functional",
                         "mixed", "available_joint", "selected_joint", "missed_joint"])
        for c in ("no", "with"):
            for order in permutations(MODELS):
                pools = [[data[c, m][i] for m in order] for i in ids]
                none = sum(set(p) == {"X"} for p in pools)
                available = sum("J" in p for p in pools)
                mixed = sum("J" in p and "F" in p for p in pools)
                selected = sum(next((x for x in p if x != "X"), "X") == "J" for p in pools)
                writer.writerow([c, " ".join(order), none, len(ids)-none-available,
                                 mixed, available, selected, available-selected])


if __name__ == "__main__":
    summarize()

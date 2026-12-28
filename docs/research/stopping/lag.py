"""Replay fixed stopping rules on per-step archive grades, without reading chat or patch text."""
from collections import Counter
import csv
from pathlib import Path
import pyarrow.parquet as pq
from inputs import CACHE, HERE, sources


def runs(files):
    for folder in sorted({p.parent for p in files}):
        rows = pq.read_table(folder/"trajectories.parquet", columns=[
            "instance_id","stop","first_correct","step_patch_ids","resolved",
            "final_patch_id","finished"]).to_pylist()
        labels = {(r["instance_id"], r["patch_id"]):r["resolved"]
                  for r in pq.read_table(folder/"patches.parquet",
                  columns=["instance_id","patch_id","resolved"]).to_pylist()}
        for r in rows:
            key, n, seq = r["instance_id"], r["stop"], r["step_patch_ids"]
            assert len(seq) in (n-1,n)
            def grade(p):
                return int(labels[key,p]) if p else 0
            final = int(r["resolved"])
            assert grade(r["final_patch_id"]) == final
            first = next((i for i,p in enumerate(seq,1) if grade(p)), n if final else None)
            assert first == r["first_correct"]
            chosen = {"natural": (n,final), "hindsight": (first,1) if first else (n,final)}
            # Only states strictly before the natural end can change an outcome.
            for k in (3,5,10,15,20,30):
                age, last = 0, None
                for i,p in enumerate(seq[:n-1],1):
                    age = age+1 if p and p == last else 0
                    last = p
                    if age >= k:
                        chosen[f"stable_{k}"] = (i,grade(p))
                        break
                else:
                    chosen[f"stable_{k}"] = (n,final)
            for k in (20,40,60,80,100):
                chosen[f"cap_{k}"] = (k,grade(seq[k-1])) if k < n else (n,final)
            yield folder.name, key, n, final, r["finished"], chosen


def main():
    data = list(runs(sources("lag")))
    assert len(data) == 2400
    rows = []
    for split in ["all","exclude_multilingual","finished_only",*sorted({x[0] for x in data})]:
        group = [r for r in data if split in ("all",r[0]) or
                 (split == "exclude_multilingual" and "multilingual" not in r[0]) or
                 (split == "finished_only" and r[4])]
        for policy in group[0][-1]:
            stats = Counter()
            for _, _, n, final, _, choices in group:
                step, passed = choices[policy]
                stats.update({"steps":n,"saved":n-step,"early":int(step<n),"natural":final,
                              "selected":passed,"lost":max(0,final-passed),"saved_fix":max(0,passed-final)})
            s = stats
            penalty = s["lost"]-s["saved_fix"]
            rows.append([split,policy,len(group),s["natural"],s["steps"],s["early"],s["saved"],
                         round(100*s["saved"]/s["steps"],4),s["selected"],s["lost"],s["saved_fix"],
                         round(s["saved"]/penalty,3) if penalty > 0 else ""])
    with (HERE/"lag.csv").open("w",encoding="utf-8",newline="") as file:
        w = csv.writer(file,lineterminator="\n")
        w.writerow("split rule n final_pass steps earlier saved_steps saved_pct chosen_pass lost rescued steps_per_net_loss".split())
        w.writerows(rows)


if __name__ == "__main__":
    main()

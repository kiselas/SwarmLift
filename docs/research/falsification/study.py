"""Replay decisions from archived CodeRM outputs. Does not import or execute candidate programs."""
import csv
import json
import math
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean, stdev
from urllib.request import urlopen
from reduce import CACHE, TESTS, LIMIT, digest

HERE = Path(__file__).resolve().parent


def read():
    labels, logs = {}, {}
    with (HERE / "sources.csv").open(encoding="utf-8") as infile:
        for record in csv.DictReader(infile):
            path = CACHE / record["path"]
            if not path.exists() and record["url"]:
                path.parent.mkdir(exist_ok=True, parents=True)
                with urlopen(record["url"], timeout=120) as stream:
                    path.write_bytes(stream.read())
            if digest(path) != record["sha256"]:
                raise ValueError(path)
            if path.suffix == ".jsonl":
                ds = path.parent.name
                gen = path.stem[4:].rsplit("_", 2)[0]
                lab = {}
                with path.open(encoding="utf-8") as f:
                    for line in f:
                        r = json.loads(line)
                        task = str(r["task_id"])
                        answers = r["solutions"][:LIMIT]
                        assert len(answers) == LIMIT and task not in lab
                        assert all(s.get("sol_id", i) == i for i, s in enumerate(answers))
                        status = [s.get("plus_status", s.get("result")) for s in answers]
                        assert set(status) <= {"pass", "fail", "timeout"}
                        lab[task] = [s == "pass" for s in status]
                labels[ds, gen] = lab
            else:
                ds, pair = path.stem.split("__")
                gen, judge = pair[:-3].split("_sol_")
                logs[ds, gen, judge] = path
    assert len(labels) == 12 and len(logs) == 24
    return labels, logs


def load(path):
    data = defaultdict(lambda: [0]*LIMIT)
    seen = defaultdict(set)
    with path.open(encoding="utf-8") as f:
        for task, i, j, result in csv.reader(f):
            i, j = int(i), int(j)
            assert result in {"pass", "fail"} and 0 <= i < LIMIT and 0 <= j < TESTS
            assert (i, j) not in seen[task]
            seen[task].add((i,j))
            data.setdefault(task, [0]*LIMIT)  # Keep tasks where every generated test rejects every program.
            if result == "pass":
                data[task][i] |= 1 << j
    assert all(len(s) == TESTS*LIMIT for s in seen.values())
    return data


def vote(masked, simple=False):
    # CodeRM-style tie rule: strongest passing count, then most common test signature.
    best = max(map(int.bit_count, masked))
    leaders = [i for i, x in enumerate(masked) if x.bit_count() == best]
    if simple or len(leaders) == 1 or best == 0:
        return leaders
    freq = Counter(masked[i] for i in leaders)
    n = max(freq.values())
    return [i for i in leaders if freq[masked[i]] == n]


def probability(ids, gold):
    return sum(gold[i] for i in ids) / len(ids)


def replay(x, y, start, k, simple=False):
    mask = sum(1 << ((start+j) % TESTS) for j in range(k))
    extra = 1 << ((start+k) % TESTS)
    prev = [v & mask for v in x]
    ids = vote(prev[:10], simple)
    base = probability(ids, y)
    more = probability(vote(prev, simple), y)
    again = probability(vote([v & (mask|extra) for v in x[:10]], simple), y)
    keep = [i for i in ids if x[i] & extra]
    restrict = probability(keep, y) if keep else base
    state = ("all_pass" if all(v == mask for v in prev[:10]) else
             "all_zero" if not any(prev[:10]) else
             "one_leader" if len(ids) == 1 else "other_tie")
    exists = int(any(y[:10]))
    split = int(0 < len(keep) < len(ids))
    good = sum(y[i] for i in ids)
    bad = len(ids) - good
    good_kept = sum(y[i] for i in keep)
    bad_kept = len(keep) - good_kept
    # Conditional on a random old leader, it is discarded only if a survivor exists.
    lost = (good - good_kept) / len(ids) if keep else 0
    removed = (bad - bad_kept) / len(ids) if keep else 0
    return state, (base, again, more, restrict, exists, int(any(y)),
                   int(not exists and any(y)), more if not exists else 0,
                   max(0, again-base), max(0, base-again), split, lost, removed,
                   int(all(y[:10])), int(0 < sum(y[:10]) < 10),
                   int(len(keep) == 0), int(len(keep) == len(ids)))


NAMES = ("base plus_suite plus_ten filter_only oracle10 oracle20 new_coverage converted_new "
         "gain_mass loss_mass split discarded_good discarded_bad all_correct mixed no_survivor all_survive").split()


def save(file, header, rows):
    with (HERE / file).open("w", encoding="utf-8", newline="") as out:
        w = csv.writer(out, lineterminator="\n")
        w.writerow(header)
        w.writerows(rows)


def main():
    labels, paths = read()
    data = {key: load(f) for key, f in paths.items()}
    common = {ds: set.intersection(*(set(m) for key, m in data.items() if key[0] == ds))
              for ds, _ in labels}
    counts = []
    grouped = defaultdict(list)
    task_delta = defaultdict(list)
    for (ds, gen, judge), matrix in sorted(data.items()):
        truth = labels[ds, gen]
        assert set(matrix) <= set(truth)
        counts.append([ds, gen, judge, len(truth), len(matrix), len(common[ds]),
                       len(matrix)*LIMIT*TESTS, sum(v.bit_count() for x in matrix.values() for v in x)])
        for task, x in matrix.items():
            y = truth[task]
            for k in (1, 3, 10):
                for start in range(TESTS):
                    state, row = replay(x, y, start, k)
                    keys = [("all", "all"), ("dataset",ds), ("generator",gen),
                            ("judge",judge), ("state",state), ("cell", f"{ds}/{gen}/{judge}")]
                    if not any(x):
                        keys.append(("retrospective", "zero_of_240"))
                    else:
                        keys.append(("retrospective", "any_of_240"))
                    if ds != "livecodebench":
                        keys.append(("functions", "all"))
                        keys.append(("functions", state))
                    if task in common[ds]:
                        keys.extend([("balanced","all"), ("balanced",ds)])
                    if start == 0:
                        keys.append(("fixed","first"))
                    for key in keys:
                        grouped[k, *key].append(row)
                    task_delta[k, ds, task].append(row[1]-row[2])
                    if k == 1 or start == 0:
                        _, reverse = replay(x[10:]+x[:10], y[10:]+y[:10], start, k)
                        grouped[k,"reverse","all" if k == 1 else "first"].append(reverse)
                    if k > 1:
                        _, alt = replay(x,y,start,k,True)
                        grouped[k,"tie","uniform"].append(alt)
    assert sum(r[4] for r in counts) == 5618 and len(common["livecodebench"]) == 106
    save("coverage.csv", "dataset gen judge available matched common pairs passed".split(), counts)
    rows = []
    for (k, kind, value), group in sorted(grouped.items()):
        av = [sum(col)/len(group) for col in zip(*group)]
        rows.append([k, kind, value, len(group), *[round(v,8) for v in av],
                     round(100*(av[1]-av[2]),5)])
    save("policies.csv", ["initial","group","value","replays",*NAMES,"suite_minus_ten_pp"], rows)
    per_task = [(k,ds,t,len(l),round(100*mean(l),6)) for (k,ds,t),l in sorted(task_delta.items())]
    save("task_deltas.csv", ["initial","dataset","task","replays","suite_minus_ten_pp"], per_task)
    summary = []
    for k in (1,3,10):
        for ds in ["all", *sorted(common)]:
            v = [pt[4] for pt in per_task if pt[0]==k and ds in ("all",pt[1])]
            margin = 1.96*stdev(v)/math.sqrt(len(v))
            summary.append([k,ds,len(v),sum(x>0 for x in v),sum(x<0 for x in v),v.count(0),
                            round(mean(v),5),round(mean(v)-margin,5),round(mean(v)+margin,5)])
    save("tasks.csv", "initial group tasks positive negative tie mean_pp lo95 hi95".split(),summary)


if __name__ == "__main__":
    main()

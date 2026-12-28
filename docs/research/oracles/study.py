"""Reanalyse archived labels. Python 3.10+, no code from the datasets is run."""
import csv
import hashlib
import io
import json
import sys
import urllib.request
import zipfile
from collections import Counter, defaultdict
from math import comb
from pathlib import Path

HERE = Path(__file__).resolve().parent
CACHE = Path(".work/oracles")
PASS, ABS, UT, BOTH = "11", "01", "10", "00"
CODES = (PASS, ABS, UT, BOTH)
KINDS = ("coupled1", "coupled2", "in_scope", "contested", "env", "unrated")


def write(name, header, rows):
    with (HERE / name).open("w", newline="", encoding="utf-8") as file:
        w = csv.writer(file, lineterminator="\n")
        w.writerow(header.split())
        w.writerows(rows)


def read(path):
    with path.open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def sources():
    files = {}
    for item in read(HERE / "sources.csv"):
        path = CACHE / item["cache_file"]
        if path.suffix == ".parquet" and "--cases" not in sys.argv:
            continue
        if path.exists():
            data = path.read_bytes()
        else:
            req = urllib.request.Request(item["url"], headers={"User-Agent": "SwarmLift-open-data"})
            with urllib.request.urlopen(req, timeout=90) as response:
                data = response.read()
        if hashlib.sha256(data).hexdigest() != item["sha256"]:
            raise ValueError(f"Unexpected digest for {path.name}")
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        files[path.name] = path
    return files


def cases(path):
    # Optional verification of the literal predicates used in the two case studies.
    import pyarrow.parquet as pq
    def task(key):
        return pq.read_table(path, columns=["problem_statement", "test_patch", "original_test_patch"],
                             filters=[("instance_id", "=", key)]).to_pylist()[0]

    sym = task("sympy__sympy-11618")
    assert "sqrt(5)" in sym["problem_statement"]
    assert "(a - x)**2" in sym["test_patch"] and "p3.distance(p2) == expected" in sym["test_patch"]
    sk = task("scikit-learn__scikit-learn-14983")
    assert "n_splits=5, n_repeats=10" in sk["problem_statement"]
    assert "n_repeats=6, n_splits=2" in sk["original_test_patch"]
    assert "avoid strict ordering" in sk["test_patch"]


def ratings(files):
    with zipfile.ZipFile(files["op.zip"]) as z:
        rows = csv.DictReader(io.StringIO(z.read("samples_with_3_annotations_public.csv").decode()))
        by_task = defaultdict(list)
        for r in rows:
            by_task[r["instance_id"]].append(r)
    assert len(by_task) == 1699 and all(len(rr) == 3 for rr in by_task.values())
    confident = {}
    for item in read(files["66.csv"]):
        t = item["task_id"]
        team = by_task[t]
        assert len({r["user_id"] for r in team}) == 3
        assert all(r["annotator_confidence"] == "5" and r["underspecified"] == "0.0" and
                   r["false_negative"] == "0.0" and r["other_major_issues"] in ("0.0", "")
                   for r in team)
        confident[t] = item["review_status"], sum(not r["other_major_issues"] for r in team)
    assert len(confident) == 66 and sum(n for _, n in confident.values()) == 1
    return confident


def analyse(files):
    high = ratings(files)
    entries = read(files["entries.csv"])
    audits = {r["instance_id"]: r for r in read(files["task_verdicts.csv"])}
    kind = {t: r["class"] + r["kind"] for t, r in audits.items()}
    check = json.loads(files["spotcheck_letters.json"].read_text(encoding="utf-8"))
    votes = {t: sum(a[j] == "C" for a in check["annotators"].values())
             for j, t in enumerate(check["tasks"])}
    assert len(entries) == len({(e["system"], e["instance_id"]) for e in entries}) == 39133
    assert len(audits) == 305
    total, complete, distinct = Counter(), defaultdict(Counter), {}
    flow = Counter()
    for e in entries:
        t, h = e["instance_id"], e["sha"]
        total[t] += 1
        a, b, c = (e["label_" + k] for k in ("official", "hardened", "utboost"))
        flow[a or "-", b or "-", c or "-"] += 1
        if a != "1" or not b or not c:
            continue
        complete[t][b+c] += 1
        assert h and distinct.setdefault((t, h), b+c) == b+c
    unique = defaultdict(Counter)
    for (t, _), code in distinct.items():
        unique[t][code] += 1
    assert len(distinct) == 28985 and len(complete) == 446
    write("flow.csv", "original abs utboost entries", [(*k, v) for k, v in sorted(flow.items())])
    rows = []
    for t in sorted(total.keys() | high.keys()):
        counts = unique.get(t, Counter())
        counts_raw = complete.get(t, Counter())
        rows.append([t, *high.get(t, ("", "")), total[t], counts_raw.total(),
                     counts.total(), *[counts[k] for k in CODES], kind.get(t, "unrated"),
                     audits.get(t, {}).get("read_set", ""), votes.get(t, "")])
    write("tasks.csv", "task status66 missing_other entries matched unique pass abs_only ut_only both audit round votes_c_of_5", rows)

    summaries = []
    for unit, groups in [("entry", complete), ("patch", unique)]:
        for group, subset in [("all", set(groups)), ("confident", set(high)),
                              ("strict", {t for t, (_, missing) in high.items() if not missing})]:
            for code in CODES:
                tasks = [t for t in subset if t in groups and groups[t][code]]
                cls = Counter()
                for t in tasks:
                    cls[kind.get(t, "unrated")] += groups[t][code]
                summaries.append([unit, group, code, len(tasks), cls.total(), *[cls[x] for x in KINDS]])
    write("overlap.csv", "unit group pass_abs_ut tasks observations " + " ".join(KINDS), summaries)

    # Count tasks, with at least one matched ABS rejection, once regardless of popularity.
    bucket_rows = []
    scopes = {"all": set(unique), "rest": {t for t, a in audits.items() if a["read_set"] == "rest"}}
    for scope, keys in scopes.items():
        for minimum in (1, 5, 10, 20):
            buckets = defaultdict(Counter)
            for t in sorted(keys & unique.keys()):
                row = unique[t]
                n, fail = row.total(), row[ABS]+row[BOTH]
                if n < minimum or not fail:
                    continue
                band = ("unanimous" if fail == n else "90_to_lt100" if 10*fail >= 9*n
                        else "50_to_lt90" if 2*fail >= n else "10_to_lt50" if 10*fail >= n
                        else "gt0_to_lt10")
                buckets[band][kind[t]] += 1
            for band, counts in sorted(buckets.items()):
                bucket_rows.append([scope, minimum, band, counts.total(), *[counts[x] for x in KINDS]])
    write("rejection.csv", "scope min_unique percent tasks " + " ".join(KINDS), bucket_rows)
    dependence = []
    for unit, groups in [("entry", complete), ("patch", unique)]:
        for omitted in ["none"] + sorted({t.split("__")[0] for t in groups}):
            subset = [v for t, v in groups.items() if t.split("__")[0] != omitted]
            aggregate = Counter()
            def expected(row):
                return (row[ABS]+row[BOTH])*(row[UT]+row[BOTH])/row.total()
            for v in subset:
                aggregate.update(v)
            dependence.append([unit, omitted, len(subset), aggregate.total(),
                               sum(v[UT]+v[BOTH] > 0 for v in subset), aggregate[BOTH],
                               round(expected(aggregate), 5), round(sum(map(expected, subset)), 5)])
    write("dependence.csv", "unit omitted tasks n tasks_ut_fails observed_both global_expected within_task_expected", dependence)
    sampling(unique, kind, scopes)


def sampling(unique, kind, scopes):
    """Expected mix of flagged tasks when sampling k distinct texts per task."""
    rows, robustness, priority = [], [], []
    for scope, keys in scopes.items():
        cohort = [t for t in sorted(keys & unique.keys()) if unique[t].total() >= 10]
        for k in (1, 2, 3, 5, 10):
            # Match expected reviews using only the number of ABS-only rejections.
            # Estimate score frequencies across tasks, without using the target label.
            sizes, targets = Counter(), Counter()
            for t in cohort:
                n, m = unique[t].total(), unique[t][ABS]
                for hits in range(k + 1):
                    prob = comb(m, hits)*comb(n-m, k-hits)/comb(n, k)
                    sizes[hits] += prob
                    if kind.get(t) == "coupled1":
                        targets[hits] += prob
            for pct in (5, 10, 20):
                quota = len(cohort) * pct / 100
                remaining = quota
                found = 0.
                for hits in range(k, -1, -1):
                    if not sizes[hits]:
                        continue
                    fraction = min(1., remaining / sizes[hits])
                    found += targets[hits] * fraction
                    remaining -= fraction * sizes[hits]
                    if remaining <= 1e-8:
                        break
                priority.append([scope, k, pct, round(quota, 3), hits, round(fraction, 6),
                                 round(found, 5), round(found/quota, 6),
                                 round(targets.total()*pct/100, 5)])
            for rule in ("all", "any"):
                weights = {}
                for t in cohort:
                    n, m = unique[t].total(), unique[t][ABS]
                    denom = comb(n, k)
                    weights[t] = (comb(m, k) / denom if rule == "all"
                                  else 1 - comb(n-m, k) / denom)
                by_class = Counter()
                for t, p in weights.items():
                    by_class[kind.get(t, "unrated")] += p
                assert not by_class["unrated"]
                total = sum(weights.values())
                base = sum(kind.get(t) == "coupled1" for t in cohort)
                rows.append([scope, k, rule, len(cohort), base, round(total, 5),
                             *[round(by_class[x], 5) for x in KINDS],
                             round(by_class["coupled1"]/total, 6), round(by_class["coupled1"]/base, 6)])
                if rule == "all":
                    for repo in sorted({t.split("__")[0] for t in cohort}):
                        others = [t for t in cohort if t.split("__")[0] != repo]
                        alerts = sum(weights[t] for t in others)
                        target = sum(weights[t] for t in others if kind.get(t) == "coupled1")
                        robustness.append([scope, k, repo, len(others), round(alerts, 5),
                                           round(target / alerts, 6) if alerts else ""])
    write("priority.csv", "scope k pct quota cutoff random_fraction expected_type1 type1_share random_baseline", priority)
    write("sampling.csv", "scope k trigger tasks type1_tasks flagged " + " ".join(KINDS) +
          " type1_share type1_coverage", rows)
    write("leave_one_out.csv", "scope k omitted tasks flagged type1_share", robustness)


if __name__ == "__main__":
    files = sources()
    if "--cases" in sys.argv:
        cases(files["abs.parquet"])
    analyse(files)

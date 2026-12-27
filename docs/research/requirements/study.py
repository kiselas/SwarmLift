"""Recompute published-label summaries only. Python >=3.10, standard library."""
import csv
import hashlib
import json
import re
import sys
import urllib.request
import zipfile
from collections import Counter, defaultdict
from io import BytesIO
from math import comb, prod
from pathlib import Path
from statistics import mean
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parent
CACHE = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(".work/requirements")


def write(name, columns, rows):
    with (ROOT / name).open("w", newline="", encoding="utf-8") as out:
        w = csv.writer(out, lineterminator="\n")
        w.writerow(columns.split())
        w.writerows(rows)


def archive(record):
    with (ROOT / "sources.csv").open(encoding="utf-8") as src:
        item = next(r for r in csv.DictReader(src) if r["record"] == record)
    path = CACHE / (record + ".zip")
    if not path.exists():
        CACHE.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(item["url"], timeout=120) as stream:
            data = stream.read()
        if hashlib.sha256(data).hexdigest() != item["sha256"]:
            raise ValueError(record)
        path.write_bytes(data)
    if hashlib.sha256(path.read_bytes()).hexdigest() != item["sha256"]:
        raise ValueError(path)
    return zipfile.ZipFile(path)


def random_panel(vectors, k):
    """Mean intersection over k distinct columns, observed and permuted within column."""
    m = len(vectors[0])
    observed = mean(comb(sum(v), k) for v in vectors) / comb(m, k)
    # Elementary symmetric sum of individual rates. No Monte Carlo.
    poly = [1.] + [0.] * k
    for rate in map(mean, zip(*vectors)):
        for j in range(k, 0, -1):
            poly[j] += rate * poly[j-1]
    return round(observed, 6), round(poly[k] / comb(m, k), 6)


def clarify():
    z = archive("24753109")
    def read(name):
        return [json.loads(line) for line in z.read(name).splitlines() if line.strip()]

    def key(r):
        return r["task_id"], r["prompt"].strip()

    sources = defaultdict(set)
    for f in z.namelist():
        if re.search(r"/data/(humaneval|mbpp)/[^/]+\.jsonl$", f) and "test" not in f:
            for r in read(f):
                if r.get("prompt"):
                    sources[key(r)].add(Path(f).stem.split("_", 1)[1])
    reference = read(next(f for f in z.namelist() if f.endswith("/clarifications.jsonl")))
    # The raw results use the last entry for a repeated (task, text) key.
    gold = {key(r): bool(r["clarifications"]) for r in reference}
    assert sum(not r["clarifications"] for r in reference) == 192
    records = {}
    for f in sorted(z.namelist()):
        if "/docs/data/raw/" not in f or not f.endswith(".jsonl"):
            continue
        data = read(f)
        algo = data[0]["algorithm"]
        assert algo not in records and len(data) == 770
        occurrence = Counter()
        indexed = {}
        for r in data:
            assert r["algorithm"] == algo and r["model"] == "openai/gpt-4.1-mini"
            t = key(r)
            assert gold[t] == r["need_clarification"] and len(sources[t]) >= 1
            occurrence[t] += 1
            indexed[t + (occurrence[t],)] = r
        records[algo] = indexed
    base = "LLMClarification"
    keys = list(records[base])
    assert len(records) == 25 and all(v.keys() == records[base].keys() for v in records.values())
    assert len(gold) == 768 and len({t[0] for t in keys}) == 90

    def asked(a, t):
        return bool(records[a][t]["clarification_history"])

    def high(a, t):
        return any(e[2] == "3" for e in records[a][t]["clarification_history"])

    def passed(a, t):
        return records[a][t]["success"]

    def cost(a, t):
        r = records[a][t]
        return r["prompt_cost"] + r["clarification_cost"]

    all24 = sorted(set(records) - {base})
    selective = sorted((a for a in all24 if not all(asked(a, t) for t in keys)),
                       key=lambda a: sum(asked(a, t) for t in keys))
    assert len(selective) == 7
    pairs, limits, quality = [], [], []
    panels = []
    chance = []
    types = {t: next(iter(sources[t[:2]])) if len(sources[t[:2]]) == 1
             else "duplicate" for t in keys}
    groups = {"all": keys, "reference": [t for t in keys if gold[t[:2]]],
              "no_reference": [t for t in keys if not gold[t[:2]]],
              "mutations": [t for t in keys if types[t] not in ("original", "duplicate")],
              "contradictions": [t for t in keys if "contradictory" in types[t]],
              "reference_unique": [t for t in keys if gold[t[:2]] and types[t] != "duplicate"]}
    for kind in sorted(set(types.values())):
        groups[kind] = [t for t in keys if types[t] == kind]
    for ds in ["HumanEval", "Mbpp"]:
        groups[ds] = [t for t in groups["reference"] if t[0].startswith(ds)]
    for g, ts in groups.items():
        assert ts
        for a in [base] + selective + sorted(set(all24) - set(selective)):
            wins = sum(passed(a, t) and not passed(base, t) for t in ts)
            losses = sum(not passed(a, t) and passed(base, t) for t in ts)
            if a != base:
                b = sum(passed(base, t) for t in ts)
                ratio = sum(cost(a,t) for t in ts)/sum(cost(base,t) for t in ts)
                gap = b + wins - losses - min(2*b, len(ts))
                limits.append([g, a, len(ts), b, b+wins-losses, round(ratio, 5),
                               min(2*b, len(ts)), gap, round((wins-losses)/(len(ts)-b), 6)
                               if b < len(ts) else ""])
            pairs.append([g, a, len(ts), sum(asked(a, t) for t in ts),
                          sum(passed(a, t) for t in ts), wins, losses, wins-losses,
                          round(sum(cost(a, t) for t in ts), 6)])
        for label, team in [("least_asking_2", selective[:2]), ("least_asking_3", selective[:3]),
                            ("selective_7", selective), ("all_24", all24)]:
            silent = [[not asked(a, t) for a in team] for t in ts]
            failed = [[not passed(a, t) for a in team] for t in ts]
            none_high = [[not high(a,t) for a in team] for t in ts]
            strata = defaultdict(list)
            for t, outcome in zip(ts, failed):
                strata[t[0]].append(outcome)
            within = sum(len(v)*prod(map(mean, zip(*v))) for v in strata.values())
            quality.append([g, label, len(ts), sum(all(v) for v in none_high),
                            round(len(ts)*prod(map(mean, zip(*none_high))), 5),
                            sum(all(v) and all(f) for v, f in zip(none_high, failed)),
                            sum(not any(v) and all(f) for v, f in zip(none_high, failed)),
                            len(strata), round(within, 5)])
            panels.append([g, label, len(ts), len(set(t[0] for t in ts)),
                           sum(all(v) for v in silent), round(len(ts)*prod(map(mean,zip(*silent))), 4),
                           sum(all(v) for v in failed), round(len(ts)*prod(map(mean,zip(*failed))), 4),
                           sum(all(s) and all(f) for s, f in zip(silent, failed)),
                           sum(not any(s) and all(f) for s, f in zip(silent, failed))])
            if label in ("selective_7", "all_24"):
                for k in sorted({1, 2, 3, 5, min(10, len(team)), len(team)}):
                    chance.append([g, label, k, *random_panel(silent, k), *random_panel(failed, k)])
    standard = {t[0]: t for t in groups["original"]}
    variants = []
    for family in ("larbi_contradictory", "larbi_ambiguous", "larbi_incomplete",
                   "wu_contradictory", "akli_under-specification_us"):
        ts = groups[family]
        assert len(ts) == len({t[0] for t in ts})
        for label, team in [("direct", [base]), ("selective_7", selective), ("all_24", all24)]:
            def failed_all(t):
                return not any(passed(a, t) for a in team)
            counts = Counter((failed_all(standard[t[0]]), failed_all(t)) for t in ts)
            variants.append([family, label, len(ts), counts[False, False], counts[False, True],
                             counts[True, False], counts[True, True]])
    write("matched.csv", "family panel n both_covered lost gained neither_covered", variants)
    write("quality.csv", "group panel n none_top expected_none_top none_top_failed all_top_failed tasks expected_failed_within_task", quality)
    write("limits.csv", "group strategy n direct passed cost_ratio equal_yield_ceiling gap net_per_direct_failure", limits)
    write("strategies.csv", "group strategy n asked passed gains_vs_direct losses_vs_direct net usd", pairs)
    write("panels.csv", "group panel n tasks silent expected_silent failed expected_failed silent_failed all_asked_failed", panels)
    write("subsets.csv", "group pool k silent_rate shuffled_silent failed_rate shuffled_failed", chance)

def sheets(z, f):
    """Read only the first worksheet of a published annotation file."""
    w = zipfile.ZipFile(BytesIO(z.read(f)))
    strings = []
    if "xl/sharedStrings.xml" in w.namelist():
        strings = ["".join(t.itertext()) for t in ET.fromstring(w.read("xl/sharedStrings.xml"))]
    for row in ET.fromstring(w.read("xl/worksheets/sheet1.xml")).findall(".//{*}row"):
        values = {}
        for cell in row:
            v = cell.findtext("{*}v")
            if cell.get("t") == "s":
                v = strings[int(v)]
            elif cell.get("t") == "inlineStr":
                v = "".join(cell.itertext())
            if v:
                values[cell.get("r").rstrip("0123456789")] = v.strip().upper()
        yield values


def inspection():
    z = archive("18360108")
    ids = {int(r["Subject"]) for r in csv.DictReader(z.read(next(
        f for f in z.namelist() if f.endswith("/llm4ri-complete.csv"))).decode().splitlines())}
    assert len(ids) == 34
    counts, panels, conflicts = [], [], []
    for day, project in enumerate(["Arkanoid", "Snake"], 1):
        path = f"replication package/ANALYSIS/Day{day}/"
        truth = {r["A"]: r for r in list(sheets(z, path + "GroundTruth" + project + ".xlsx"))[1:]}
        assert len(truth) == 41-day
        groups = defaultdict(list)
        for f in sorted(z.namelist()):
            if not f.startswith(path) or not re.fullmatch(r"Group[^/]+/\d+.xlsx", f[len(path):], re.I):
                continue
            if int(Path(f).stem) not in ids:
                continue
            data = list(sheets(z, f))
            head = next(r for r in data if r.get("C") == "SUBJECTIVE LANGUAGE")
            marked = {r["A"]: {head[c] for c in "CDEFGHIJK" if r.get(c)}
                      for r in data if r.get("A") in truth}
            assert marked.keys() == truth.keys()
            groups["solo" if "NO_LLM" in f else "assisted"].append(marked)
        assert sorted(map(len, groups.values())) == [17, 17]
        for mode, raters in sorted(groups.items()):
            for t, r in truth.items():
                if not r["B"].endswith("INCONSISTENCIES"):
                    continue
                u = re.search(r"R\d+", r["D"])[0]
                assert t in truth[u]["D"] and r["B"] == truth[u]["B"]
                if int(t[1:]) > int(u[1:]):
                    continue
                both = sum(r["B"] in m[t] and r["B"] in m[u] for m in raters)
                either = sum(r["B"] in (m[t] | m[u]) for m in raters)
                any_mark = sum(bool(m[t] | m[u]) for m in raters)
                conflicts.append([project, mode, t, u, r["B"], len(raters), any_mark, either, both])
            for typ in ("NOC", "INO", "-"):
                selected = [t for t, r in truth.items() if r["C"] == typ]
                assert typ != "NOC" or len(selected) == 13
                for t in selected:
                    correct = sum(truth[t]["B"] in m[t] for m in raters)
                    flagged = sum(bool(m[t]) for m in raters)
                    counts.append([project, mode, t, typ, truth[t]["B"], len(raters), flagged, correct])
                for event in (["false_flag"] if typ == "-" else ["no_flag", "miss_type"]):
                    vectors = []
                    for t in selected:
                        if event == "miss_type":
                            assert truth[t]["B"] in head.values()
                            vectors.append([truth[t]["B"] not in m[t] for m in raters])
                        else:
                            vectors.append([bool(m[t]) == (event == "false_flag") for m in raters])
                    for k in (1, 2, 3, 5, 10, 17):
                        # For false alerts use union rather than intersection.
                        if event == "false_flag":
                            a, b = random_panel([[not x for x in v] for v in vectors], k)
                            rates = round(1-a, 6), round(1-b, 6)
                        else:
                            rates = random_panel(vectors, k)
                        panels.append([project, mode, typ, event, len(selected), k, *rates])
    assert len(conflicts) == 12
    rates = []
    for mode in ("assisted", "solo"):
        subset = [row for row in conflicts if row[1] == mode]
        for k in (1, 2, 3, 5, 10, 17):
            rates.append([mode, len(subset), k, *[
                round(mean(comb(row[5]-row[i], k)/comb(row[5], k) for row in subset), 6)
                for i in [6, 7, 8]]])
    write("conflict_panels.csv", "mode pairs k no_flag neither_end_correct no_one_marks_both", rates)
    write("conflicts.csv", "project mode first second type reviewers flagged either_correct both_correct", conflicts)
    write("inspection.csv", "project mode id gold type reviewers flagged correct_type", counts)
    write("inspection_panels.csv", "project mode gold event n k rate shuffled_rate", panels)

def routing():
    with (ROOT / "swe_input.csv").open(encoding="utf-8") as src:
        items = list(csv.DictReader(src))
    summaries = []
    for model in sorted({r["model"] for r in items}):
        rows = {r["setting"]: r for r in items if r["model"] == model}
        def total(r):
            return int(r["asked_pass"]) + int(r["silent_pass"])
        ref = rows["Hidden"]
        multi = rows["Multi"]
        assert total(multi) == 347
        for arm, r in rows.items():
            n = int(r["asked_n"])
            assert n == int(multi["asked_n"]) and int(r["asked_pass"]) <= n
            assert int(r["silent_pass"]) <= 500-n
            delta = total(r) - total(ref)
            summaries.append([model, arm, total(r), delta,
                              int(r["asked_pass"]) - int(ref["asked_pass"]),
                              int(r["silent_pass"]) - int(ref["silent_pass"]),
                              round(delta/(500-total(ref)), 6),
                              round(float(r["usd"])/float(ref["usd"]), 5)])
    write("routing.csv", "model setting passed net vs_hidden_asked vs_hidden_silent net_per_hidden_failure cost_ratio", summaries)


if __name__ == "__main__":
    clarify()
    inspection()
    routing()

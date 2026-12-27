"""Replay archived binary outcomes. Python >= 3.11 + pyarrow. No benchmark execution."""
import argparse
import csv
import hashlib
import math
import shutil
import statistics
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

TB = 'yoonholee/terminalbench-trajectories/resolve/04e8940f5b6736a7ce8d22224fe2f2af74163ed2/data/'
TO = 'VettoAI/terminal-tasks-open-trials/resolve/9ac97b58e38e6d3f19d39971c24d4b47638227c9/'
# Task identifiers only, Table 7, https://arxiv.org/html/2611.08417v1
REVISED = set("""adaptive-rejection-sampler build-pmars build-pov-ray caffe-cifar-10
compile-compcert configure-git-webserver crack-7z-hash extract-moves-from-video
filter-js-from-html financial-document-processor fix-git gpt2-codegolf
hf-model-inference install-windows-3.11 make-doom-for-mips mcmc-sampling-stan
mteb-leaderboard mteb-retrieve overfull-hbox polyglot-c-py
polyglot-rust-c protein-assembly query-optimize rstan-to-pystan
sam-cell-seg torch-pipeline-parallelism torch-tensor-parallelism train-fasttext""".split())
SOURCES = {
    'train-00000-of-00002.parquet': (TB, 'e95bc8dc9f3e1b2f3c6c383d0a060064205d87e93e9ac9541847d1c511effdfa'),
    'train-00001-of-00002.parquet': (TB, '00d61614054bedcbadda9974cef30fe1e07d1701e7126edfa210f99840ae99b2'),
    'VettoAI-trials.csv': (TO, '19f0c701a328d7f0109b2ed4cc01b473e350dc8e41e43a34a5add7cacd4a0941'),
}


def inputs(cache, fetch):
    import pyarrow.parquet as pq
    cache.mkdir(parents=True, exist_ok=True)
    by_name = {}
    vetto = {}
    fields = 'agent model task_name reward duration_seconds cost_cents'.split()
    raw = 0
    for name, (base, digest) in SOURCES.items():
        path = cache / name
        tmp = path
        if not path.exists() and fetch:
            tmp = path.with_suffix('.part')
            url = 'https://huggingface.co/datasets/' + base + name.removeprefix('VettoAI-')
            with urllib.request.urlopen(url, timeout=120) as src, tmp.open('wb') as dst:
                shutil.copyfileobj(src, dst)
        with tmp.open('rb') as src:
            if hashlib.file_digest(src, 'sha256').hexdigest() != digest:
                raise ValueError(f'Bad checksum: {tmp}')
        if tmp != path:
            tmp.replace(path)
        if path.suffix == '.parquet':
            table = pq.read_table(path, columns=fields + ['trial_name'], use_threads=False)
            raw += len(table)
            for row in table.to_pylist():
                key = row.pop('trial_name')
                if not key or by_name.setdefault(key, row) != row:
                    raise ValueError('Ambiguous trial')
        else:
            with path.open(encoding='utf-8-sig', newline='') as src:
                for r in csv.DictReader(src):
                    if r['path'] in vetto:
                        raise ValueError('Duplicate path')
                    vetto[r['path']] = r
    assert (raw, len(by_name), len(vetto)) == (52104, 47152, 1559)
    data = defaultdict(lambda: defaultdict(list))
    for r in by_name.values():
        key = ('TB', r['agent'], '', r['model'])
        data[key][r['task_name']].append((r['reward'], r['cost_cents'] / 100, r['duration_seconds']))
    for r in vetto.values():
        key = ('TO', r['agent'], r['reasoning'], r['model'])
        data[key][r['task']].append((int(r['reward']), None, None))
    assert all(y in (0, 1) for tasks in data.values() for trials in tasks.values() for y, _, _ in trials)
    return data


def write(out, name, rows):
    with (out / (name + '.csv')).open('w', encoding='utf-8', newline='') as dst:
        writer = csv.DictWriter(dst, fieldnames=list(dict.fromkeys(k for row in rows for k in row)), lineterminator='\n')
        writer.writeheader()
        for row in rows:
            writer.writerow({k: round(v, 6) if isinstance(v, float) else v for k, v in row.items()})


def cell(trials, misses):
    n = len(trials)
    s = sum(y for y, _, _ in trials)
    f = n - s
    p = math.comb(f, misses) / math.comb(n, misses)
    cost = sum(c or 0 for _, c, _ in trials)
    bad_cost = sum(c or 0 for y, c, _ in trials if not y)
    # After k failures the expected cost removes k uniformly drawn failed trials.
    repeat_cost = (cost - (misses * bad_cost / f if f else 0)) / (n - misses)
    return s / n, p, p * s / (n - misses), cost / n, p * repeat_cost


def stats(block, priced):
    # Consolidate all starter/partner weights for one task before estimating uncertainty.
    f, g, ref, expense, switches, base = map(sum, zip(*block))
    delta = (g - ref) / f
    n = len(block)
    se = math.sqrt(n / (n - 1) * sum((b - a - delta * w)**2 for w, b, a, *_ in block)) / f
    return dict(tasks=n, first_pct=100*base/n, reach_pct=100*f/n, switch_pct=100*switches/f,
                rescue_pct=100*g/f, delta_pp=100*delta, low_pp=100*(delta-1.96*se),
                high_pp=100*(delta+1.96*se), added_per_100=100*g/n,
                usd_per_call=expense/f if priced else None,
                usd_per_rescue=expense/g if priced and g else None)


def evaluate(data, panel, groups, k, reports, out_folds, routes):
    keys = sorted(a for group in groups for a in group)
    tasks = sorted(data[keys[0]], key=lambda t: hashlib.sha256(t.encode()).digest())
    assert all(set(data[a]) == set(tasks) for a in keys)
    x = {a: {t: cell(data[a][t], k) for t in tasks} for a in keys}
    priced = panel == 'TB-price'
    for mode in ('all', 'leader', 'others'):
        scores = defaultdict(lambda: defaultdict(lambda: [0.0]*6))
        for fold in range(5):
            test = tasks[fold::5]
            train = [t for t in tasks if t not in test]
            for group in groups:
                accuracy = {a: sum(x[a][t][0] for t in train) for a in group}
                leader = max(group, key=accuracy.get)
                starters = dict(all=group, leader=[leader], others=[a for a in group if a != leader])[mode]
                count = dict(all=len(keys), leader=len(groups), others=len(keys)-len(groups))[mode]
                for a in starters:
                    others = [b for b in group if b != a]
                    gains = {b: sum(x[a][t][2] if b == a else x[a][t][1]*x[b][t][0]
                                    for t in train) for b in group}
                    rank = max(others, key=accuracy.get)
                    partner = max(others, key=gains.get)
                    policies = dict(repeat=[a], random=others, rank=[rank], partner=[partner],
                                    choose=[max([a]+others, key=gains.get)])
                    if priced:
                        costs = {b: sum(x[a][t][4] if b == a else x[a][t][1]*x[b][t][3]
                                        for t in train) for b in group}
                        policies['value'] = [max([a]+others, key=lambda b: gains[b]/costs[b])]
                    if panel in ('TB-main', 'TB-price', 'TB-retained') and mode == 'leader':
                        routes.append(dict(panel=panel, misses=k, fold=fold, first=a[-1],
                                           **{m: v[0][-1] for m, v in policies.items() if m not in ('random', 'repeat')}))
                    for policy, candidates in policies.items():
                        weight = 1 / (len(candidates) * count)
                        for t in test:
                            q, f, repeat, _, price = x[a][t]
                            acc = scores[policy][t]
                            for b in candidates:
                                gain = repeat if a == b else f*x[b][t][0]
                                cost = price if a == b else f*x[b][t][3]
                                for j, v in enumerate((f, gain, repeat, cost, f*(a != b), q)):
                                    acc[j] += weight*v
        for policy, by_task in scores.items():
            label = dict(panel=panel, starters=mode, misses=k, policy=policy)
            reports.append(dict(**label, **stats(list(by_task.values()), priced)))
            if panel in ('TB-main', 'TO', 'TB-price') and mode == 'leader':
                for i in range(5):
                    block = [by_task[t] for t in tasks[i::5]]
                    if sum(r[0] for r in block):
                        out_folds.append(dict(**label, fold=i, **stats(block, priced)))


def groups(keys, harness=False):
    pools = defaultdict(list)
    for a in sorted(keys):
        pools[a[-1] if harness else a[1:3]].append(a)
    return [g for g in pools.values() if len({a[-1].split('@')[0].lower() for a in g}) >= 2 or
            (harness and len(g) >= 2)]



def time_split(data, keys):
    tasks = sorted(data[keys[0]], key=lambda t: hashlib.sha256(t.encode()).digest())
    bins = defaultdict(list)
    for i in range(5):
        test = tasks[i::5]
        train = [t for t in tasks if t not in test]
        a, b = sorted(keys, key=lambda a: -sum(y for t in train for y, _, _ in data[a][t]))[:2]
        durations = sorted(d for t in train for _, _, d in data[a][t])
        threshold = durations[math.ceil(0.75 * len(durations))-1]
        for t in test:
            runs = data[a][t]
            s = sum(y for y, _, _ in runs)
            n = len(runs)
            for band in ('any', 'short', 'long'):
                for policy in ('repeat', 'rank'):
                    share = first_bad = gain = loss = 0
                    for y, _, duration in runs:
                        if band != 'any' and (duration > threshold) != (band == 'long'):
                            continue
                        p = (s-y)/(n-1) if policy == 'repeat' else cell(data[b][t], 1)[0]
                        share += 1/n
                        first_bad += (1-y)/n
                        gain += (1-y)*p/n
                        loss += y*(1-p)/n
                    bins[band, policy].append((share, first_bad, gain, loss))
    results = []
    for (band, policy), block in bins.items():
        w, f, g, l = map(sum, zip(*block))
        balances = [100*(r[2]-r[3]) for r in block]
        se = statistics.stdev(balances)/math.sqrt(len(block))
        delta = statistics.mean(balances)
        repeat = bins[band, 'repeat']
        differences = [v-100*(r[2]-r[3]) for v, r in zip(balances, repeat)]
        diff = statistics.mean(differences)
        diff_se = statistics.stdev(differences)/math.sqrt(len(block))
        random_delta = w/len(tasks)*statistics.mean(100*(r[2]-r[3]) for r in bins['any', policy])
        results.append(dict(band=band, policy=policy, called_pct=100*w/len(tasks),
                            failure_given_band_pct=100*f/w, rescue_given_failure_pct=100*g/f,
                            gains_per_100=100*g/len(tasks), losses_per_100=100*l/len(tasks),
                            blind_delta_pp=delta, low_pp=delta-1.96*se, high_pp=delta+1.96*se,
                            random_trigger_pp=random_delta, vs_repeat_pp=diff,
                            diff_low_pp=diff-1.96*diff_se, diff_high_pp=diff+1.96*diff_se))
    return results



def training_gap(data, panel, pools):
    tasks = sorted(data[pools[0][0]], key=lambda t: hashlib.sha256(t.encode()).digest())
    bins = defaultdict(lambda: defaultdict(lambda: [0.0]*6))
    counts = Counter()
    for i in range(5):
        test = tasks[i::5]
        train = [t for t in tasks if t not in test]
        for group in pools:
            avg = {a: statistics.mean(cell(data[a][t], 1)[0] for t in train) for a in group}
            for a in group:
                for b in group:
                    if b == a:
                        continue
                    d = round(100*(avg[b]-avg[a]), 8)
                    band = 'near' if abs(d) <= 5 else ('up' if d > 5 else 'down')
                    if abs(d) > 15:
                        band += '-far'
                    counts[band] += len(test)
                    for t in test:
                        q, f, repeat, _, _ = cell(data[a][t], 1)
                        for j, v in enumerate((f, f*cell(data[b][t], 1)[0], repeat, 0, f, q)):
                            bins[band][t][j] += v
    results = []
    for band, tasksums in sorted(bins.items()):
        block = [tasksums[t] for t in tasks]
        n = len(block)
        scores = stats([[v*n/counts[band] for v in r] for r in block], False)
        results.append(dict(panel=panel, band=band, task_pairs=counts[band], contributing=sum(r[0]>0 for r in block),
                            repeat_pct=scores['rescue_pct']-scores['delta_pp'], **scores))
    return results

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--cache', type=Path, default=Path('.work/retry'))
    parser.add_argument('--out', type=Path, default=Path(__file__).parent)
    parser.add_argument('--fetch', action='store_true')
    args = parser.parse_args()
    args.out.mkdir(exist_ok=True, parents=True)
    data = inputs(args.cache, args.fetch)
    inventory, reports, folds, routes, panels = [], [], [], [], []
    full, wide, priced = [], [], []
    for a, tasks in sorted(data.items()):
        site, agent, effort, model = a
        sizes = list(map(len, tasks.values()))
        trials = [r for rs in tasks.values() for r in rs]
        tb = site == 'TB'
        target = 5 if tb else 3
        assert len(tasks) == (89 if tb else 30)
        complete = set(sizes) == {target}
        price_ok = tb and all(c > 0 and math.isfinite(c) for _, c, _ in trials)
        if complete:
            full.append(a)
            if price_ok:
                priced.append(a)
        if tb and min(sizes) >= 4:
            wide.append(a)
        inventory.append(dict(dataset=site, agent=agent, effort=effort, model=model, tasks=len(tasks),
                              runs=len(trials), minimum=min(sizes), maximum=max(sizes), balanced=int(complete),
                              passed=sum(y for y, _, _ in trials),
                              missing_cost=sum(not c or c < 0 for _, c, _ in trials)))
    primary = [a for a in full if a[1] == 'terminus-2']
    panelspec = {
        'TB-main': [primary],
        'TB-price': [[a for a in primary if a in priced]],
        'TB-agents': groups(a for a in full if a[0] == 'TB'),
        'TB-harness': groups([a for a in full if a[0] == 'TB'], harness=True),
        'TB-wide': [[a for a in wide if a[1] == 'terminus-2']],
        'TO': groups(a for a in full if a[0] == 'TO'),
    }
    retained = {a: {t: rs for t, rs in data[a].items() if t not in REVISED} for a in primary}
    assert len(retained[primary[0]]) == 61, REVISED - set(data[primary[0]])
    panelspec['TB-retained'] = [primary]
    for panel, pools in panelspec.items():
        subset = retained if panel == 'TB-retained' else data
        keys = [a for g in pools for a in g]
        panels.append(dict(panel=panel, groups=len(pools), configurations=len(keys),
                           tasks=len(subset[keys[0]]), runs=sum(len(rs) for a in keys for rs in subset[a].values())))
        for k in range(1, 3 if panel == 'TO' else 4):
            evaluate(subset, panel, pools, k, reports, folds, routes)
    gaps = [row for p in ('TB-main', 'TB-agents', 'TB-harness', 'TO')
            for row in training_gap(data, p, panelspec[p])]
    gaps.extend(training_gap(retained, 'TB-retained', [primary]))
    timing = [dict(panel=p, **row) for p, source in [('TB-main', data), ('TB-retained', retained)]
              for row in time_split(source, primary)]
    pairs = []
    for a in primary:
        for b in primary:
            if a == b:
                continue
            for k in (1, 2, 3):
                block = []
                for t in sorted(data[a]):
                    q, f, repeat, _, _ = cell(data[a][t], k)
                    p, _, _, cost, _ = cell(data[b][t], k)
                    block.append((f, f*p, repeat, f*cost, f, q))
                pairs.append(dict(first=a[-1], next=b[-1], misses=k, **stats(block, b in priced)))
    for name, rows in dict(inventory=inventory, panels=panels, reports=reports, folds=folds,
                           routes=routes, pairs=pairs, timing=timing, gaps=gaps).items():
        write(args.out, name, rows)


if __name__ == '__main__':
    main()

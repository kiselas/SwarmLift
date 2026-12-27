"""Aggregate public outcome labels only. Python >= 3.11, standard library."""
import argparse
import csv
import hashlib
import json
import lzma
import math
import shutil
import tarfile
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

HE = ('https://media.githubusercontent.com/media/theoxo/self-repair/'
      'fcda7a193a732d89fc1f610074c719682228fbc4/paper/data/humaneval/humaneval-data.tar.bz2')
LEAN = ('https://raw.githubusercontent.com/mathingleft/repair-retry-hindsight/'
        'f178d8c3df08d5259afaa6b51d031466d9eb85e9/experiments/decomp_rerun/')
HASHES = {
    'he.tar.bz2': '3c06d3c11166d3f5e08341721004de6bb3201bfb0c8e53b2154c49609f669e68',
    'out.xz': 'f05c29dd8ff4ddfd6514fbbaa70bcafa724ba6e9b6af455842dba67730ac28bb',
    'out_ext3.xz': 'f92625139dea4d656d0463d8ff4e8be9ec3ecc3efecd35a3e031cace236c43f8',
    'out_m2.xz': 'd913a160f153f4b1d83bb86fa3b77dae84d23a4e8a1ffce0ed9129addf1547a2',
    'out_m2_ext3.xz': 'b2b8710353e8b564dd931b11d90d671274bc9659967ed2ef1569ae1950fbf021',
}


def verify(cache, fetch):
    cache.mkdir(parents=True, exist_ok=True)
    for name, sha in HASHES.items():
        p = cache / name
        tmp = p
        if not p.exists() and fetch:
            url = HE if name.startswith('he.') else LEAN + p.stem + '/verified.jsonl.xz'
            tmp = p.with_suffix('.part')
            with urllib.request.urlopen(url, timeout=180) as src, tmp.open('wb') as dst:
                shutil.copyfileobj(src, dst)
        with tmp.open('rb') as src:
            if hashlib.file_digest(src, 'sha256').hexdigest() != sha:
                raise ValueError(f'Checksum failed: {tmp}')
        if p != tmp:
            tmp.replace(p)


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


def extract(src, out):
    with tarfile.open(src, 'r:bz2') as ar, out.open('w', encoding='utf8') as dst:
        for entry in ar:
            if not entry.name.endswith('.jsonl') or not entry.isfile():
                continue
            print(entry.name, flush=True)
            for line in ar.extractfile(entry):
                row = json.loads(line)
                for c in row['completions']:
                    rs = c['repairs'] or []
                    assert isinstance(c['binary'], bool) and all(isinstance(z['binary'], bool) for z in rs)
                    item = dict(group=entry.name.split('-')[0], task=row['task_id'],
                                before=digest(c['executed_completion']), original=digest(c['original_completion']),
                                error=digest(c['fault'] or ''), success=int(c['binary']),
                                n=len(rs), hits=sum(r['binary'] for r in rs))
                    dst.write(json.dumps(item)+'\n')


def humaneval(cache, summary, reuse):
    data = defaultdict(lambda: defaultdict(list))
    labels = cache / 'mini.jsonl'
    if not reuse:
        extract(cache / 'he.tar.bz2', labels)
    with labels.open(encoding='utf8') as src:
        for line in src:
            row = json.loads(line)
            data[row['group']][row['task']].append(row)
    arms = {'own': 'codellama', 'external35': 'codellama+chatgpt', 'external4': 'codellama+gpt4'}
    assert set(arms.values()) | {'chatgpt', 'gpt4'} == set(data) and len(data['codellama']) == 164
    for t, initial in sorted(data['codellama'].items()):
        # File order differs across archives. Match the multiset, preserving multiplicities.
        def keys(rows):
            return Counter((r['original'], r['before'], r['error'], r['success']) for r in rows)

        assert len(initial) == 50
        f = sum(1-r['success'] for r in initial)
        if f:
            summary['HumanEval', 'fresh'][t] = (f, f*(50-f)/49)
            for role, name in [('direct35', 'chatgpt'), ('direct4', 'gpt4')]:
                draws = data[name][t]
                assert len(draws) in (40, 50)
                summary['HumanEval', role][t] = (f, f*sum(x['success'] for x in draws)/len(draws))
        for arm, name in arms.items():
            items = data[name][t]
            assert keys(initial) == keys(items)
            n = 25 if arm == 'own' else 10
            assert all(x['n'] == (1-x['success'])*n for x in items)
            assert all(0 <= x['hits'] <= x['n'] for x in items)
            if f:
                summary['HumanEval', arm][t] = (f, sum(r['hits'] for r in items)/n)
    assert sum(r[0] for r in summary['HumanEval', 'fresh'].values()) == 4287


def proof_labels(cache, summary):
    arms = ['I', 'F', 'F_C', 'F_E', 'F_CE', 'F_E_match', 'F_CE_match', 'F_C_other']
    for group, prefix, total in [('Qwen', 'out', 167), ('DeepSeek', 'out_m2', 137)]:
        bank = defaultdict(dict)
        for suffix in ['', '_ext3']:
            with lzma.open(cache / (prefix+suffix+'.xz')) as src:
                for line in src:
                    row = json.loads(line)
                    a, t, i = row['arm'], row['id'], row['sample_idx']
                    if a in arms:
                        assert i not in bank[a, t] and row['status'] in ('PASS', 'FAIL')
                        bank[a, t][i] = int(row['status'] == 'PASS')
        tasks = {t for a, t in bank}
        assert len(tasks) == total
        for t in sorted(tasks):
            for a in arms:
                assert len(bank[a, t]) == 4
                k = sum(bank[a, t].values())
                summary[group+'-one', a][t] = (1, k/4)
                summary[group+'-any4', a][t] = (1, int(k > 0))


def compare(summary, group, baseline, variant):
    left, right = summary[group, baseline], summary[group, variant]
    assert left.keys() == right.keys()
    diffs = []
    for t in left:
        w, a = left[t]
        assert w == right[t][0]
        diffs.append((w, right[t][1]-a))
    n = len(diffs)
    weight = sum(w for w, _ in diffs)
    diff = sum(d for _, d in diffs)/weight
    se = math.sqrt(n/(n-1)*sum((d-w*diff)**2 for w, d in diffs))/weight
    return dict(group=group, baseline=baseline, variant=variant, tasks=n, units=weight,
                task_mean_pp=100*sum(d/w for w, d in diffs)/n,
                base_pct=100*sum(a for w, a in left.values())/weight,
                variant_pct=100*sum(b for w, b in right.values())/weight,
                delta_pp=100*diff, low_pp=100*(diff-1.96*se), high_pp=100*(diff+1.96*se),
                tasks_up=sum(d > 1e-10 for w, d in diffs), tasks_down=sum(d < -1e-10 for w, d in diffs))


def write(path, rows):
    with path.open('w', newline='', encoding='utf8') as dst:
        writer = csv.DictWriter(dst, fieldnames=rows[0], lineterminator='\n')
        writer.writeheader()
        for row in rows:
            writer.writerow({k: round(v, 7) if isinstance(v, float) else v for k, v in row.items()})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--cache', type=Path, default=Path('.work/handoff'))
    parser.add_argument('--out', type=Path, default=Path(__file__).parent)
    parser.add_argument('--fetch', action='store_true')
    parser.add_argument('--reuse-local-labels', action='store_true')
    args = parser.parse_args()
    args.out.mkdir(exist_ok=True, parents=True)
    verify(args.cache, args.fetch)
    summary = defaultdict(dict)
    humaneval(args.cache, summary, args.reuse_local_labels)
    proof_labels(args.cache, summary)
    rows = []
    for group in sorted({k[0] for k in summary}):
        if group == 'HumanEval':
            pairs = [('fresh', 'own'), ('fresh', 'external35'), ('fresh', 'external4'),
                     ('own', 'external35'), ('own', 'external4'), ('external35', 'external4'), ('external4', 'direct4'),
                     ('external35', 'direct35')]
        else:
            pairs = [('I', 'F'), ('I', 'F_CE'), ('F', 'F_C'), ('F', 'F_E'), ('F', 'F_CE'),
                     ('F_C', 'F_CE'), ('F_E', 'F_CE'), ('F_E_match', 'F_E'),
                     ('F_CE_match', 'F_CE'), ('F_C_other', 'F_C')]
        for a, b in pairs:
            rows.append(compare(summary, group, a, b))
    write(args.out/'contrasts.csv', rows)
    # Paired difference of the effect of diagnostics with and without a visible predecessor.
    interactions = []
    for group in ('Qwen-one', 'DeepSeek-one', 'Qwen-any4', 'DeepSeek-any4'):
        tasks = summary[group, 'F']
        for control in ('absent', 'mismatched'):
            a, b = ('F', 'F_C') if control == 'absent' else ('F_E_match', 'F_CE_match')
            def effect(t, full, base):
                return summary[group, full][t][1] - summary[group, base][t][1]
            differences = [100*(effect(t, 'F_CE', b)-effect(t, 'F_E', a)) for t in tasks]
            n = len(differences)
            avg = sum(differences)/n
            margin = 1.96*math.sqrt(sum((x-avg)**2 for x in differences)/(n*(n-1)))
            interactions.append(dict(group=group, control=control, tasks=n, interaction_pp=avg,
                                     low_pp=avg-margin, high_pp=avg+margin))
    write(args.out/'interaction.csv', interactions)
    # Sensitivity to the baseline model having zero observed initial successes.
    strata = []
    for arm in sorted(a for g, a in summary if g == 'HumanEval'):
        for label in ('zero', 'mixed'):
            subset = [v for v in summary['HumanEval', arm].values() if (v[0] == 50) == (label == 'zero')]
            n = sum(w for w, y in subset)
            strata.append(dict(arm=arm, stratum=label, tasks=len(subset), failures=n,
                               pct=100*sum(y for w, y in subset)/n))
    write(args.out/'strata.csv', strata)
    per_task = [dict(group=g, arm=a, task=t, weight=w, expected_successes=y)
                for (g, a), tasks in sorted(summary.items()) for t, (w, y) in sorted(tasks.items())]
    write(args.out/'by-task.csv', per_task)


if __name__ == '__main__':
    main()

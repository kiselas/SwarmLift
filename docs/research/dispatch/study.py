"""Descriptive reanalysis of archived labels only. Python 3.10+, standard library."""
import argparse
import csv
import hashlib
import json
import math
import re
import statistics
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
REV = '40f164d5b8f1d249bf95a6df8b74b577fd8e519d'
BASE = f'https://raw.githubusercontent.com/SWE-bench/experiments/{REV}/evaluation/verified/'


def read(path):
    with path.open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def write(name, rows):
    with (HERE / name).open('w', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=rows[0], lineterminator='\n')
        w.writeheader()
        for row in rows:
            w.writerow({k: round(v, 6) if isinstance(v, float) else v for k, v in row.items()})


def verified(cache, fetch):
    models, quality = {}, []
    for src in read(HERE / 'manifest.csv'):
        folder = src['folder']
        m = folder.split('mini-v2.0.0_')[1]

        def load(ext, remote, sha):
            path = cache / (m + ext)
            if fetch and not path.exists():
                cache.mkdir(parents=True, exist_ok=True)
                with urllib.request.urlopen(BASE + folder + '/' + remote, timeout=30) as r:
                    blob = r.read()
                assert hashlib.sha256(blob).hexdigest() == sha
                path.write_bytes(blob)
            blob = path.read_bytes()
            assert hashlib.sha256(blob).hexdigest() == sha, path
            return blob

        meta = load('.yaml', 'metadata.yaml', src['metadata_sha256']).decode()

        def value(key):
            return float(re.search(r'^\s+' + key + r': ([0-9.]+)', meta, re.M)[1])

        assert value('attempts') == 1 and 'mini-swe-agent_version: 2.0.0' in meta
        record = dict(model=m, reported_pct=value('resolved'), n=0, solved=None, cost=None,
                      calls=None, zero_cost=None, status='missing_details')
        quality.append(record)
        if not src['details_sha256']:
            continue
        data = json.loads(load('.json', 'per_instance_details.json', src['details_sha256']))
        assert len(data) == 500
        for row in data.values():
            assert type(row['resolved']) is bool
            assert type(row['api_calls']) is int and row['api_calls'] >= 0
            assert math.isfinite(row['cost']) and row['cost'] >= 0
        count = sum(r['resolved'] for r in data.values())
        cost = sum(r['cost'] for r in data.values())
        calls = sum(r['api_calls'] for r in data.values())
        record.update(n=len(data), solved=count, cost=cost, calls=calls,
                      zero_cost=sum(r['cost'] == 0 for r in data.values()))
        assert math.isclose(value('cost'), cost) and math.isclose(value('instance_calls'), calls / len(data))
        if not math.isclose(value('resolved'), count * 100 / len(data)):
            record.update(status='label_conflict')
            continue
        record.update(status='used')
        models[m] = data
    write('quality.csv', quality)
    keys = sorted(next(iter(models.values())))
    assert all(sorted(d) == keys for d in models.values())
    rows = []
    for key in keys:
        repo, issue = key.rsplit('-', 1)
        assert issue.isdigit()
        label = {m: 'J' if d[key]['resolved'] else 'X' for m, d in models.items()}
        costs = {m: d[key]['cost'] for m, d in models.items()}
        calls = {m: d[key]['api_calls'] for m, d in models.items()}
        rows.append((repo, key, label, costs, calls))
    return rows


def gate(mode):
    rows = []
    for raw in read(HERE.parent / 'losses/gate-paired.csv'):
        labels = {k.removesuffix(mode): v for k, v in raw.items() if k.endswith(mode)}
        assert len(labels) == 4 and set(labels.values()) <= set('JFX')
        rows.append((raw['repo'], raw['instance_id'], labels, {}, {}))
    assert len({(r[0], r[1]) for r in rows}) == len(rows) == 303
    return rows


def covered(r, order):
    return any(r[2][m] == 'J' for m in order)


def chosen(r, order):
    return next((r[2][m] for m in order if r[2][m] != 'X'), 'X') == 'J'


def policies(train, reverse):
    # No held-out labels enter this ranking. Reverse alphabetical ties for sensitivity.
    names = sorted(train[0][2], reverse=reverse)
    wins = {m: sum(r[2][m] == 'J' for r in train) for m in names}
    prices = {m: sum(r[3].get(m, 0) for r in train) for m in names}

    def rank(prefix, score):
        return max((m for m in names if m not in prefix), key=score)

    a = rank([], wins.get)
    gain = {m: sum(r[2][a] != 'J' and r[2][m] == 'J' for r in train) for m in names}
    b = rank([a], gain.get)
    fixed = rank([a, b], gain.get)
    revised = rank([a, b], lambda m: sum(not covered(r, [a, b]) and r[2][m] == 'J' for r in train))
    orders = dict(single=[a], rank2=[a, rank([a], wins.get)], rescue2=[a, b],
                  fixed3=[a, b, fixed], revised3=[a, b, revised])
    if train[0][3]:
        orders['value2'] = [a, rank([a], lambda m: gain[m] / prices[m])]
        orders['cheap2'] = [a, rank([a], lambda m: -prices[m])]
    else:
        orders['choice2'] = [a, rank([a], lambda m: sum(
            r[2][a] == 'X' and r[2][m] == 'J' for r in train))]
    return orders


def run(label, rows, reverse, folds, comparisons, signals):
    money = bool(rows[0][3])
    for repo in sorted({r[0] for r in rows}):
        train = [r for r in rows if r[0] != repo]
        test = [r for r in rows if r[0] == repo]
        orders = policies(train, reverse)
        meta = dict(sample=label, tie='desc' if reverse else 'asc', repo=repo, n=len(test))
        for rule, order in orders.items():
            folds.append(dict(**meta, rule=rule, order='|'.join(order),
                              coverage=sum(covered(r, order) for r in test),
                              selected=None if money else sum(chosen(r, order) for r in test),
                              cost=sum(r[3][m] for r in test for m in order) if money else None,
                              calls=sum(r[4][m] for r in test for m in order) if money else None))
        pairs = [('rescue2', 'rank2'), ('revised3', 'fixed3')]
        pairs += [('value2', 'rescue2')] if money else [('choice2', 'rescue2')]
        for left, right in pairs:
            for metric, func in [('coverage', covered)] + ([] if money else [('selected', chosen)]):
                diff = [int(func(r, orders[left])) - int(func(r, orders[right])) for r in test]
                comparisons.append(dict(**meta, left=left, right=right, metric=metric,
                                        changed=orders[left] != orders[right],
                                        wins=diff.count(1), losses=diff.count(-1), net=sum(diff)))
        if not money or reverse:
            continue
        for rule in ['rescue2', 'value2']:
            a, b = orders[rule]
            # Batch diagnostic: budget k within each repository. All leaders have finished.
            ranked = sorted(test, key=lambda r: (-r[4][a], r[1]))
            for share in [0.1, 0.25, 0.5, 1]:
                k = math.ceil(len(test) * share)
                for method, batch, weight in [('calls', ranked[:k], 1),
                                             ('uniform', test, k / len(test))]:
                    total = lambda fn: weight * sum(fn(r) for r in batch)
                    signals.append(dict(**meta, rule=rule, share=share, method=method, k=k,
                                        recoverable=total(lambda r: r[2][a] == 'X' and r[2][b] == 'J'),
                                        at_risk=total(lambda r: r[2][a] == 'J' and r[2][b] == 'X'),
                                        both_fail=total(lambda r: r[2][a] == r[2][b] == 'X'),
                                        extra_cost=total(lambda r: r[3][b]),
                                        extra_calls=total(lambda r: r[4][b])))


def stress(rows, tag, reverse_pair=False):
    """Fixed diagnostic. Costs of uniform controls are matched in expectation after scoring."""
    report = []
    for repo in sorted({r[0] for r in rows}):
        train = [r for r in rows if r[0] != repo]
        test = [r for r in rows if r[0] == repo]
        a, b = policies(train, False)['value2']
        if reverse_pair:
            a, b = b, a
        cutoff = sorted(r[4][a] for r in train)[math.ceil(.75 * len(train)) - 1]
        for kind in ['batch', 'prior']:
            if kind == 'prior':
                picked = [r for r in test if r[4][a] > cutoff]
            else:
                picked = sorted(test, key=lambda r: (-r[4][a], r[1]))[:math.ceil(len(test) / 4)]
            if tag in ('full', 'cheap_first'):
                for r in picked:
                    audit.append(dict(sample=tag, mode=kind, repo=repo, issue=r[1], a=a, b=b,
                                      a_calls=r[4][a], a_success=int(r[2][a] == 'J'),
                                      b_success=int(r[2][b] == 'J'), b_cost=r[3][b]))
            price = sum(r[3][b] for r in picked)
            fraction = price / sum(r[3][b] for r in test)

            def gains(data):
                return sum(r[2][a] == 'X' and r[2][b] == 'J' for r in data)

            def losses(data):
                return sum(r[2][a] == 'J' and r[2][b] == 'X' for r in data)

            together = sum(r[2][a] == r[2][b] == 'X' for r in picked)
            report.append(dict(sample=tag, mode=kind, repo=repo, a=a, b=b, cutoff=cutoff if kind == 'prior' else None,
                               n=len(test), k=len(picked), base_cost=sum(r[3][a] for r in test), base=sum(r[2][a] == 'J' for r in test),
                               plus=gains(picked), minus=losses(picked), net=gains(picked)-losses(picked),
                               both_fail=together, extra_cost=price, same_cost_n=fraction * len(test),
                               same_cost_plus=fraction * gains(test), same_cost_minus=fraction * losses(test)))
    return report


def summarize(rows, keys, fields):
    totals = []
    for group in sorted({tuple(r[k] for k in keys) for r in rows}):
        block = [r for r in rows if tuple(r[k] for k in keys) == group]
        out = dict(zip(keys, group))
        for field in fields:
            out[field] = sum(r[field] for r in block) if block[0][field] is not None else None
        if 'changed' in block[0]:
            out.update(projects=len(block), better=sum(r['net'] > 0 for r in block),
                       worse=sum(r['net'] < 0 for r in block),
                       switch_tasks=sum(r['n'] for r in block if r['changed']),
                       macro_pp=100 * statistics.mean(r['net'] / r['n'] for r in block))
        totals.append(out)
    return totals


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--cache', type=Path, default=HERE.parents[2] / '.work/mini-cohort')
    parser.add_argument('--fetch', action='store_true')
    args = parser.parse_args()
    swe = verified(args.cache, args.fetch)
    folds, comparisons, signals = [], [], []
    for label, rows in [('verified', swe), ('no_django', [r for r in swe if r[0] != 'django__django']),
                        ('gate_with', gate('_with')), ('gate_no', gate('_no'))]:
        for reverse in [False, True]:
            run(label, rows, reverse, folds, comparisons, signals)
    write('folds.csv', folds)
    write('pairs.csv', comparisons)
    write('batches.csv', signals)
    write('orders.csv', summarize(folds, ['sample', 'tie', 'rule'], ['n', 'coverage', 'selected', 'cost', 'calls']))
    write('contrasts.csv', summarize(comparisons, ['sample', 'tie', 'left', 'right', 'metric'],
                                     ['n', 'wins', 'losses', 'net']))
    write('signals.csv', summarize(signals, ['sample', 'rule', 'share', 'method'],
                                   ['n', 'k', 'recoverable', 'at_risk', 'both_fail', 'extra_cost', 'extra_calls']))

    audit = []
    checks = stress(swe, 'full') + stress(swe, 'cheap_first', True)
    write('selected-tasks.csv', audit)
    checks.extend(stress([r for r in swe if r[0] != 'django__django'], 'no_django'))
    # Post hoc sensitivity: six named examples in OpenAI's audit, not the complete audit.
    named = {'pylint-dev__pylint-4551', 'sympy__sympy-18199', 'django__django-14725',
             'django__django-11451', 'astropy__astropy-13236', 'django__django-11099'}
    assert named <= {r[1] for r in swe}
    checks.extend(stress([r for r in swe if r[1] not in named], 'no_six_examples'))
    for dropped in sorted(swe[0][2]):
        reduced = [(p, k, {m: v for m, v in y.items() if m != dropped}, c, a) for p, k, y, c, a in swe]
        checks.extend(stress(reduced, 'omit_' + dropped))
    write('stress-folds.csv', checks)
    write('stress.csv', summarize(checks, ['sample', 'mode'], ['n', 'k', 'base_cost', 'base', 'plus', 'minus', 'net',
                                                               'both_fail', 'extra_cost', 'same_cost_n',
                                                               'same_cost_plus', 'same_cost_minus']))

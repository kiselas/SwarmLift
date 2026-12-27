"""Replay per-item labels only. Python >= 3.11. PyArrow reads two SWE metadata columns."""
import argparse
import csv
import hashlib
import itertools
import math
import json
import statistics
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).parent
LETTERS = 'ABCDEFGHIJ'
mean = statistics.fmean


def emit(out, name, rows):
    with (out / (name+'.csv')).open('w', encoding='utf8', newline='') as dst:
        writer = csv.DictWriter(dst, fieldnames=rows[0], lineterminator='\n')
        writer.writeheader()
        for row in rows:
            writer.writerow({k: round(v, 7) if isinstance(v, float) else v for k, v in row.items()})


def sources(cache, fetch):
    with (HERE/'sources.csv').open(encoding='utf8') as src:
        for record in csv.DictReader(src):
            path = cache/record['cache_file']
            tmp = path
            if not path.exists() and fetch:
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_suffix('.part')
                with urllib.request.urlopen(record['url'], timeout=90) as r:
                    tmp.write_bytes(r.read())
            if hashlib.sha256(tmp.read_bytes()).hexdigest() != record['sha256']:
                raise ValueError(f'Checksum failed: {tmp}')
            if path != tmp:
                tmp.replace(path)
            yield record['set'], record['model'], path


def load(cache, fetch):
    import pyarrow.parquet as pq
    swe, costs, choices = {}, {}, {'en': {}, 'ru': {}}
    ratings, gold, hashes = {}, {}, {}
    for site, m, path in sources(cache, fetch):
        if site == 'ratings':
            rows = pq.read_table(path, columns=['instance_id', 'difficulty'], use_threads=False)
            ratings = {r['instance_id']: r['difficulty'] for r in rows.to_pylist()}
        elif site == 'swe':
            raw = json.loads(path.read_bytes())
            swe[m] = {t: int(r['resolved']) for t, r in raw.items()}
            costs[m] = {t: float(r['cost']) for t, r in raw.items()}
        else:
            answers = {}
            with path.open(encoding='utf8') as src:
                for line in src:
                    row = json.loads(line)
                    q = row['doc']
                    t = str(q['question_id'])
                    options = ''.join(v for i, v in enumerate(LETTERS) if q[f'option_{i}'])
                    meta = (row['target'], options, str(q['question_id_src']))
                    assert gold.setdefault(t, meta) == meta and meta[0] in options
                    assert hashes.setdefault((site, t), row['doc_hash']) == row['doc_hash']
                    v, = row['filtered_resps']
                    assert t not in answers and (v == meta[0]) == bool(row['exact_match'])
                    answers[t] = v if v in list(options) else None
            choices[site][m] = answers
    assert len(swe) == 11 and len(ratings) == 500 and all(x.keys() == ratings.keys() for x in swe.values())
    assert len(gold) == 410 and len(choices['en']) == 25 and choices['en'].keys() == choices['ru'].keys()
    assert all(x.keys() == gold.keys() for models in choices.values() for x in models.values())
    return swe, costs, ratings, choices, gold


def bins_by(keys):
    grouped = defaultdict(list)
    for i, key in enumerate(keys):
        grouped[key].append(i)
    return list(grouped.values())


def matrix(columns, bins):
    # Compute correlations after removing each configuration's own mean within each stratum.
    centered, norms, rates = {}, {}, []
    for m, xs in columns.items():
        vec = [0.0]*len(xs)
        probs = []
        for ids in bins:
            avg = sum(xs[i] for i in ids)/len(ids)
            probs.append(1-avg)
            for i in ids:
                vec[i] = xs[i]-avg
        centered[m] = vec
        norms[m] = math.sqrt(sum(x*x for x in vec))
        rates.append(probs)
    phi, cov = {}, {}
    for a, b in itertools.combinations(columns, 2):
        dot = sum(x*y for x, y in zip(centered[a], centered[b]))
        cov[a, b] = dot
        phi[a, b] = dot/(norms[a]*norms[b])
    return phi, cov, norms, sum(len(ids)*math.prod(p) for ids, p in zip(bins, zip(*rates)))


def equivalent(n, phi):
    return n/(1+(n-1)*phi)


def stats(panel, columns, strata):
    n = len(columns)
    counts = [sum(z) for z in zip(*columns.values())]
    assert n == 10
    rows = []
    # Equivalent count for reproducing the observed joint failure rate under a single geometric mean risk.
    mean_log_error = mean(math.log(1-mean(xs)) for xs in columns.values())
    failure_n = math.log(counts.count(0)/len(counts))/mean_log_error if 0 in counts else None
    for adjust, bins in strata.items():
        phi, cov, norms, predicted = matrix(columns, bins)
        r = mean(phi.values())
        varsum = sum(v*v for v in norms.values())
        rows.append(dict(panel=panel, adjustment=adjust, tasks=len(counts), bins=len(bins),
                         avg_success_pct=100*mean(counts)/n, mean_phi=r, n_eff=equivalent(n, r),
                         n_raw_variance=n*varsum/(varsum+2*sum(cov.values())),
                         failure_n=failure_n if adjust=='raw' else None,
                         all_failed=counts.count(0), all_passed=counts.count(n),
                         expected_all_failed=predicted, sole_success=counts.count(1)))
    return rows


def curves(panel, columns):
    n = len(columns)
    failures = [n-sum(z) for z in zip(*columns.values())]
    # Elementary symmetric sums, averaging products over all subsets of each size.
    e = [1]+[0]*n
    for xs in columns.values():
        for k in range(n, 0, -1):
            e[k] += e[k-1]*(1-mean(xs))
    last = 0
    for k in range(1, n+1):
        ways = math.comb(n, k)
        found = len(failures)-sum(math.comb(f, k) for f in failures)/ways
        yield dict(panel=panel, size=k, tasks=len(failures), covered=found, extra=found-last,
                   independent_covered=len(failures)*(1-e[k]/ways))
        last = found


def select(columns, indices):
    return {m: [xs[i] for i in indices] for m, xs in columns.items()}


def same_wrong(site, tasks, answers, gold, columns, levels):
    pairs, _, _, _ = matrix(columns, [range(len(tasks))])
    adjusted, _, _, _ = matrix(columns, bins_by(levels))
    for a, b in itertools.combinations(columns, 2):
        agrees = uniform = 0
        # Preserve answer-position biases: shuffle one member's wrong labels only
        # within the same option list and gold letter on doubly-wrong items.
        blocks = defaultdict(lambda: (Counter(), Counter()))
        for t in tasks:
            g, opts, _ = gold[t]
            x, y = answers[a][t], answers[b][t]
            if not x or not y or g in (x, y):
                continue
            agrees += x == y
            uniform += 1/(len(opts)-1)
            left, right = blocks[g, opts]
            left[x] += 1
            right[y] += 1
        total = sum(l.total() for l, _ in blocks.values())
        expected = sum(sum(l[v]*r[v] for v in l)/l.total() for l, r in blocks.values())
        yield dict(language=site, first=a, second=b, same_publisher=a.split('__')[0] == b.split('__')[0],
                   phi=pairs[a,b], adjusted_phi=adjusted[a,b], both_wrong_valid=total,
                   identical_wrong=agrees, expected_uniform=uniform, expected_shuffle=expected)


def ballots(site, tasks, answers, gold, models):
    counts = [Counter(answers[m][t] for m in models if answers[m][t]) for t in tasks]
    def outcome(c, gold_letter, threshold):
        if not c:
            return 'absent'
        top = max(c.values())
        leaders = [v for v in c if c[v] == top]
        if len(leaders) != 1 or top < threshold:
            return 'absent'
        return 'correct' if leaders[0] == gold_letter else 'wrong'
    for k in (1, 6, 8, 10):
        total = Counter(outcome(c, gold[t][0], k) for t, c in zip(tasks, counts))
        yield dict(language=site, threshold=k, correct=total['correct'], wrong=total['wrong'],
                   withheld=total['absent'], errors_with_solution=sum(
                       outcome(c, gold[t][0], k)=='wrong' and gold[t][0] in c for t, c in zip(tasks, counts)))


def multilingual(models, cols):
    # Reuse precomputed correlations. Average over all balanced language assignments.
    pool = {(lang,m): cols[lang][m] for lang in ('en','ru') for m in models}
    phi, _, _, _ = matrix(pool, [range(len(next(iter(pool.values()))))])
    corr = {frozenset(pair): v for pair, v in phi.items()}
    for five in itertools.combinations(models, 5):
        for kind, other in [('repeat', five), ('distinct', [m for m in models if m not in five])]:
            slots = [('en', m) for m in five]+[('ru', m) for m in other]
            r = mean(corr[frozenset(p)] for p in itertools.combinations(slots, 2))
            counts = [sum(z) for z in zip(*(pool[m] for m in slots))]
            yield dict(kind=kind, english='|'.join(five), russian='|'.join(other),
                       mean_phi=r, n_eff=equivalent(10, r), avg_success_pct=10*mean(counts),
                       all_failed=counts.count(0), sole_success=counts.count(1))


def route(swe, costs, tasks, projects):
    # Choose the ten configurations from eleven without seeing the test project.
    for held in sorted(set(projects)):
        train = [t for t, p in zip(tasks, projects) if p != held]
        test = [t for t, p in zip(tasks, projects) if p == held]
        mset = sorted(swe)
        cols = {m: [swe[m][t] for t in train] for m in mset}
        phi = {frozenset(pair): v for pair, v in matrix(cols, [range(len(train))])[0].items()}
        score = {m: sum(cols[m]) for m in mset}
        for method in ('rank', 'decorrelate', 'rescue', 'rescue_per_dollar'):
            chosen, missed = [], set(train)
            prior = 0
            for k in range(1,11):
                def key(m):
                    rescues = sum(swe[m][t] for t in missed)
                    if method == 'rank' or not chosen:
                        return score[m], 0
                    if method == 'decorrelate':
                        return -mean(phi[frozenset((m,s))] for s in chosen), score[m]
                    if method == 'rescue_per_dollar':
                        return rescues/sum(costs[m][t] for t in train), score[m]
                    return rescues, score[m]
                added = max((m for m in mset if m not in chosen), key=key)
                chosen.append(added)
                missed = {t for t in missed if not swe[added][t]}
                covered = sum(any(swe[m][t] for m in chosen) for t in test)
                yield dict(project=held, method=method, size=k, added=added, tasks=len(test),
                           individual=sum(swe[added][t] for t in test), covered=covered, extra=covered-prior,
                           batch_usd=sum(costs[m][t] for m in chosen for t in test),
                           train_mean_phi=mean(phi[frozenset(p)] for p in itertools.combinations(chosen,2)) if k>1 else None)
                prior = covered


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--cache', type=Path, default=Path('.work'))
    parser.add_argument('--fetch', action='store_true')
    parser.add_argument('--out', type=Path, default=HERE)
    args = parser.parse_args()
    args.out.mkdir(exist_ok=True, parents=True)
    swe, costs, ratings, choices, gold = load(args.cache, args.fetch)
    reports, sensitivity, coverage, wrong, roster = [], [], [], [], []
    tasks = sorted(ratings)
    project = [t.rsplit('-', 1)[0] for t in tasks]
    difficulty = [ratings[t] for t in tasks]
    assert len(set(project)) == 12
    swe_groups = dict(raw=[range(len(tasks))], hours=bins_by(difficulty), project=bins_by(project),
                      joint=bins_by(zip(project, difficulty)))
    for excluded in sorted(swe):
        panel = 'omit_'+excluded
        cols = {m: [swe[m][t] for t in tasks] for m in swe if m != excluded}
        reports.extend(stats(panel, cols, swe_groups))
        coverage.extend(curves(panel, cols))
        for held in sorted(set(project)):
            ids = [i for i, p in enumerate(project) if p != held]
            row = stats(panel, select(cols, ids), {'raw':[range(len(ids))]})[0]
            sensitivity.append(dict(held_out=held, **row))
    routes = list(route(swe, costs, tasks, project))
    names = sorted({x['method'] for x in routes})
    ranking = []
    for method in names:
        for k in range(1,11):
            selected = [x for x in routes if x['method']==method and x['size']==k]
            assert sum(x['tasks'] for x in selected) == 500
            ranking.append(dict(method=method, size=k, **{c:sum(x[c] for x in selected)
                                                        for c in ('individual','covered','extra','batch_usd')}))
    tasks = sorted(gold)
    missing = {m: sum(ans[m][t] is None for ans in choices.values() for t in tasks)
               for m in choices['en']}
    order = sorted(missing, key=lambda m: (missing[m], m))
    models = order[:10]
    joint = [i for i, t in enumerate(tasks) if all(ans[m][t] for ans in choices.values() for m in models)]
    allcols, votes = {}, []
    for lang, answers in choices.items():
        for m in order:
            roster.append(dict(language=lang, model=m, selected=m in models, total=len(tasks),
                               unusable=sum(v is None for v in answers[m].values()),
                               correct=sum(answers[m][t] == gold[t][0] for t in tasks)))
        cols = {m: [int(answers[m][t] == gold[t][0]) for t in tasks] for m in models}
        allcols[lang] = cols
        votes.extend(ballots(lang, tasks, answers, gold, models))
        proxy = [sum(answers[m][t] == gold[t][0] for m in order[10:]) for t in tasks]
        levels = [v//4 for v in proxy]
        valid = [i for i, t in enumerate(tasks) if all(answers[m][t] for m in models)]
        for label, ids in [('all',range(len(tasks))), ('valid',valid), ('both_valid',joint)]:
            panel = lang+'_'+label
            strata = dict(raw=[range(len(ids))], outside4=bins_by(levels[i] for i in ids),
                          outside16=bins_by(proxy[i] for i in ids))
            reports.extend(stats(panel, select(cols, ids), strata))
        coverage.extend(curves(lang, cols))
        wrong.extend(same_wrong(lang, tasks, answers, gold, cols, levels))
    multi = list(multilingual(models, allcols))
    for name, rows in dict(panels=reports, projects=sensitivity, coverage=coverage, pairs=wrong,
                           routes=routes, ranking=ranking,
                           roster=roster, languages=multi, votes=votes).items():
        emit(args.out, name, rows)


if __name__ == '__main__':
    main()

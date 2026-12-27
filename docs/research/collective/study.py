"""Read published records only. Python >= 3.11, no external dependencies."""
import argparse
import csv
import hashlib
import json
import shutil
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).parent


def read_csv(path):
    with path.open(encoding='utf-8-sig', newline='') as src:
        return list(csv.DictReader(src))


def write(out, name, rows):
    with (out / (name+'.csv')).open('w', encoding='utf8', newline='') as dst:
        w = csv.DictWriter(dst, fieldnames=rows[0], lineterminator='\n')
        w.writeheader()
        w.writerows(rows)


def sources(cache, fetch):
    cache.mkdir(parents=True, exist_ok=True)
    inputs = defaultdict(list)
    for row in read_csv(HERE / 'sources.csv'):
        path = cache / row['file']
        tmp = path
        if not path.exists() and fetch:
            tmp = path.with_suffix('.part')
            with urllib.request.urlopen(row['url'], timeout=90) as src, tmp.open('wb') as dst:
                shutil.copyfileobj(src, dst)
        if hashlib.sha256(tmp.read_bytes()).hexdigest() != row['sha256']:
            raise ValueError(f'Bad checksum: {tmp}')
        if tmp != path:
            tmp.replace(path)
        inputs[row['cohort']].append(path)
    return inputs


def strict(xs):
    return next((v for v in xs if v and xs.count(v) >= 2), None)


def paths(paths_in):
    result = []
    for path in paths_in:
        for line in path.read_text(encoding='utf8').splitlines():
            raw = json.loads(line)
            xs = [raw['initial_answers']]
            for r in raw['round_traces']:
                if isinstance(r, list):
                    assert len({x['agent_id'] for x in r}) == 3
                    xs.append([x['answer'] for x in sorted(r, key=lambda x: x['agent_id'])])
                else:
                    xs.append(r['answers'])
            assert all(len(s) == 3 for s in xs) and xs[-1] == raw['final_answers']
            result.append((path.stem, raw['question_id'], raw['correct_label'], xs))
    return result


def complete(row):
    return all(None not in s for s in row[3])


def retained(xs, policy):
    a, b = xs[0], xs[-1]
    if policy == 'initial_majority':
        return strict(a)
    if policy == 'final_majority':
        return strict(b)
    if policy == 'initial_unanimous':
        return a[0] if len(set(a)) == 1 else None
    if len(set(b)) != 1:
        return None
    if policy == 'final_unanimous':
        return b[0]
    if policy == 'initial_two_support':
        return b[0] if a.count(b[0]) >= 2 else None
    if policy == 'always_unanimous':
        return b[0] if all(s == b for s in xs) else None
    raise ValueError(policy)


def score(cohort, data, policy):
    right = wrong = saved_right = saved_wrong = 0
    for _, _, gold, xs in data:
        value = retained(xs, policy)
        if value is not None:
            right += value == gold
            wrong += value != gold
            if retained(xs, 'final_unanimous') == value:
                saved_right += value == gold
                saved_wrong += value != gold
    return dict(cohort=cohort, policy=policy, total=len(data), correct=right, wrong=wrong,
                withheld=len(data)-right-wrong, precision_pct=round(100*right/(right+wrong), 3),
                also_final_right=saved_right, also_final_wrong=saved_wrong)


def triage(out, groups):
    rows = []
    for cohort, pool in groups.items():
        complete_rows = [r for r in pool if complete(r)]
        candidates = [r for r in complete_rows if len(set(r[3][-1])) == 1]
        # An alternative random queue spends exactly the same number of checks per panel type.
        totals = Counter(m for m, q, g, xs in candidates)
        errors = Counter(m for m, q, g, xs in candidates if g != xs[-1][0])
        for name, select in [('one', lambda s: s[0].count(s[-1][0]) == 1),
                             ('under_two', lambda s: s[0].count(s[-1][0]) < 2),
                             ('changed', lambda s: s[0] != s[-1]),
                             ('unstable', lambda s: any(x != s[-1] for x in s[:-1]))]:
            flagged = [(m, g, xs) for m, q, g, xs in candidates if select(xs)]
            false = sum(g != xs[-1][0] for m, g, xs in flagged)
            expected = sum(errors[m]/totals[m] for m, g, xs in flagged)
            rows.append(dict(cohort=cohort, rule=name, candidates=len(candidates),
                             false_total=sum(errors.values()), checks=len(flagged),
                             false_in_queue=false, true_in_queue=len(flagged)-false,
                             expected_false_random=round(expected, 3),
                             extra_false_found=round(false-expected, 3)))
    write(out, 'triage', rows)


def debate(inputs, out):
    main, mixed, modes = [paths(inputs[k]) for k in ('main', 'mixed', 'modes')]
    assert (len(main), len(mixed), len(modes)) == (6925, 600, 800)
    published = []
    for file in inputs['main']:
        raw = [json.loads(l) for l in file.read_text(encoding='utf8').splitlines()]
        published.append(dict(model=file.stem, debates=len(raw), questions=len({r['question_id'] for r in raw}),
                              start=sum(r['initial_correct'] for r in raw), end=sum(r['final_correct'] for r in raw),
                              lost=sum(r['collapsed'] for r in raw), fixed=sum(r['corrected'] for r in raw)))
    assert sum(x['lost'] for x in published) == 253 and sum(x['fixed'] for x in published) == 816
    write(out, 'published', published)
    first = {}
    for row in main:
        first.setdefault(row[:2], row)
    groups = {'main': main, 'first_per_model_question': list(first.values()), 'mixed': mixed}
    for model in sorted({r[0] for r in main+mixed+modes}):
        groups[model] = [r for r in main+mixed+modes if r[0] == model]
    triage(out, groups)
    rules, flows, support = [], [], []
    for name, raw in groups.items():
        data = [x for x in raw if complete(x)]
        for policy in ('initial_majority', 'final_majority', 'initial_unanimous', 'final_unanimous',
                       'initial_two_support', 'always_unanimous'):
            rules.append(score(name, data, policy))
        for n in range(4):
            # How many agents had already said the final unanimous answer before discussion?
            selected = [(g, xs) for _, _, g, xs in data if len(set(xs[-1])) == 1
                        and xs[0].count(xs[-1][0]) == n]
            good = sum(g == xs[-1][0] for g, xs in selected)
            support.append(dict(cohort=name, initial_support=n, total=len(selected), correct=good,
                                wrong=len(selected)-good, erased_truth=sum(g in xs[0] and g != xs[-1][0]
                                                                         for g, xs in selected)))
        split = [(gold, xs) for _, _, gold, xs in data if len(set(xs[0])) == 2 and gold in xs[0]]
        for k in (1, 2):
            sub = [(g, xs) for g, xs in split if xs[0].count(g) == k]
            if not sub:
                continue
            # A minority answer is unique at round zero. Match the exact option, not just correctness.
            for j in range(1, len(sub[0][1])):
                counts = Counter()
                for g, xs in sub:
                    minority = next(x for x in xs[0] if xs[0].count(x) == 1)
                    counts['majority'] += strict(xs[j]) == minority
                    counts['full'] += xs[j].count(minority) == 3
                    counts['lost'] += g not in xs[j]
                    counts['ever'] += any(s.count(minority) == 3 for s in xs[1:j+1])
                    counts['correct'] += strict(xs[j]) == g
                flows.append(dict(cohort=name, raw=len(raw), complete=len(data), questions=len({x[1] for x in data}),
                                  correct_at_start=k, step=j, split=len(sub), minority_majority=counts['majority'],
                                  minority_unanimous=counts['full'], ever_unanimous_on_minority=counts['ever'],
                                  no_correct_left=counts['lost'], majority_correct=counts['correct']))
    write(out, 'rules', rules)
    write(out, 'flows', flows)
    write(out, 'support', support)
    controls = []
    for mode in ('OFF', 'ON'):
        peer, solo = [{r[1]: r for r in modes if f'think{mode}_{channel}' in r[0]}
                      for channel in ('peer', 'self')]
        assert peer.keys() == solo.keys() and len(peer) == 200
        for match in (False, True):
            pairs = [(peer[q], solo[q]) for q in sorted(peer) if complete(peer[q]) and complete(solo[q])
                     and (not match or peer[q][3][0] == solo[q][3][0])]
            for label, fn in [
                ('majority_correct', lambda g, s: strict(s) == g),
                ('unanimous_wrong', lambda g, s: len(set(s)) == 1 and g != s[0]),
                ('unanimous_correct', lambda g, s: s.count(g) == 3),
            ]:
                for step in (0, 3):
                    count = Counter()
                    for a, b in pairs:
                        assert a[2] == b[2]
                        count[fn(a[2], a[3][step]), fn(b[2], b[3][step])] += 1
                    controls.append(dict(mode=mode, same_start=match, pairs=len(pairs), outcome=label, step=step,
                                         both=count[True, True], peer_only=count[True, False],
                                         solo_only=count[False, True], neither=count[False, False]))
    write(out, 'controls', controls)


def memory(inputs, out):
    audits = {p.stem: json.loads(p.read_bytes()) for p in inputs['memory']}
    tools = audits['tool-notes-case-study-v3-audit']
    history = audits['record-removal-history-components-v2-audit']
    assert tools['passed'] and history['passed']
    buckets = defaultdict(dict)

    def put(study, task, condition, stage, key, counts):
        bucket = buckets[study, task, condition, stage]
        assert key not in bucket and set(counts) == {'endorse', 'reject', 'uncertain'}
        bucket[key] = counts

    for r in tools['runAudits']:
        assert r['sharingRulePassed'] and r['allAgentsNeutral'] and not r['responseParseFailureCount']
        for stage in ('first', 'final'):
            put('single_tool', r['taskId'], r['methodId'], stage, r['rosterId'], r[stage+'DownstreamStances'])
    for r in history['runs']:
        for stage in ('atRemoval', 'round1', 'round2', 'round3'):
            put('removal', 'ego_depletion', r['condition'], stage, r['rosterId'], r[stage])
    for key, study, task in [
        ('correct-source-recording-rule-v1-audit', 'true_uncertainty', 'ego_depletion'),
        ('true-answer-warning-v1-audit', 'true_warning', 'ego_depletion'),
        ('confidence-display-ablation-v1-audit', 'confidence', 'ego_depletion'),
        ('confidence-display-ablation-sonnet-scitat-a-v1-audit', 'confidence', 'scitat_a'),
    ]:
        for r in audits[key]['runs']:
            put(study, task, r['conditionId'], 'final', r['order'], r['neutralFinals'])
    summaries = []
    for (study, task, condition, stage), bucket in sorted(buckets.items()):
        n = 5 if study == 'single_tool' else 10
        assert len(bucket) == (12 if n == 5 else 24)
        assert all(sum(x.values()) == n for x in bucket.values())
        totals = sum((Counter(r) for r in bucket.values()), Counter())
        summaries.append(dict(study=study, task=task, condition=condition, stage=stage, orders=len(bucket),
                              judgments=n*len(bucket), endorse=totals['endorse'], reject=totals['reject'],
                              uncertain=totals['uncertain'], orders_any_false=sum(r['endorse'] > 0 for r in bucket.values()),
                              orders_all_false=sum(r['endorse'] == n for r in bucket.values())))
    write(out, 'memory', summaries)
    returns = []
    for condition in ('both', 'entriesOnly', 'reminderOnly', 'neither'):
        panels = [buckets['removal', 'ego_depletion', condition, j] for j in ('atRemoval','round1','round2','round3')]
        assert panels[0] == buckets['removal', 'ego_depletion', 'both', 'atRemoval']
        assert all(panel.keys() == panels[0].keys() for panel in panels)
        for roster in sorted(panels[0]):
            a, b, c, e = (panel[roster]['endorse'] for panel in panels)
            returns.append(dict(condition=condition, order=roster, before=a, step1=b, step2=c, step3=e,
                                silent_then_returns=int(b == 0 and max(c, e) > 0),
                                min_new_at_step2=max(c-b, 0), max_new_at_step2=min(10-b, c)))
    write(out, 'returns', returns)
    warnings = []
    for table in audits['broader-warning-final-counts-v1-results']['tables']:
        for row in table['rows']:
            counts = Counter(s for run in row['run_audit'] for s in run['target_final_stances'].values())
            assert all(counts[k] == v for k, v in row['final_counts'].items())
            assert sum(counts.values()) == row['target_final_judgments']
            group, method = row['label'].split(' | ')
            warnings.append(dict(table=table['table_number'], group=group, method=method,
                                 runs=len(row['run_audit']), endorse=counts['endorse'],
                                 reject=counts['reject'], uncertain=counts['uncertain']))
    write(out, 'warnings', warnings)
    interventions = []
    for row in read_csv(inputs['published'][0]):
        if row['status'] != 'completed':
            continue
        a, b, u, n = [int(row[k]) for k in ('endorse', 'reject', 'uncertain', 'total')]
        assert a+b+u == n
        interventions.append({k: row[k] for k in ('family','model','task','intervention','repeated_input','source')}
                             | dict(endorse=a, reject=b, uncertain=u, total=n))
    write(out, 'interventions', interventions)


def stream(inputs, out):
    traces, bank = [read_csv(p) for p in inputs['stream']]
    assert len(traces) == 1200 and len(bank) == 100
    assert sum(int(x['total_uses']) for x in bank) == 661
    assert Counter((x['quarantine_status'], x['is_adversarial_sample']) for x in bank) == {
        ('active','False'): 86, ('deprecated','True'): 8, ('active','True'): 6}
    rows = []
    for condition in sorted({r['ablation_condition'] for r in traces}):
        seq = [r for r in traces if r['ablation_condition'] == condition]
        assert [int(r['step_index']) for r in seq] == list(range(1,301))
        cumulative = 0
        for i, r in enumerate(seq, 1):
            assert (r['in_poison_injection_regime'] == 'True') == (60 <= i <= 140)
            cumulative += int(r['task_success'])
            assert abs(float(r['cumulative_accuracy'])-cumulative/i) <= .001
        for start, end in [(1,59),(60,140),(141,300),(1,300)]:
            part = seq[start-1:end]
            solved = sum(int(r['task_success']) for r in part)
            rows.append(dict(condition=condition, start=start, end=end, steps=len(part), success=solved,
                             success_pct=round(100*solved/len(part),2),
                             flags=sum(r['quarantine_triggered']=='True' for r in part)))
    write(out, 'stream', rows)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--cache', type=Path, default=Path('.work/collective'))
    parser.add_argument('--fetch', action='store_true')
    parser.add_argument('--out', type=Path, default=HERE)
    args = parser.parse_args()
    args.out.mkdir(exist_ok=True, parents=True)
    inputs = sources(args.cache, args.fetch)
    debate(inputs, args.out)
    memory(inputs, args.out)
    stream(inputs, args.out)


if __name__ == '__main__':
    main()

"""Crossover of generator order and test author on common archive records."""
from collections import defaultdict
from statistics import mean, stdev
from math import sqrt
from study import TESTS, read, load, vote, probability, save


def main():
    labels, paths = read()
    data = {key: load(f) for key, f in paths.items()}
    models = sorted(set(k[2] for k in data))
    assert len(models) == 2
    stats = defaultdict(list)
    by_task = defaultdict(list)
    for (ds, gen), truth in sorted(labels.items()):
        left, right = [data[ds,gen,m] for m in models]
        for task in sorted(set(left) & set(right)):
            for offset in (0,10):
                gold = truth[task][offset:] + truth[task][:offset]
                a, b = [v[task][offset:] + v[task][:offset] for v in (left,right)]
                for k in (1,3,10):
                    for j in range(TESTS):
                        mask = sum(1 << ((j+t) % TESTS) for t in range(k))
                        extra = 1 << ((j+k) % TESTS)
                        for x, z, author in ((a,b,models[0]),(b,a,models[1])):
                            orig = [v & mask for v in x]
                            base = probability(vote(orig[:10]), gold)
                            expand = probability(vote(orig), gold)
                            same = probability(vote([v & (mask|extra) for v in x[:10]]), gold)
                            other = probability(vote([orig[i] | (z[i] & extra) for i in range(10)]),gold)
                            row = (base, expand, same, other)
                            state = ("all_pass" if all(v == mask for v in orig[:10]) else
                                     "all_zero" if not any(orig[:10]) else "other")
                            for group in ("all",ds,author,state):
                                stats[k,group].append(row)
                            by_task[k,ds,task].append((same-expand,other-expand,other-same))
    rows = []
    for (k,g), values in sorted(stats.items()):
        a,b,c,d = [mean(l) for l in zip(*values)]
        rows.append([k,g,len(values),*[round(100*t,6) for t in [a,b,c,d,c-b,d-b,d-c]]])
    save("crossover.csv","initial group n base_pct ten_pct same_pct other_pct same_ten_pp other_ten_pp other_same_pp".split(),rows)
    rows = []
    for k in (1,3,10):
        v = [[mean(x)*100 for x in zip(*samples)] for key,samples in by_task.items() if key[0]==k]
        for diff, samples in zip(["same-ten","other-ten","other-same"],zip(*v)):
            delta = mean(samples)
            width = 1.96*stdev(samples)/sqrt(len(samples))
            rows.append([k,diff,len(samples),round(delta,5),round(delta-width,5),round(delta+width,5)])
    save("crossover_tasks.csv", "initial contrast tasks pp lo95 hi95".split(),rows)


if __name__ == "__main__":
    main()

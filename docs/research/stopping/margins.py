"""Paired one-action contrasts, conditional on the visible starting state."""
from collections import defaultdict
from statistics import mean
from policy import states, save


def main():
    grouped = defaultdict(list)
    for ds, task, info, obs in states():
        for k in (1, 2, 3):
            start = obs[1,k]
            for split in (ds,"all"):
                grouped[split,k,info[1,k]].append(
                    ((ds,task),start,obs[2,k]-start,obs[1,k+1]-start))
    rows = []
    for (split,k,state), values in sorted(grouped.items()):
        tasks = len({v[0] for v in values})
        base, code, test = [mean(xs) for xs in list(zip(*values))[1:]]
        rows.append([split,k,state,len(values),tasks,
                     *[round(v*100,5) for v in (base,code,test,code/k,test-code)]])
    save("margins.csv","split suites state scenarios tasks stop_pct code_pp test_pp code_pp_per_block test_minus_code_pp",rows)


if __name__ == "__main__":
    main()

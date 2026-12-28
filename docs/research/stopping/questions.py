"""Idealized ask-or-stop calculation on RegretBench intent partitions."""
import csv
import json
from statistics import mean
from zipfile import ZipFile
from inputs import HERE, sources


def derive(records, dominant):
    for case in records:
        intents = case["intents"]
        n = len(intents)
        facets = [v["variable_id"] for v in case["latent_variables"]]
        answers = [[i["slots"][v] for i in intents] for v in facets]
        # Uniform or a known most likely intent, rotated across all labels.
        priors = [[1/n]*n] if not dominant else [
            [dominant if i == mode else (1-dominant)/(n-1) for i in range(n)]
            for mode in range(n)]
        results = []
        for prior in priors:
            baseline = max(prior)
            def value(partition):
                best = {}
                for tag, mass in zip(partition,prior):
                    best[tag] = max(best.get(tag,0),mass)
                return sum(best.values())
            vals = list(map(value,answers))
            results.append((baseline,vals[0],max(vals),value(zip(*answers))))
        yield tuple(map(mean,zip(*results)))


def main():
    rows = []
    with ZipFile(sources("regret")[0]) as z:
        for domain in ("ProductRecommendation","OpenDomainQA"):
            records = [json.loads(z.read(n)) for n in z.namelist()
                       if f"/{domain}/test/" in n and n.endswith(".json")]
            assert len(records) == {"ProductRecommendation":377,"OpenDomainQA":6286}[domain]
            for dominant in (0,0.7,0.9):
                block = list(derive(records,dominant))
                baseline, first, best, full = map(mean,zip(*block))
                for timely in (1,0.5):
                    for cost in (0,0.05,0.10,0.20):
                        net = [timely*(b-a)-cost for a,_,b,_ in block]
                        ask = sum(x>1e-10 for x in net)
                        rows.append([domain,len(block),dominant or "uniform",timely,cost,
                                     sum(b>1-1e-10 for _,_,b,_ in block),
                                     sum(c>1-1e-10 for _,_,_,c in block),
                                     ask,*[round(x,7) for x in
                                     (baseline,first,best,full,mean(net),mean(max(0,x) for x in net))]])
    with (HERE/"questions.csv").open("w",encoding="utf-8",newline="") as out:
        w=csv.writer(out,lineterminator="\n")
        w.writerow("domain cases prior timely cost separable_one separable_all ask stop first best full always_net selective_net".split())
        w.writerows(rows)


if __name__ == "__main__":
    main()

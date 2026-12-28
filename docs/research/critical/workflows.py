"""Replay actual task durations on a fixed DAG. No workflow is executed."""
from collections import defaultdict, Counter
import csv
from datetime import datetime
import hashlib
import json
from pathlib import Path
from statistics import median, mean
from urllib.request import urlopen
from graph import order, finish
from joins import save, HERE

CACHE=Path(".work/critical")


def records():
    with (HERE/"sources.csv").open(encoding="utf-8") as f:
        for row in csv.DictReader(f):
            p=CACHE/row["file"]
            if not p.exists():
                p.parent.mkdir(parents=True,exist_ok=True)
                payload=urlopen(row["url"],timeout=120).read()
                if hashlib.sha256(payload).hexdigest()!=row["sha256"]:
                    raise ValueError(p)
                p.write_bytes(payload)
            raw=p.read_bytes()
            if hashlib.sha256(raw).hexdigest()!=row["sha256"]:
                raise ValueError(p)
            w=json.loads(raw)["workflow"]
            spec,execution=w["specification"]["tasks"],w["execution"]
            parents={t["id"]:t["parents"] for t in spec}
            labels={t["id"]:t["name"].split("_ID")[0] for t in spec}
            duration={t["id"]:round(1e6*t["runtimeInSeconds"]) for t in execution["tasks"]}
            assert parents.keys()==duration.keys() and len(spec)==len(parents)==len(execution["tasks"])
            stamp=execution["executedAt"]
            start=(datetime.strptime(stamp,"%m-%d-%yT%H:%M:%S%z") if stamp[2]=="-"
                   else datetime.fromisoformat(stamp)).timestamp()
            yield p.parent.name,p.stem,start,execution["makespanInSeconds"],parents,labels,duration


def effects(ids,parents,labels,d):
    total,path=finish(ids,parents,d,True)
    # Any path missing the modified task/type remains unchanged.
    node=Counter()
    stage=Counter()
    for i in path:
        case=d.copy()
        case[i] /= 2
        node[i]=total-finish(ids,parents,case)
    for k in {labels[i] for i in path}:
        case={i:v/2 if labels[i]==k else v for i,v in d.items()}
        stage[k]=total-finish(ids,parents,case)
    return total,path,node,stage


def select(candidates,ranking,truth):
    best=max(ranking.get(i,0) for i in candidates)
    tied=[i for i in candidates if ranking.get(i,0)==best]
    return (len(tied),sum(truth[i] for i in tied)/len(tied),
            sum(truth[i]>0 for i in tied)/len(tied))


def main():
    data=list(records())
    summary=defaultdict(list)
    detail,inventory=[],[]
    for family,key,start,wall,parents,labels,actual in data:
        ids,children=order(parents)
        base,path,real,realstage=effects(ids,parents,labels,actual)
        samples=defaultdict(list)
        count=0
        for f,_,begin,elapsed,_,types,d in data:
            if f==family and begin+elapsed<=start:
                count+=1
                for i,v in d.items():
                    samples[types[i]].append(v)
        missing=sum(k not in samples for k in labels.values())
        inventory.append([family,key,len(ids),sum(map(len,parents.values())),sum(v==0 for v in actual.values()),
                          wall,base/1e6,len(path),max(real.values())/1e6,max(realstage.values())/1e6,
                          count,missing])
        if not count:
            continue
        med={k:median(v) for k,v in samples.items()}
        fallback=median(med.values())
        pred={i:med.get(labels[i],fallback) for i in ids}
        _,forecast,benefit,stage=effects(ids,parents,labels,pred)
        work=Counter()
        critical=Counter()
        links=Counter()
        degree={i:len(children[i]) for i in ids}
        for i,k in labels.items():
            work[k]+=pred[i]
            links[k]+=degree[i]
        for i in forecast:
            critical[labels[i]]+=pred[i]
        for scope,members,truth,strategies in (
            ("node",ids,real,dict(uniform={},links=degree,longest=pred,
                                  path_longest={i:pred[i] for i in forecast},delta=benefit,upper=real)),
            ("type",list(work),realstage,dict(uniform={},links=links,work=work,
                                             path_work=critical,delta=stage,upper=realstage))):
            for policy,rank in strategies.items():
                ties,saved,positive=select(members,rank,truth)
                detail.append([family,key,scope,policy,len(members),ties,saved/1e6,100*saved/base,positive])
                for group in (family,"all"):
                    summary[group,scope,policy].append((saved/base,positive,saved,max(truth.values())))
    agg=[]
    for (group,scope,policy),v in sorted(summary.items()):
        ratios,hit,sec,best=zip(*v)
        agg.append([group,scope,policy,len(v),100*mean(ratios),100*median(ratios),100*mean(hit),
                    sum(sec)/1e6,100*sum(sec)/sum(best) if sum(best) else ""])
    save("inventory.csv","family run nodes edges zero observed_s critical_s path_nodes best_node_s best_type_s earlier missing",inventory)
    save("decisions.csv","family run scope policy choices tied saved_s saved_pct positive",detail)
    save("dag.csv","family scope policy graphs mean_pct median_pct positive_pct sum_saved_s captured_pct",agg)


if __name__=="__main__":
    main()

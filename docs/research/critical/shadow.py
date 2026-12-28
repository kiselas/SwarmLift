"""Read a remaining-work snapshot. Print advice only. No live actions or telemetry."""
import argparse
import json
import math
from pathlib import Path
from statistics import mean
from graph import order, finish


def number(value, field):
    if type(value) not in (int,float) or not math.isfinite(value) or value<0:
        raise ValueError(f"{field} must be a nonnegative finite number")
    return value


def analyze(snapshot):
    if not isinstance(snapshot,dict) or not isinstance(snapshot.get("tasks"),list):
        raise ValueError("expected an object containing a tasks array")
    tasks=snapshot["tasks"]
    owners={}
    deps={}
    times={}
    last={}
    for task in tasks:
        if not isinstance(task,dict):
            raise ValueError("expected a task object")
        i,owner=task.get("id"),task.get("owner")
        if not all(isinstance(s,str) and s.strip() for s in (i,owner)) or i in deps:
            raise ValueError("each task needs a unique id and a nonempty owner")
        pred=task.get("after",[])
        if not isinstance(pred,list) or not all(isinstance(s,str) for s in pred):
            raise ValueError(f"invalid dependencies for {i}")
        deps[i]=pred.copy()
        # A worker has one slot. Array order fixes its local queue.
        if owner in last and last[owner] not in deps[i]:
            deps[i].append(last[owner])
        last[owner]=i
        owners[i]=owner
        values=task.get("remaining_s")
        if not isinstance(values,list) or not values:
            raise ValueError(f"{i}: remaining_s requires at least one scenario")
        times[i]=[number(v,i) for v in values]
    ids,_=order(deps)
    if len(set(map(len,times.values())))!=1:
        raise ValueError("scenarios must align across all tasks")
    interventions=snapshot.get("interventions")
    if not isinstance(interventions,dict) or not interventions:
        raise ValueError("interventions must map eligible workers to speedup and overhead_s")
    cases=[{i:times[i][k] for i in ids} for k in range(len(times[ids[0]]))]
    base=[finish(ids,deps,d) for d in cases]
    rows=[]
    for owner,opt in interventions.items():
        if owner not in last or not isinstance(opt,dict):
            raise ValueError(f"invalid intervention for {owner}")
        factor=number(opt.get("speedup"),"speedup")
        if factor<=1:
            raise ValueError("speedup must be greater than one")
        cost=number(opt.get("overhead_s",0),"overhead_s")
        local=[]
        net=[]
        for d,baseline in zip(cases,base):
            changed={i:(v/factor if owners[i]==owner else v) for i,v in d.items()}
            local.append(sum(d[i]-changed[i] for i in ids if owners[i]==owner)-cost)
            net.append(baseline-finish(ids,deps,changed)-cost)
        rows.append(dict(owner=owner,load_net_s=mean(local),team_net_s=mean(net),
                         worst_s=min(net),by_scenario_s=net))
    def winners(field):
        best=max(r[field] for r in rows)
        return sorted(r["owner"] for r in rows if best>1e-8 and abs(r[field]-best)<1e-8)
    return dict(mode="shadow",baseline_s=base,by_load=winners("load_net_s"),
                by_finish=winners("team_net_s"),ranking=sorted(rows,key=lambda r:-r["team_net_s"]))


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("snapshot",type=Path)
    try:
        advice=analyze(json.loads(cli.parse_args().snapshot.read_text(encoding="utf-8-sig")))
        print(json.dumps(advice,ensure_ascii=False,indent=2,allow_nan=False))
    except (OSError,ValueError,OverflowError) as err:
        cli.error(str(err))

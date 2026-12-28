"""What if an unfinished run already has a returnable patch? No text or code read."""
from collections import defaultdict, Counter
from hashlib import sha256
import sys
import pyarrow.parquet as pq
from common import HERE, weights, save

sys.path.insert(0,str(HERE.parent/"stopping"))
from inputs import sources


def records():
    directories = {f.parent for f in sources("lag")}
    for d in sorted(directories):
        if not (d.name.endswith("verified") or d.name.endswith("minisweagent") or
                d.name.endswith("multilingual")):
            continue
        scores={(r["instance_id"],r["patch_id"]):int(r["resolved"])
                for r in pq.read_table(d/"patches.parquet",
                columns=["instance_id","patch_id","resolved"]).to_pylist()}
        for r in pq.read_table(d/"trajectories.parquet",
                columns=["instance_id","step_patch_ids","stop","resolved"]).to_pylist():
            name=r["instance_id"]
            repo=name.rsplit("-",1)[0]
            assert name.rsplit("-",1)[1].isdigit()
            ids=r["step_patch_ids"]
            end=r["stop"]
            def grade(t):
                if t>=end:
                    return int(r["resolved"])
                return scores[name,ids[t-1]] if ids[t-1] else 0
            for t in (20,40,60):
                if t>=end:
                    continue
                now=ids[t-1]
                state="empty" if not now else "steady"
                if now:
                    for delay in range(10):
                        if ids[t-delay-2]!=now:
                            state="recent" if delay<5 else "older"
                            break
                for extra in (10,20):
                    yield t,extra,d.name,repo,state,grade(t),grade(t+extra),int(r["resolved"])


def main():
    def fold(repo):
        return int(sha256(repo.encode()).hexdigest(),16)%3
    grouped=defaultdict(list)
    for t,extra,*r in records():
        grouped[t,extra].append(r)
    report,detail,signals=[],[],[]
    for (t,extra),data in sorted(grouped.items()):
        # Within each configuration, withhold an entire project when fitting.
        totals=defaultdict(Counter)
        held=defaultdict(Counter)
        stats=defaultdict(Counter)
        for cfg,repo,x,before,after,final in data:
            obs=dict(n=1,b=before,a=after,f=final,gain=max(0,after-before),loss=max(0,before-after))
            for state in (x,"all"):
                totals[cfg,state].update(obs)
                held[cfg,fold(repo),state].update(obs)
            stats[x].update(obs)
        for x,s in stats.items():
            signals.append([t,extra,x,s["n"],s["b"],s["a"],s["gain"],s["loss"],s["f"]])
        queues=defaultdict(list)
        for cfg,repo,x,before,after,final in data:
            def training(state):
                return totals[cfg,state]-held[cfg,fold(repo),state]
            local,base=training(x),training("all")
            assert base["n"]>0
            def est(key):
                return (local[key]+20*base[key]/base["n"])/(local["n"]+20)
            policies=dict(uniform=0,eventual=est("f"),next_pass=est("a"),
                          gain=est("gain"),delta=est("gain")-est("loss"),
                          recent=int(x=="recent"),empty=int(x=="empty"),upper=after-before)
            queues[cfg,fold(repo)].append((policies,before,after))
        combined=defaultdict(Counter)
        for (cfg,group),q in queues.items():
            n=len(q)
            for fraction in (0.2,0.5,1.0):
                slots=max(1, round(n*fraction))
                for name in (q[0][0] if fraction<1 else ["uniform"]):
                    w=weights([r[0][name] for r in q],slots)
                    gain=sum(f*max(0,a-b) for f,(_,b,a) in zip(w,q))
                    loss=sum(f*max(0,b-a) for f,(_,b,a) in zip(w,q))
                    start=sum(b for _,b,a in q)
                    detail.append([cfg,group,t,extra,fraction,name,n,start,slots,gain,loss,gain-loss])
                    combined[fraction,name].update(dict(n=n,start=start,slots=slots,gain=gain,loss=loss))
        for (frac,name),s in combined.items():
            net=s["gain"]-s["loss"]
            report.append([t,extra,frac,name,s["n"],s["start"],s["slots"],s["gain"],s["loss"],
                          net,100*net/s["slots"]])
    fields="age extra fraction policy active start slots gain loss net"
    save("patches.csv",fields+" per100",report)
    save("patches_by_run.csv","series fold "+fields,detail)
    save("states.csv","age extra state active start next gain loss final",signals)


if __name__=="__main__":
    main()

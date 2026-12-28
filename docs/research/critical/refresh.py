"""Re-evaluate remaining work without using unseen completion times for ranking."""
from collections import defaultdict
from statistics import median,mean
from workers import plan,impact
from workflows import order,records,select,save


def replay():
    data=list(records())
    for family,key,start,wall,parents,labels,actual in data:
        history=defaultdict(list)
        for f,_,begin,elapsed,_,types,d in data:
            if f==family and begin+elapsed<=start:
                for i,v in d.items():
                    history[types[i]].append(v)
        if not history:
            continue
        med={k:max(1,median(v)) for k,v in history.items()}
        est={i:med[labels[i]] for i in parents}
        ids,children=order(parents)
        who,fixed=plan(ids,children,parents,est)
        planned,initial=impact(fixed,est,who)
        ids,_=order(fixed)
        starts,ends={},{}
        for i in ids:
            starts[i]=max((ends[p] for p in fixed[i]),default=0)
            ends[i]=starts[i]+actual[i]
        for frac in (.25,.5,.75):
            t=planned*frac
            if max(ends.values())<=t:
                continue
            rem={i:[p for p in fixed[i] if ends[p]>t] for i in ids if ends[i]>t}
            age={i:max(0,t-starts[i]) for i in rem}
            seen=defaultdict(list)
            for i,e in ends.items():
                if e<=t:
                    seen[labels[i]].append(actual[i])
            recent={k:median(v) for k,v in seen.items() if len(v)>=3}
            old={i:max(1,est[i]-age[i]) for i in rem}
            refreshed={i:max(1,recent.get(labels[i],est[i])-age[i]) for i in rem}
            residual={i:max(1,recent.get(labels[i],est[i])-age[i],age[i]) for i in rem}
            elapsed={j:max((age[i] for i in rem if who[i]==j),default=0) for j in (0,1)}
            busy={j:int(any(who[i]==j and starts[i]<=t for i in rem)) for j in (0,1)}
            load={j:sum(v for i,v in old.items() if who[i]==j) for j in (0,1)}
            _,state=impact(rem,old,who)
            _,updated=impact(rem,refreshed,who)
            _,guard=impact(rem,residual,who)
            base,real=impact(rem,{i:actual[i]-age[i] for i in rem},who)
            assert abs(base-(max(ends.values())-t))<1e-4
            for name,rank in dict(uniform={},busy=busy,load=load,frozen=initial,age=elapsed,remaining=state,
                                  recent=updated,guard=guard,upper=real).items():
                ties,saved,_=select([0,1],rank,real)
                yield family,key,frac,name,base/1e6,saved/1e6,100*saved/base,ties,sum(busy.values())


def main():
    report=list(replay())
    agg=defaultdict(list)
    for f,k,h,n,b,s,r,t,count in report:
        for x in (f,"all","both" if count==2 else "single"):
            agg[x,h,n].append((s,r))
    summary=[]
    for (f,h,n),rows in sorted(agg.items()):
        sec,pct=zip(*rows)
        summary.append([f,h,n,len(rows),mean(pct),median(pct),sum(sec)])
    save("refresh.csv","family run planned_fraction policy remaining_s saved_s saved_pct ties active_workers",report)
    save("refresh_summary.csv","family planned_fraction policy active mean_pct median_pct saved_s",summary)


if __name__=="__main__":
    main()

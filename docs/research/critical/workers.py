"""Two fixed serial workers, assigned by a forecast list schedule."""
from collections import defaultdict
from statistics import median, mean
from graph import order,finish
from workflows import records,select,save


def plan(ids,children,parents,estimated):
    # Larger predicted remaining chain first. Resolve ties by task ID.
    rank={}
    for i in reversed(ids):
        rank[i]=estimated[i]+max((rank[j] for j in children[i]),default=0)
    fixed={i:list(parents[i]) for i in ids}
    owner={}
    done={}
    free=[0,0]
    last=[None,None]
    for i in sorted(ids,key=lambda i:(-rank[i],i)):
        # Equal zero durations could invalidate rank-only topological order.
        if any(p not in done for p in parents[i]):
            raise ValueError("use positive scheduling estimates")
        release=max((done[p] for p in parents[i]),default=0)
        j=min(range(2),key=lambda j:(max(release,free[j]),free[j],j))
        if last[j] and last[j] not in fixed[i]:
            fixed[i].append(last[j])
        owner[i]=j
        last[j]=i
        done[i]=free[j]=max(release,free[j])+estimated[i]
    return owner,fixed


def impact(deps,d,who):
    ids,_=order(deps)
    base=finish(ids,deps,d)
    return base,{j:base-finish(ids,deps,{i:(t/2 if who[i]==j else t) for i,t in d.items()})
                 for j in (0,1)}


def main():
    data=list(records())
    detail=[]
    groups=defaultdict(list)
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
        base,real=impact(fixed,actual,who)
        _,edges=impact(fixed,est,who)
        _,plain=impact(parents,est,who)
        load={j:sum(v for i,v in est.items() if who[i]==j) for j in (0,1)}
        for name,rank in dict(uniform={},load=load,dependencies=plain,queue=edges,upper=real).items():
            ties,saved,_=select([0,1],rank,real)
            detail.append([family,key,name,ties,base/1e6,saved/1e6,100*saved/base,
                           real[0]/1e6,real[1]/1e6])
            for group in (family,"all"):
                groups[group,name].append((saved/base,saved,abs(real[1]-real[0])/base,ties))
    summary=[]
    for (group,name),values in sorted(groups.items()):
        rate,seconds,gap,ties=zip(*values)
        summary.append([group,name,len(values),100*mean(rate),100*median(rate),sum(seconds)/1e6,
                        100*median(gap),ties.count(2)])
    save("workers.csv","family run policy ties base_s saved_s saved_pct if_first_s if_second_s",detail)
    save("workers_summary.csv","family policy graphs mean_pct median_pct saved_s median_gap_pct ties",summary)


if __name__=="__main__":
    main()

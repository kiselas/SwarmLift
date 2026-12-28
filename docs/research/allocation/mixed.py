"""Cross different worker configurations and tasks. No test row in any training pool."""
from collections import defaultdict, Counter
from hashlib import sha256
from common import save, weights
from minutes import pool, TASKS


def folds(items,seed):
    items=sorted(items,key=lambda k:sha256(((str(seed)+":" if seed else "")+repr(k)).encode()).digest())
    return [items[j::5] for j in range(5)]


def rate(samples,age):
    active=[(t,y) for t,y in samples if t>age]
    den=len(active)+1
    return (sum(t<=age+60 and y for t,y in active)/den,
            sum(t<=age+60 for t,y in active)/den,
            sum(y for t,y in samples)/len(samples),len(samples))


def queues(data,age,seed=0):
    for configs in folds(data,seed):
        for tasks in folds(TASKS,seed):
            # One config per task. Hold out the entire 11 x 14 rectangle.
            workers = {k:rate([p for task in TASKS if task not in tasks
                               for p in data[k][task]],age) for k in configs}
            other = {(k,t):rate([p for j in data if j not in configs and j[1]!=k[1]
                                  and j[3]!=k[3] for p in data[j][t]],age)
                     for k in configs for t in tasks}
            for offset in range(len(configs)):
                for split in range(5):
                    batch=[]
                    for i,t in enumerate(tasks):
                        k=configs[(i+offset)%len(configs)]
                        time,passed=data[k][t][split]
                        if time<=age:
                            continue
                        w,wfast,wpass,_=workers[k]
                        x,xfast,xpass,ref_n=other[k,t]
                        win=passed*(time<=age+60)
                        scores=dict(uniform=0,worker=w,worker_speed=wfast,worker_success=wpass,
                                    task=x,task_speed=xfast,task_success=xpass,
                                    product=w*x,average=(w+x)/2,upper=win)
                        batch.append((scores,win,ref_n,t))
                    if batch:
                        yield batch


def main():
    data=pool()
    rows,concentration=[],[]
    for age in (60,180,300,600):
        stats=defaultdict(Counter)
        picked=defaultdict(Counter)
        wins=defaultdict(Counter)
        for q in queues(data,age):
            n=len(q)
            for quota,count in (("one",1),("fifth",(n+4)//5)):
                for name in q[0][0]:
                    w=weights([r[0][name] for r in q],count)
                    s=stats[quota,name]
                    s.update(dict(active=n,slots=count,success=sum(f*r[1] for f,r in zip(w,q)),
                                  queues=1,available=sum(r[1] for r in q)))
                    for f,r in zip(w,q):
                        picked[quota,name][r[-1]]+=f
                        wins[quota,name][r[-1]]+=f*r[1]
        for (quota,name),s in stats.items():
            rows.append([age,quota,name,s["queues"],s["active"],s["slots"],s["available"],
                         s["success"],100*s["success"]/s["slots"]])
            p=picked[quota,name]
            freq=sorted(p,key=p.get,reverse=True)
            concentration.append([age,quota,name,sum(v>0 for v in p.values()),
                                  sum(p[t] for t in freq[:5])/s["slots"],
                                  sum(wins[quota,name][t] for t in freq[:5])/s["success"]])
    sensitivity=[]
    for seed in range(10):
        count=0
        wins=Counter()
        for q in queues(data,180,seed):
            count+=1
            for name in q[0][0]:
                w=weights([r[0][name] for r in q],1)
                wins[name]+=sum(f*r[1] for f,r in zip(w,q))
        sensitivity.extend([seed,name,count,v,100*v/count] for name,v in wins.items())
    save("sensitivity.csv","seed policy queues success per100",sensitivity)
    save("mixed.csv","age quota policy queues active slots possible success per100",rows)
    save("concentration.csv","age quota policy tasks_ever_selected top5_slots_share top5_success_share",concentration)


if __name__=="__main__":
    main()

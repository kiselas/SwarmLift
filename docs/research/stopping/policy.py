"""Replay finite code/test/stop choices. Costs are scenarios, not API prices."""
from collections import defaultdict, Counter
import csv
from math import sqrt
from statistics import mean, stdev
import sys
from inputs import HERE

sys.path.insert(0,str(HERE.parent/"falsification"))
from study import read, load, vote, probability, TESTS

# Grid coordinates count blocks of ten solutions and suites. All routes to
# (n,k) have tested the same n*k blocks, including the initial block.
CELLS = [(n,k) for k in range(1,5) for n in (1,2)]
DS = ["humaneval+","mbpp+","livecodebench"]
PRICES = (0,0.001,0.0025,0.005,0.01,0.02)


def states():
    gold, files = read()
    data = {key:load(path) for key,path in files.items()}
    models = sorted({key[2] for key in data})
    for (ds,gen), tasks in sorted(gold.items()):
        left,right = [data[ds,gen,m] for m in models]
        for task in sorted(set(left) & set(right)):
            for offset in (0,10):
                truth = tasks[task][offset:] + tasks[task][:offset]
                a,b = [v[task][offset:] + v[task][:offset] for v in (left,right)]
                for x,y in ((a,b),(b,a)):
                    for start in (0,4,8):
                        mask = [0]*20
                        context,payoffs = {},{}
                        for n,k in CELLS:
                            if n == 1:
                                src = x if k%2 else y
                                bit = 1 << ((start+k-1)%TESTS)
                                mask = [old | (v & bit) for old,v in zip(mask,src)]
                            seen = mask[:10*n]
                            leaders = vote(seen)
                            # No held-out status or unopened column in the state.
                            hits = sum(v!=0 for v in seen)
                            full = sum(v.bit_count()==k for v in seen)
                            if hits==0:
                                state = "none"
                            elif full==len(seen):
                                state = "all"
                            elif hits==len(seen):
                                state = "each_some"
                            elif hits <= len(seen)//2:
                                state = "minority"
                            else:
                                state = "majority"
                            context[n,k] = state
                            payoffs[n,k] = probability(leaders,truth)
                        yield ds,task,context,payoffs


def edges(cell):
    n,k=cell
    if n==1:
        yield (2,k)
    if k<4:
        yield (n,k+1)


def fit(rows,brackets,code_price,test_price):
    """Policy evaluation backward on training tasks, then freeze before transfer."""
    rules = {}
    future = {}
    fixed = {}
    # Use one common tie-breaker: stop first, then fewer pairs, then fewer candidates.
    def cost(cell):
        n,k=cell
        return brackets*(n*k-1)+code_price*(n-1)+test_price*(k-1)
    for cell in reversed(CELLS):
        immediate=[obs[cell]-cost(cell) for _,_,_,obs in rows]
        fixed[cell]=sum(immediate)/len(rows)
        groups=defaultdict(list)
        for i,(_,_,info,_) in enumerate(rows):
            groups[info[cell]].append(i)
        future[cell]=immediate.copy()
        for state, members in groups.items():
            for strategy in ("one_step","backward"):
                candidate,benefit = cell,0.
                for option in sorted(edges(cell),key=lambda q:(cost(q),q)):
                    if strategy=="backward":
                        gain=sum(future[option][i]-immediate[i] for i in members)
                    else:
                        gain=sum(rows[i][3][option]-cost(option)-immediate[i] for i in members)
                    if gain>benefit+1e-10:
                        candidate,benefit=option,gain
                rules[strategy,cell,state]=candidate
                if strategy=="backward" and candidate!=cell:
                    for i in members:
                        future[cell][i]=future[candidate][i]
    best=max(CELLS,key=lambda q:(fixed[q],-cost(q),-q[0],-q[1]))
    return cost,rules,best


def follow(strategy,rules,info):
    cell=(1,1)
    while True:
        nxt=rules.get((strategy,cell,info[cell]),cell)
        if cell==nxt:
            return cell
        cell=nxt


def save(name,header,rows):
    with (HERE/name).open("w",encoding="utf-8",newline="") as out:
        w=csv.writer(out,lineterminator="\n")
        w.writerow(header.split())
        w.writerows(rows)


def main():
    dataset=list(states())
    assert len(dataset)==33336
    results,plans,contrasts=[],[],[]
    scenarios=[(p,0,0) for p in PRICES]+[(0.0025,0.005,0),(0.0025,0,0.005)]
    for p,c,t in scenarios:
        collected=defaultdict(list)
        paired=defaultdict(list)
        for held in DS:
            train=[r for r in dataset if r[0]!=held]
            test=[r for r in dataset if r[0]==held]
            cost,rules,best=fit(train,p,c,t)
            for (method,cell,state),nxt in sorted(rules.items()):
                plans.append([p,c,t,held,method,*cell,state,
                              "stop" if nxt==cell else "code" if nxt[0]>cell[0] else "test"])
            for ds,task,info,obs in test:
                choices={"stop":(1,1),"ten":(2,1),"suite":(1,2),"full":(2,4),
                         "fixed_train":best,"one_step":follow("one_step",rules,info),
                         "backward":follow("backward",rules,info)}
                vals={}
                for method,cell in choices.items():
                    n,k=cell
                    vals[method]=obs[cell]-cost(cell)
                    row=(obs[cell],vals[method],n*k-1,n-1,k-1,int(cell==(1,1)),
                         max(obs[cell]-obs[1,1],0),max(obs[1,1]-obs[cell],0))
                    collected[ds,method].append(row)
                    collected["all",method].append(row)
                paired[ds,task].append([vals["backward"]-vals[m] for m in ("stop","fixed_train","one_step")])
        for (split,method),values in sorted(collected.items()):
            results.append([p,c,t,split,method,len(values),*[round(sum(x)/len(x),7) for x in zip(*values)]])
        taskmeans=[[mean(v) for v in zip(*bucket)] for bucket in paired.values()]
        for method,scores in zip(("stop","fixed_train","one_step"),zip(*taskmeans)):
            point=mean(scores)*100
            width=196*stdev(scores)/sqrt(len(scores))
            contrasts.append([p,c,t,method,len(scores),round(point,5),round(point-width,5),round(point+width,5)])
    save("policies.csv","pair_block code_extra suite_extra held strategy scenarios pass net blocks code suites stop_now gain loss",results)
    save("rules.csv","pair_block code_extra suite_extra held strategy blocks_live suites_live state decision",plans)
    save("contrasts.csv","pair_block code_extra suite_extra backward_vs tasks net_pp low high",contrasts)


if __name__=="__main__":
    main()

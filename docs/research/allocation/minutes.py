"""Queue replay using archived completion times. Only ordinary development tasks."""
from collections import defaultdict, Counter
from hashlib import sha256
from pathlib import Path
from statistics import mean
import sys
from common import HERE, weights, save

sys.path.insert(0,str(HERE.parent/"retry"))
from study import inputs

# Restrict to a fixed subset of general software, math, data and media tasks.
TASKS = """adaptive-rejection-sampler bn-fit-modify build-cython-ext build-pmars build-pov-ray
caffe-cifar-10 cancel-async-tasks chess-best-move circuit-fibsqrt cobol-modernization
code-from-image compile-compcert constraints-scheduling count-dataset-tokens
db-wal-recovery distribution-search extract-moves-from-video financial-document-processor
fix-git fix-ocaml-gc gcode-to-text git-multibranch gpt2-codegolf headless-terminal
hf-model-inference install-windows-3.11 kv-store-grpc large-scale-text-editing
largest-eigenval llm-inference-batching-scheduler log-summary-date-ranges mailman
make-doom-for-mips make-mips-interpreter mcmc-sampling-stan merge-diff-arc-agi-task
modernize-scientific-stack mteb-leaderboard mteb-retrieve multi-source-data-merger
nginx-request-logging overfull-hbox path-tracing path-tracing-reverse polyglot-c-py
polyglot-rust-c portfolio-optimization prove-plus-comm pypi-server pytorch-model-cli
pytorch-model-recovery qemu-startup query-optimize raman-fitting regex-chess regex-log
reshard-c4-data rstan-to-pystan sam-cell-seg schemelike-metacircular-eval sparql-university
sqlite-db-truncate sqlite-with-gcov torch-pipeline-parallelism torch-tensor-parallelism
train-fasttext tune-mjcf video-processing winning-avg-corewars write-compressor""".split()


def pool():
    data = inputs(Path(".work/retry"),"--fetch" in sys.argv)
    runs = {}
    for key, group in sorted(data.items()):
        if key[0]!="TB" or len(group)!=89 or any(len(v)!=5 for v in group.values()):
            continue
        runs[key] = {}
        for task in TASKS:
            trials = group[task]
            assert all(t and t>0 for _,_,t in trials)
            # Deterministic shuffle of archive indices, independent of outcomes.
            order = sorted(range(5),key=lambda i:sha256(repr((key,task,i)).encode()).digest())
            runs[key][task] = [(trials[i][2],trials[i][0]) for i in order]
    assert len(runs)==55 and len(set(TASKS))==len(TASKS)
    return runs


def measure(runs, age, window):
    total = defaultdict(Counter)
    agent = defaultdict(Counter)
    model = defaultdict(Counter)
    def outcomes(t,y):
        return dict(n=1,success=y,active=int(t>age),finish=int(age<t<=age+window),
                    win=int(age<t<=age+window)*y,eventual=int(t>age)*y)
    for k,g in runs.items():
        for task,rows in g.items():
            for t,y in rows:
                obs=outcomes(t,y)
                for c in (total[task],agent[k[1],task],model[k[3],task]):
                    c.update(obs)
    # Training excludes every configuration using either the tested agent or model.
    for k,g in runs.items():
        ref = {}
        for task,rows in g.items():
            hist=total[task].copy()
            hist.subtract(agent[k[1],task])
            hist.subtract(model[k[3],task])
            for t,y in rows:
                hist.update(outcomes(t,y))
            ref[task]=hist
        for split in range(5):
            queue = []
            for task,rows in g.items():
                t,y=rows[split]
                if t<=age:
                    continue
                a = ref[task]
                den = a["active"]
                # Add one to the denominator. Only eventual adds half a success.
                success = a["success"]/a["n"]
                likelihood = (a["eventual"]+.5)/(den+1)
                own = [e for j,e in enumerate(rows) if j!=split and e[0]>age]
                score = dict(uniform=0,easy=success,hard=-success,
                             middle=success*(1-success),eventual=likelihood,
                             fast=a["finish"]/(den+1),minute=a["win"]/(den+1),
                             own=sum(z*(s<=age+window) for s,z in own)/(1+len(own)),
                             upper=y*(t<=age+window))
                queue.append((score,y*(t<=age+window),int(t<=age+window),min(window,t-age),y*(t<=age+60)))
            if queue:
                yield k,split,queue


def main():
    data = pool()
    print(len(TASKS),len(data),sum(len(v) for g in data.values() for v in g.values()))
    report, groups, equal = [], [], []
    for age in (60,180,300,600):
        for window in (60,120,300):
            stats=defaultdict(Counter)
            for k,split,q in measure(data,age,window):
                n=len(q)
                for quota,slots in (("one",1),("fifth",(n+4)//5),("half",(n+1)//2),("all",n)):
                    for name in (q[0][0] if quota!="all" else ["uniform"]):
                        w=weights([r[0][name] for r in q],slots)
                        win,finish,seconds=[sum(f*r[j] for f,r in zip(w,q)) for j in (1,2,3)]
                        for group in ("all",k[1]):
                            stats[group,quota,name].update(dict(queues=1,active=n,slots=slots,win=win,
                                                            finish=finish,spent=seconds))
                # Exactly n minutes reserved. Mix two slot lengths when n is not divisible.
                if window>60:
                    mult=window//60
                    for name in ("uniform","easy","eventual","fast","minute","upper"):
                        scores = [r[0][name] for r in q]
                        m, rem = divmod(n,mult)
                        # Extra non-divisible minutes are spread equally over unselected rows.
                        w = weights(scores,m) if m else [0]*n
                        add = rem/(n-m)
                        wins=sum(f*r[1]+(1-f)*add*r[4] for f,r in zip(w,q))
                        stats["equal",mult,name].update(dict(slots=n,win=wins))
            for (group,quota,name),s in stats.items():
                if group=="equal":
                    equal.append([age,window,name,s["slots"],s["win"],100*s["win"]/s["slots"]])
                    continue
                row=[age,window,quota,name,s["queues"],s["active"],s["slots"],s["win"],
                     100*s["win"]/s["slots"],s["finish"],s["spent"]]
                if group=="all":
                    report.append(row)
                    if window==60 and quota=="all":
                        equal.append([age,window,name,s["slots"],s["win"],100*s["win"]/s["slots"]])
                elif window==60 and quota=="fifth":
                    groups.append([group,*row])
    fields="age window quota policy queues active slots success per100 completed used_seconds"
    save("minutes.csv",fields,report)
    save("by_agent.csv","agent "+fields,groups)
    save("equal.csv","age window policy reserved_minutes success per100",equal)


if __name__=="__main__":
    main()

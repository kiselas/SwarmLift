"""Replay a single fork/join at the time of the last issue. Published timings only."""
from collections import Counter, defaultdict
from datetime import datetime
import csv
import gzip
from hashlib import file_digest
import json
from pathlib import Path
from statistics import median

HERE=Path(__file__).resolve().parent
SRC=Path(".work/critical/trace.gz")
SHA="9d265eae69a31cae203848bea936f018148eed7ca8bf56050c5abe96da0b4e6b"


def save(name,header,rows):
    with (HERE/name).open("w",encoding="utf-8",newline="") as f:
        writer=csv.writer(f,lineterminator="\n")
        writer.writerow(header.split())
        for row in rows:
            writer.writerow(round(x,6) if isinstance(x,float) else x for x in row)


def time_ms(s):
    return round(datetime.fromisoformat(s).timestamp()*1000)


def load():
    with SRC.open("rb") as f:
        assert file_digest(f,"sha256").hexdigest()==SHA
    batches=defaultdict(list)
    counts=defaultdict(Counter)
    with gzip.open(SRC) as f:
        for line in f:
            r=json.loads(line)
            tools=r["tools"]
            provider=r["provider"]
            c=counts[provider]
            c["rounds"]+=1
            if len(tools)<2:
                continue
            c["multi"]+=1
            if any(not t["emitted_at"] or not t["result_at"] for t in tools):
                c["missing"]+=1
                continue
            start=max(time_ms(t["emitted_at"]) for t in tools)
            live=[(time_ms(t["result_at"])-start,start-time_ms(t["emitted_at"]),
                   t["input_chars"] or 0,t["tool_name"]) for t in tools]
            live=tuple(v for v in live if v[0]>0)
            if len(live)<2:
                continue
            c["overlap"]+=1
            row=(r["session_id"],live)
            batches[provider].append(row)
            if sum(t[-1] in ("Agent","Task") for t in live)>=2:
                c["agents"]+=1
                batches["agents"].append(row)
                if all(t[-1]=="Agent" for t in live):
                    batches["only_agent"].append(row)
    keys="rounds multi missing overlap agents"
    save("coverage.csv","provider "+keys,[[p,*[c[k] for k in keys.split()]] for p,c in counts.items()])
    return batches


def replay(rows,wait,policy,cap=False):
    # Units are ms. A helper halves remaining duration, at most one call.
    session=defaultdict(list)
    selected=possible=0
    for sid,original in rows:
        live=[(t-wait,age+wait,size) for t,age,size,_ in original if t>wait]
        gain=0.
        if live:
            selected+=1
            a,b=sorted([t for t,_,_ in live]+[0],reverse=True)[:2]
            max_gain=min(60000 if cap else a/2,a-b)
            possible+=int(max_gain>0)
            weight=[{"uniform":0,"oldest":age,"latest":-age,"large":size,
                     "small":-size,"upper":t}[policy] for t,age,size in live]
            best=max(weight)
            if max_gain and any(t==a and v==best for (t,_,_),v in zip(live,weight)):
                gain=max_gain/weight.count(best)
        session[sid].append(gain)
    gains=[x for g in session.values() for x in g]
    return [selected,possible,sum(gains)/1000,sum(gains)/len(rows)/1000,
            sum(sum(g)/len(g) for g in session.values())/len(session)/1000,
            median(gains)/1000, (sum(gains)-max(sum(g) for g in session.values()))/1000]


def main():
    report,ceilings,capped=[],[],[]
    for name,rows in load().items():
        sessions=len(set(s for s,_ in rows))
        tails=[sorted((t for t,*_ in live),reverse=True)[:2] for _,live in rows]
        baseline=sum(a for a,b in tails)
        ceilings.append([name,len(rows),sessions,baseline/1000,sum(a==b for a,b in tails),
                         sum(a/2<=a-b for a,b in tails),sum(a-b for a,b in tails)/1000,
                         sum(min(a/2,a-b) for a,b in tails)/1000,
                         sum(min(60000,a-b) for a,b in tails)/1000])
        for wait in (0,1000,5000,15000,30000,60000):
            for policy in ("uniform","oldest","latest","large","small","upper"):
                if name in ("only_agent","agents"):
                    capped.append([name,len(rows),sessions,wait//1000,policy,*replay(rows,wait,policy,True)])
                report.append([name,len(rows),sessions,wait//1000,policy,*replay(rows,wait,policy)])
    save("joins.csv","subset rounds sessions total_tail_s tied full_half_gain remove_s half_s minute_s",ceilings)
    header="subset rounds sessions wait_s policy active possible saved_s mean_s session_mean_s median_s without_top_session_s"
    save("wait.csv",header,report)
    save("capped.csv",header,capped)


if __name__=="__main__":
    main()

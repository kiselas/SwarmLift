"""Inspect public exam statistics only. Never import code from the archive."""
import json
from hashlib import file_digest
from pathlib import Path
from statistics import mean
from zipfile import ZipFile
from common import save

ZIP = Path(".work/allocation/exams.zip")
SHA = "436cc5d63bbb463b169d5288803d83f57e66d2fa565392b61a42e6fa74d20a16"


def load(z, paths, key):
    a = json.loads(z.read(paths["lengths/"+key]))
    b = json.loads(z.read(paths["results/"+key]))["results"]
    grades = {r["file_path"]: r for r in b}
    assert len(a)==len(b)==len(grades)==50
    result = {}
    for r in a:
        path = r["file_path"]
        grade = grades[path]
        ev = grade["judge_evaluation"]["evaluations"]
        assert not grade["extraction_error"] and len(ev)==10
        assert [int(e["question"]) for e in ev]==list(range(1,11))
        tok = [r["per_question_tokens"].get(f"Q{i}",0) for i in range(1,11)]
        assert min(tok)>=0 and path not in result
        score = [int(e["correct"]) for e in ev]
        result[path] = (r["answers"],tok,score,r["scores"])
    return result


def main():
    with ZIP.open("rb") as f:
        assert file_digest(f,"sha256").hexdigest()==SHA
    positions, changes = [], []
    with ZipFile(ZIP) as z:
        paths = {i.split("/",1)[1]:i for i in z.namelist() if i.endswith(".json")}
        for domain in ("crux_3000","math_20000"):
            base = f"{domain}/q10/one_round_"
            models = sorted(k.split("/")[-1] for k in paths if
                            k.startswith(f"lengths/{base}baseline/fixed/orig/"))
            def read(mode, scheme, m):
                return load(z,paths,f"{base}{mode}/{scheme}/orig/{m}")
            assert len(models)==(4 if domain=="crux_3000" else 7)
            both, shifts = [], []
            for m in models:
                a,b = [read(mode,"fixed",m) for mode in ("baseline","explicit_plan")]
                rows, delta = [], []
                for key in a:
                    assert a[key][0]==b[key][0] and a[key][3]==b[key][3]
                    rows.append((a[key],b[key]))
                both.extend(rows)
                if domain=="math_20000":
                    u,v = [read("baseline",s,m) for s in ("align","reverse")]
                    for key in u:
                        ans,tok,hit,points = u[key]
                        ans2,tok2,hit2,points2 = v[key]
                        assert ans==ans2
                        if not sum(tok) or not sum(tok2):
                            continue
                        rising = [i for i in range(10) if points2[i]>points[i]]
                        def share(t):
                            return sum(t[i] for i in rising)/sum(t)
                        delta.append((share(points),share(points2),share(tok),share(tok2),
                                      sum(hit2[i]-hit[i] for i in rising),len(rising)))
                    shifts.extend(delta)
                for label,group in ((m[:-5],rows),("all",both)) if m==models[-1] else [(m[:-5],rows)]:
                    paired = [r for r in group if all(sum(v[1]) for v in r)]
                    for j,mode in enumerate(("baseline","explicit_plan")):
                        stats = [(sum(row[j][1][:5])/sum(row[j][1]),sum(row[j][2][:5])/5,
                                  sum(row[j][2][5:])/5,mean(row[j][2])) for row in paired]
                        positions.append([domain,label,mode,len(group),len(stats),
                                          *map(mean,zip(*stats)),mean(mean(r[j][2]) for r in group)])
                if delta:
                    for label,g in ((m[:-5],delta),("all",shifts)) if m==models[-1] else [(m[:-5],delta)]:
                        vals=[mean(t) for t in zip(*g)]
                        changes.append([label,len(g),*vals[:4],vals[3]-vals[2],
                                        sum(a[4] for a in g),sum(a[5] for a in g)])
    save("positions.csv","domain model policy exams paired first_token_share first_pass last_pass pass_paired pass_all",positions)
    save("prices.csv","model paired points_before points_after tokens_before tokens_after delta_tokens net_correct rising_items",changes)


if __name__=="__main__":
    main()

"""Summarize published MR-Coupler metadata without executing tests."""
from collections import Counter
import json
from urllib.request import urlopen
from reduce import CACHE, digest
from study import save

REV = "07f2c68cddfad81623520f67b17c3bf23ffbaf5e"
ROOT = "https://raw.githubusercontent.com/MR-Coupler/MR-Coupler.github.io/" + REV + "/data/"


def metadata(name, sha):
    path = CACHE / "MR-Coupler.github.io" / "data" / (name + ".json")
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        with urlopen(ROOT + path.name, timeout=90) as response:
            path.write_bytes(response.read())
    if digest(path) != sha:
        raise ValueError(path)
    return json.loads(path.read_bytes())


def main():
    human = metadata("Human-written-MTCs", "4172dbbd26512f5afb252dd87b234ac0d7e93dfb9003f9529b87eb283579aa4e")["MTCs"]
    sampled = metadata("Human-written-MTCs-100samples", "ff5509acfe739d7d7e29bc08ec8c4050cfe7f5b0978f0b57fefa492ec68115cf")["MTCs"]
    bugs = metadata("Bug-Revealing-MTCs", "593abcf791ef65bf4938051f1a6bfcec0d6f22534e4f31cf82519a1001131633")["bugs"]
    rows = []
    for group, records in [("human",human), ("sample",sampled)]:
        keys = {r["FQS"].split("(")[0] for r in records}
        rows.append([group,len(records),len({r["poj_link"] for r in records}),len(keys & bugs.keys()),""])
    links = Counter(r["issue"] for r in bugs.values())
    rows.append(["linked",len(bugs),len({s.lower().split("/")[3]+"/"+s.lower().split("/")[4] for s in links}),"",len(links)])
    save("metamorphic.csv","archive records projects exact_names_in_linked issue_urls".split(),rows)
    save("issue_counts.csv",["test_names_per_url","urls"],sorted(Counter(links.values()).items()))


if __name__ == "__main__":
    main()

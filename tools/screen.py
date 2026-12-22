"""Index claims and design cues in the *published abstracts*, without running agents.

Run from repository root with Python 3.10+. Requires the discovery snapshot or network.
Retain only cue matches, hashes and bibliographic IDs. No abstracts are redistributed.
"""
from collections import Counter, defaultdict
import csv
import math
import hashlib
import re
import time
import unicodedata
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "research"
CACHE = ROOT / ".work" / "arxiv"
# Word boundaries are applied to each alternative. Punctuation is normalized to spaces.
METHOD = {
    "parallel": r"multi ?agents?|agent teams?|swarms?|multiple agents|multiagent systems?|teams? of agents",
    "exchange": r"debat\w*|consensus|inter agent communication|message passing|agent communication|communication topolog\w*|collaborative reasoning",
    "selection": r"ensembl\w*|majority vot\w*|best of (?:n|k|\d+)|self consistency|rerank\w*|re rank\w*|candidate selection|patch selection|mixture of agents",
    "routing": r"rout(?:e|ing|er)s?|cascad(?:e|ing)s?|model selection|model switching|model allocation|delegat\w*",
    "budgeting": r"budget\w*|test time (?:compute|scaling)|adaptive comput\w*|inference time scaling|token allocation",
    "stopping": r"early (?:stopp\w*|exit\w*|terminat\w*)|restart\w*|when to stop|stopping (?:polic\w*|rules?|criteria)|failure predict\w*|loop detection",
    "judge": r"(?:llm|model)s? as (?:a )?judge\w*|(?:llm|language model|weak|automated) judges?|scalable oversight|weak to strong|reward models?|process reward\w*",
    "execution": r"unit tests?|test suites?|test case\w*|regression tests?|executable tests?|execution feedback|test generation|test driven|test based|program execution|test coverage|mutation testing|issue reproduction|formal verification",
    "correction": r"self (?:correct\w*|refin\w*|verif\w*|criti\w*|reflect\w*)|iterative refinement|reflexion",
    "memory": r"memor(?:y|ies)|experience (?:replay|reuse|transfer)|context (?:engineering|management|compression)|retriev\w* (?:histor\w*|experience\w*)",
    "adaptation": r"self (?:evol\w*|improv\w*)|agentic workflows?|workflow (?:search|optimi\w*)|evolutionary|agent optimi\w*|meta agent|continual learning|learning from (?:experience|feedback)",
    "audit": r"(?:data|benchmark|test set) (?:contamination|leakage)|benchmark (?:validity|reliability|saturation|transfer|selection|prediction)|(?:benchmark|evaluation) audit\w*|performance prediction",
}
DESIGN = {
    "agent": r"agents?|agentic|multiagent\w*|swe agent\w*",
    "code": r"software engineering|coding agents?|code (?:generation|repair|review|editing|completion)|program repair|repository level|swe bench\w*|swebench\w*|codebases?|bug fix\w*|patch(?:es)?|unit tests?",
    "swe": r"swe bench\w*|swebench\w*",
    "spend": r"costs?|latenc\w*|wall clock|inference time|tokens?|budgets?|runtime|api calls?|compute overhead|computational overhead",
    "matched": r"(?:equal|fixed|same|identical|matched|matching|constant|comparable|shared) (?:total |inference |reasoning |computational |generation |per task |test time |compute |token |api |llm ){0,2}(?:costs?|budgets?|tokens?|compute|calls?|resources?)|(?:budget|cost|compute|token|resource|flops) (?:matched|controlled|normalized|parity)|iso (?:cost|compute|budget)",
    "holdout": r"held out|holdout|out of (?:distribution|domain|sample)|unseen (?:tasks?|benchmarks?|models?|domains?|repositories|projects?|environments?|datasets?)|cross (?:domain|repository|project|model|dataset|benchmark|environment)s?|distribution shift\w*|temporal split\w*",
    "repeat": r"multiple (?:random )?(?:runs|seeds|trials|attempts)|repeated (?:runs|attempts|trials|evaluations|sampling|executions)|independent (?:runs|attempts|samples|trials|repetitions)|across (?:\w+ )?(?:seeds|runs)|\d+ seeds|run to run|pass k|pass at k",
    "uncertainty": r"confidence intervals?|bootstrap\w*|standard errors?|statistically significant|statistical significance|credible intervals?|95 (?:percent )?(?:ci|confidence)|paired (?:t |sign |statistical )?tests?|mcnemar\w*",
    "human_time": r"developer (?:productivity|time|effort)|human (?:time|effort|intervention\w*|workload|productivity)|review (?:time|effort|burden)|time (?:to completion|spent by)|person hours?|user effort|working time|human minutes?",
    "comparison": r"baselines?|compar(?:ed|ison|isons|ing) (?:to|with|against|of)|ablation\w*|outperform\w*|versus|vs|control group\w*",
    "ablation": r"ablat\w*|factorial|controlled (?:comparison\w*|experiments?)|counterfactual\w*",
    "qualification": r"fail(?:s|ed)? to (?:beat|outperform|improve|generalize|transfer|surpass|match)|does not (?:improve|transfer|generalize|outperform|consistently|necessarily|reliably)|no (?:significant|consistent|reliable|clear|measurable) (?:gain\w*|improvement\w*|benefit\w*|difference\w*|advantage\w*)|negative transfer|underperform\w*|diminishing returns|worsen\w*|degrad(?:e|es|ed|ing) (?:the )?(?:accuracy|quality|performance|reliability)|trade offs?|tradeoffs?",
    "overview": r"(?:this|our|a|we) (?:systematic |comprehensive )?(?:survey|literature review|systematic review|meta analysis)|we review",
}
RX = {k: re.compile(r"\b(?:" + pat + r")\b") for k, pat in {**METHOD, **DESIGN}.items()}


def load_feed(path, raw):
    for entry in ET.fromstring(raw).findall("{*}entry"):
        version = entry.findtext("{*}id").split("/")[-1]
        summary = " ".join(entry.findtext("{*}summary", "").split())
        if summary:
            path[version] = summary


def abstracts(versions):
    cache = {}
    CACHE.mkdir(parents=True, exist_ok=True)
    for path in CACHE.glob("*.xml"):
        load_feed(cache, path.read_bytes())
    missing = sorted(versions - cache.keys())
    for i in range(0, len(missing), 40):
        time.sleep(3.2)
        keys = missing[i:i+40]
        url = "https://export.arxiv.org/api/query?" + urllib.parse.urlencode(
            dict(id_list=",".join(keys), max_results=len(keys)))
        raw = urllib.request.urlopen(url, timeout=100).read()
        load_feed(cache, raw)
        name = hashlib.sha256(url.encode()).hexdigest()[:16]
        (CACHE / f"versions-{name}.xml").write_bytes(raw)
    if versions - cache.keys():
        raise ValueError(f"Exact versions unavailable: {sorted(versions-cache.keys())}")
    return cache


def screen():
    with (OUT / "papers.csv").open(encoding="utf-8") as f:
        papers = list(csv.DictReader(f))
    versions = {r["url"].split("/")[-1] for r in papers}
    if len(versions) != len(papers):
        raise ValueError("Duplicate versions")
    cache = abstracts(versions)
    reviewed = defaultdict(list)
    checks = set()
    findings = []
    by_id = {p["arxiv"]: p for p in papers}
    for chapter in ("deep-teams", "deep-routing", "deep-verification", "deep-memory", "overlap", "history"):
        for line in (OUT / (chapter + ".md")).read_text("utf-8").splitlines():
            if not line.startswith("| ["):
                continue
            key = re.search(r"arxiv\.org/(?:abs|pdf|html)/(\d{4}\.\d{4,5})", line)
            if not key:
                continue
            reviewed[key[1]].append(chapter)
            section = bool(re.search(r"\*\*Т\*\*|· Т|полный текст", line))
            if section:
                checks.add(key[1])
            source = by_id[key[1]]
            if source["url"].split("/")[-1] not in line:
                raise ValueError(f"Different source version: {key[1]}")
            notes = " ".join(cell.strip() for cell in line.strip("|").split("|")[1:])
            findings.append(dict(arxiv=key[1], title=source["title"], url=source["url"],
                                 chapter=chapter + ".md", reading="sections" if section else "abstract",
                                 note=notes.replace("**", "")))
    prior = set(re.findall(r"arxiv\.org/abs/(\d{4}\.\d{4,5})", (OUT / "evidence.md").read_text("utf-8")))
    titles = defaultdict(list)
    for paper in papers:
        titles[re.sub(r"\W+", "", paper["title"].lower())].append(paper["arxiv"])
    texts = []
    records = []
    for p in papers:
        version = p["url"].split("/")[-1]
        abstract = cache[version]
        normalized = unicodedata.normalize("NFKC", abstract).lower()
        normalized = re.sub(r"https?://\S+", " ", normalized)
        normalized = re.sub(r"[\W_]+", " ", normalized)
        texts.append(normalized)
        group = titles[re.sub(r"\W+", "", p["title"].lower())]
        hits = {name: m.group() for name, rx in RX.items() if (m := rx.search(normalized))}
        records.append(dict(arxiv=p["arxiv"], year=p["submitted"][:4], topics=p["topics"],
            title=p["title"], url=p["url"], chapters="|".join(reviewed.get(p["arxiv"], [])),
            reading=("sections" if p["arxiv"] in checks else "abstract" if p["arxiv"] in reviewed else "index"),
            prior=int(p["arxiv"] in prior), same_title="|".join(x for x in group if x != p["arxiv"]),
            methods="|".join(k for k in METHOD if k in hits),
            markers="|".join(k for k in DESIGN if k in hits),
            **{name: hits.get(name, "") for name in RX},
            abstract_sha256=hashlib.sha256(abstract.encode()).hexdigest()))
    if set(reviewed) - {p["arxiv"] for p in papers}:
        raise ValueError("The reviewed series includes an ID outside papers.csv")
    write("findings.csv", findings)
    add_terms(records, texts)
    return records


def add_terms(records, texts):
    """Describe every abstract by distinctive two-word phrases recurring in the sample."""
    # Keep frequency counts independent of repeated occurrences in a single document.
    stop = set(("the and are can out with that this those these their they from have has been for "
                "but into how which what our show using used than across such also each all more "
                "under over without one its two not does large language models model llms llm "
                "between while when both based paper new work through then where task tasks "
                "provide results about different propose first methods against from performance").split())
    phrases = []
    for text in texts:
        words = text.split()
        phrases.append(Counter(a + " " + b for a,b in zip(words, words[1:])
                               if min(len(a),len(b)) > 2 and a.isalpha() and b.isalpha()
                               and a not in stop and b not in stop))
    freq = Counter(w for doc in phrases for w in doc)
    for record, doc in zip(records, phrases):
        rank = {w: (1 + math.log(n))*math.log(len(records)/freq[w])
                for w,n in doc.items() if 3 <= freq[w] <= len(records)*0.20}
        record["phrases"] = "|".join(sorted(rank, key=lambda w: -rank[w])[:4])


def write(name, rows):
    with (OUT / name).open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def summarize(records):
    def counts(kind, group, subset):
        metrics = {k: sum(bool(r[k]) for r in subset) for k in RX}
        for pair in ("matched+holdout", "matched+repeat", "spend+human_time",
                     "spend+holdout", "matched+uncertainty", "holdout+repeat"):
            metrics[pair] = sum(all(r[k] for k in pair.split("+")) for r in subset)
        return dict(kind=kind, group=group, n=len(subset), **metrics)

    yield counts("all", "all", records)
    unique = [r for r in records if not r["same_title"] or r["arxiv"] < min(r["same_title"].split("|"))]
    yield counts("sensitivity", "unique_titles", unique)
    yield counts("sensitivity", "no_method_hit", [r for r in records if not r["methods"]])
    for k in RX:
        yield counts("cue", k, [r for r in records if r[k]])
    for field in ("year", "topics"):
        for value in sorted({v for r in records for v in r[field].split("|")}):
            yield counts(field, value, [r for r in records if value in r[field].split("|")])


if __name__ == "__main__":
    rows = screen()
    write("screening.csv", rows)
    write("signals.csv", list(summarize(rows)))
    print("Abstracts indexed:", len(rows), "Cited in thematic chapters:", sum(bool(r["chapters"]) for r in rows))

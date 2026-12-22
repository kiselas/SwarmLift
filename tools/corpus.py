"""Build a metadata-only discovery set. Python 3.10+, standard library."""
import csv
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".work" / "arxiv"
OUT = ROOT / "docs" / "research"
QUERIES = {
    "debate": "multi-agent debate|multi-agent collaboration|agent swarms|multi-agent discussion",
    "diversity": "model diversity|LLM ensembles|LLM ensemble|mixture-of-agents|error correlation|model complementarity|correlated errors|collective intelligence",
    "routing": "LLM routing|LLM routers|model routing|LLM router|routing LLMs|model selection|LLM cascades|LLM cascading|routerbench",
    "budget": "budget-aware|compute-optimal|test-time scaling|inference-time scaling|test-time compute|inference scaling",
    "oversight": "scalable oversight|weak-to-strong|weak-to-strong generalization|LLM-as-a-judge|LLM judges|reward hacking",
    "verification": "process reward|self-correction|self-verification|verifiers|verifying|self-refine|self-consistency|best-of-n",
    "tests": "patch correctness|patch selection|test generation|test case generation|test-time verification|code verification|patch validation|issue reproduction",
    "failures": "agent failures|agent failure|failure prediction|failure attribution|early stopping|when to stop|agent trajectories|agentic loops|coding agent trajectories",
    "evolution": "agent evolution|self-evolving agents|agentic workflow|workflow optimization|agent optimization|agent design|agentic system design|self-improving agents",
    "topology": "agent communication|communication topology|multi-agent coordination|agent networks|agent orchestration|multi-agent systems|agent teams",
    "memory": "agent memory|agent memories|memory for agents|memory for LLM agents|memory for language agents|experience replay|context engineering|context management",
    "software": "SWE-bench|software engineering agents|coding agents|software agents|repository-level|SWE agents|software engineering agent",
    "evaluation": "benchmark contamination|data contamination|benchmark leakage|benchmark saturation|agent evaluation|evaluating agents|agent benchmarks|benchmark reliability|benchmark validity",
    "transfer": "performance prediction|benchmark transfer|predicting performance|predicting model performance|model performance prediction|benchmark selection|benchmark prediction|benchmark generalization|benchmark compression|benchmark subsets",
    "economics": "cost-aware|cost-efficient|token efficiency|agent efficiency|cost-effective|cost optimization|token budget|agent cost|token consumption",
    "feedback": "learning from feedback|learning from experience|federated learning|continual learning|personalized agents|collective memory|shared memory|agent experience",
}
BASE = '(ti:"language model" OR ti:LLM OR ti:LLMs OR abs:LLMs OR abs:"large language models" OR abs:"language agents" OR abs:"coding agents")'
LIMIT = 200
END = "202612222359"


def query(terms):
    titles = " OR ".join(f'ti:"{term}"' for term in terms.split("|"))
    return f"{BASE} AND ({titles}) AND submittedDate:[202201010000 TO {END}]"


def fetch(label, terms):
    url = "https://export.arxiv.org/api/query?" + urllib.parse.urlencode(
        dict(search_query=query(terms), max_results=LIMIT, sortBy="relevance"))
    cache = CACHE / (label + ".xml")
    if not cache.exists():
        for attempt in range(4):
            time.sleep(3.2 * (attempt + 1))
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "SwarmLiftResearch/0.1"})
                data = urllib.request.urlopen(req, timeout=90).read()
                if not ET.fromstring(data).findall("{*}entry"):
                    raise ValueError("empty response")
                cache.write_bytes(data)
                break
            except (OSError, ValueError, ET.ParseError) as err:
                print(label, err, flush=True)
                if attempt == 3:
                    raise
    return ET.parse(cache).getroot()


def field(node, name):
    return " ".join(node.findtext("{*}" + name, "").split())


def write_csv(name, rows):
    with (OUT / name).open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main():
    CACHE.mkdir(parents=True, exist_ok=True)
    records, counts = {}, []
    for label, terms in QUERIES.items():
        feed = fetch(label, terms)
        entries = feed.findall("{*}entry")
        counts.append(dict(topic=label, total=field(feed, "totalResults"), fetched=len(entries),
                           retrieved=field(feed, "updated"), query=query(terms)))
        print(label, len(entries), counts[-1]["total"], flush=True)
        for e in entries:
            version = field(e, "id").split("/")[-1]
            key = re.sub(r"v\d+$", "", version)
            assert re.fullmatch(r"\d{4}\.\d{4,5}", key), version
            rec = records.setdefault(key, dict(arxiv=key, submitted=field(e, "published")[:10],
                updated=field(e, "updated")[:10], topics="", title=field(e, "title"),
                first_author=field(e.find("{*}author"), "name"), url="https://arxiv.org/abs/" + version))
            rec["topics"] = (rec["topics"] + "|" + label).strip("|")
    write_csv("search.csv", counts)
    write_csv("papers.csv", sorted(records.values(), key=lambda row: row["arxiv"]))
    print("Unique arXiv IDs:", len(records))


if __name__ == "__main__":
    main()

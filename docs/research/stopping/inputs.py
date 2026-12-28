"""Check pinned data; only public metadata and precomputed outcomes are analysed."""
import csv
from hashlib import sha256
from pathlib import Path
import urllib.request

CACHE = Path(".work/stopping")
HERE = Path(__file__).resolve().parent


def sources(study):
    result = []
    with (HERE/"inputs.csv").open(encoding="utf-8") as file:
        for record in csv.DictReader(file):
            if record["study"] != study:
                continue
            path = CACHE/record["file"]
            if not path.exists():
                path.parent.mkdir(parents=True,exist_ok=True)
                with urllib.request.urlopen(record["url"],timeout=180) as src:
                    payload = src.read()
                if sha256(payload).hexdigest() != record["sha256"]:
                    raise ValueError(path)
                path.write_bytes(payload)
            if sha256(path.read_bytes()).hexdigest() != record["sha256"]:
                raise ValueError(path)
            result.append(path)
    return result

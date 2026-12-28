"""Reduce published CodeRM execution logs to verdicts. Does not execute dataset code."""
import csv
import gzip
import hashlib
from pathlib import Path
import re
import tarfile

CACHE = Path(".work/falsification")
ARCHIVE = CACHE / "output.tar.gz"
LIMIT = 20
TESTS = 12


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024*1024), b""):
            h.update(chunk)
    return h.hexdigest()


def reduce():
    assert digest(ARCHIVE) == "728780d642f465e91f8619de1bae0cb3192519278e87014d546cee9921d4e6c5"
    regex = re.compile(rb'^\{"task_id": ("[^"]+"|[0-9]+), "sol_id": (1?[0-9]), "ut_id": ([0-9]|1[01]), "result": "([^"]+)"', re.M)
    with gzip.open(ARCHIVE) as gz, tarfile.open(fileobj=gz, mode="r|", bufsize=262144) as z:
        for t in z:
            if not t.isfile() or not t.name.endswith("100_sol_100_ut_result.jsonl"):
                continue
            _, ds, team, _, _ = t.name.split("/")
            assert re.fullmatch(r"[a-z0-9.+_-]+", ds + team)
            # Pass over large logs in bounded chunks, keeping only the requested rectangle.
            f = z.extractfile(t)
            path = CACHE / f"{ds}__{team}.csv"
            lines = matched = 0
            with path.open("w", newline="", encoding="utf-8") as out:
                w = csv.writer(out, lineterminator="\n")
                while chunk := f.read(2097152):
                    if not chunk.endswith(b"\n"):
                        chunk += f.readline()
                    lines += chunk.count(b"\n") + int(not chunk.endswith(b"\n"))
                    for m in regex.finditer(chunk):
                        matched += 1
                        if int(m[2]) < LIMIT and int(m[3]) < TESTS:
                            w.writerow([m[1].decode().strip('"'), int(m[2]), int(m[3]), m[4].decode()])
            print(ds, team, t.size, lines, matched, flush=True)
            assert matched > 0


if __name__ == "__main__":
    reduce()

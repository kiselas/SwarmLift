"""Shared tabulation and exact averaging at a tied boundary."""
import csv
from pathlib import Path

HERE = Path(__file__).resolve().parent


def save(name, header, rows):
    with (HERE/name).open("w", newline="", encoding="utf-8") as file:
        w = csv.writer(file, lineterminator="\n")
        w.writerow(header.split())
        for row in rows:
            w.writerow([round(x, 7) if isinstance(x, float) else x for x in row])


def weights(scores, slots):
    assert 0 < slots <= len(scores)
    cutoff = sorted(scores, reverse=True)[slots-1]
    fraction = (slots-sum(x>cutoff for x in scores))/scores.count(cutoff)
    return [fraction if x==cutoff else int(x>cutoff) for x in scores]

"""Evaluate finish times under explicit dependencies, with unlimited parallel slots."""
from collections import deque


def order(parents):
    children = {i: [] for i in parents}
    counts = {}
    for i, deps in parents.items():
        counts[i] = len(deps)
        if len(set(deps)) != len(deps):
            raise ValueError(f"duplicate dependency: {i}")
        for p in deps:
            if p not in children:
                raise ValueError(f"unknown prerequisite: {p}")
            children[p].append(i)
    queue = deque(i for i in parents if not counts[i])
    ids = []
    while queue:
        i = queue.popleft()
        ids.append(i)
        for j in children[i]:
            counts[j] -= 1
            if not counts[j]:
                queue.append(j)
    if not ids or len(ids) != len(parents):
        raise ValueError("empty graph or dependency cycle")
    return ids, children


def finish(ordering, parents, durations, path=False):
    end = {}
    for i in ordering:
        end[i] = durations[i] + (max(map(end.__getitem__, parents[i])) if parents[i] else 0)
    if not path:
        return max(end.values())
    last = max(end, key=end.get)
    route = [last]
    while parents[route[-1]]:
        route.append(max(parents[route[-1]], key=end.get))
    return end[last], route[::-1]

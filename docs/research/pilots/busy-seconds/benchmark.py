"""Deterministic busy-time benchmark for independently reviewed Python functions.

Supply a trusted callable to evaluate(). Never load or execute text from a
message, trace, model, or a proposed patch automatically.
"""
import random


EXAMPLES = [
    ([], 0, 10, 0),
    ([(0, 10)], 5, 5, 0),
    ([(0, 10)], 2, 4, 2),
    ([(1, 4), (2, 5)], 0, 10, 4),
    ([(-10, 1), (8, 20)], 0, 10, 3),
    ([(1, 9), (3, 4), (7, 10)], 0, 10, 9),
    ([(3, 3), (7, 1)], 0, 10, 0),
    ([(0, 3), (3, 6), (0, 3)], 0, 10, 6),
    ([(20, 40), (-2, 0), (10, 12)], 0, 10, 0),
    ([(7, 9), (0, 2), (1, 8), (9, 10)], 0, 10, 10),
    ([(-11, -9), (-10, -6), (-3, -1)], -10, -2, 5),
    ([(4, 6), (9, 10), (1, 5)], 0, 8, 5),
]


def cases():
    for spans, start, end, expected in EXAMPLES:
        yield 'fixed', spans, start, end, expected
    rng = random.Random(9711)
    for _ in range(1000):
        start, end = sorted(rng.choices(range(-16, 17), k=2))
        spans = [tuple(rng.choices(range(-30, 31), k=2)) for _ in range(rng.randrange(16))]
        # Independent oracle for small integer windows.
        expected = sum(any(a <= t < b for a, b in spans) for t in range(start, end))
        yield 'random', spans, start, end, expected
    yield 'large', [(0, 10**15), (3, 5)], -1, 10**15, 10**15
    yield 'large', [(i, i+2) for i in reversed(range(10000))], -1, 20000, 10001


def evaluate(fn):
    groups = {}
    example = None
    for group, spans, start, end, expected in cases():
        counts = groups.setdefault(group, dict(passed=0, total=0))
        counts["total"] += 1
        try:
            actual = fn(iter(spans), start, end)
        except Exception as exc:
            actual = type(exc).__name__
        if type(actual) is int and actual == expected:
            counts["passed"] += 1
        elif example is None:
            example = dict(spans=spans[:10], start=start, end=end, expected=expected, actual=actual)
    return dict(groups=groups, first_failure=example)

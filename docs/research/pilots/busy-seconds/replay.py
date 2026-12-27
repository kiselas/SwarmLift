"""Reviewed snapshots of busy_seconds implementations for this pilot only.

Do not use these as library code. Some implementations deliberately preserve
mistakes. No live inbox, model, credentials or connectivity are needed.
"""
from benchmark import evaluate


def solo(spans, start, end):
    """Return the number of seconds in the union of half-open intervals [a, b)
    from spans, clipped to [start, end). Reversed or empty spans are ignored.
    spans may be a one-shot iterable; it is consumed exactly once.
    """
    clipped = []
    for a, b in spans:
        lo = a if a > start else start
        hi = b if b < end else end
        if lo < hi:
            clipped.append((lo, hi))
    if not clipped:
        return 0
    clipped.sort()
    total = 0
    cur_lo, cur_hi = clipped[0]
    for lo, hi in clipped[1:]:
        if lo > cur_hi:
            total += cur_hi - cur_lo
            cur_lo, cur_hi = lo, hi
        elif hi > cur_hi:
            cur_hi = hi
    total += cur_hi - cur_lo
    return total


def raw(spans, start, end):
    # Sort intervals by start time
    sorted_spans = sorted(spans, key=lambda x: x.start)

    # Initialize variables
    total_duration = 0
    current_end = start

    # Iterate through sorted intervals
    for span in sorted_spans:
        # Check if the current interval overlaps with the start of the next interval
        if span.start <= current_end:
            # Update the total duration
            total_duration += span.end - current_end
            # Update the current end to the end of the current interval
            current_end = span.end

    return total_duration


def team(spans, start, end):
    clipped = []
    for a, b in spans:
        lo = a if a > start else start
        hi = b if b < end else end
        if lo < hi:
            clipped.append((lo, hi))
    if not clipped:
        return 0
    clipped.sort()
    total = 0
    cur_start, cur_end = clipped[0]
    for lo, hi in clipped[1:]:
        if lo <= cur_end:
            if hi > cur_end:
                cur_end = hi
        else:
            total += cur_end - cur_start
            cur_start, cur_end = lo, hi
    return total + (cur_end - cur_start)


def hybrid(spans, start, end):
    clipped = []
    for a, b in spans:
        if a < start:
            a = start
        if b > end:
            b = end
        if a < b:
            clipped.append((a, b))
    clipped.sort()
    total = 0
    cur_s = None
    cur_e = None
    for a, b in clipped:
        if cur_e is None or a > cur_e:
            if cur_e is not None:
                total += cur_e - cur_s
            cur_s, cur_e = a, b
        elif b > cur_e:
            cur_e = b
    if cur_e is not None:
        total += cur_e - cur_s
    return total


if __name__ == "__main__":
    for fn in (solo, raw, team, hybrid):
        print(fn.__name__, evaluate(fn))
    try:
        import full_prompt
    except NameError as error:
        print("full_prompt", type(error).__name__, str(error))
    else:
        raise AssertionError("Expected a load failure under Python 3.12")

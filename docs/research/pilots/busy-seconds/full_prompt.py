# Negative fixture. This reviewed response fails to load on Python 3.12.
from typing import List

def swarmlift(busy_seconds: List[Tuple[int, int]], start: int, end: int) -> int:
    """
    Calculate the number of seconds in the union of half-open intervals [a, b) clipped to [start, end).

    Parameters:
    - busy_seconds: A list of (a, b) pairs representing half-open intervals.
    - start: The start of the interval.
    - end: The end of the interval.

    Returns:
    - The number of seconds in the union of half-open intervals [a, b) clipped to [start, end).
    """
    # Sort the intervals by start time
    busy_seconds.sort(key=lambda x: x[0])

    # Initialize the result with the start time
    result = start

    # Iterate through the sorted intervals
    for a, b in busy_seconds:
        # If the current interval is not overlapping with the previous one, add the overlap
        if a <= result and b > result:
            result = max(result, b)
        # If the current interval is overlapping with the previous one, add the overlap
        elif a <= result and b <= result:
            result = max(result, b)

    return result

"""Splits the Quran into passages without ever cutting a verse."""

def chunks(durations, rukus, covered=(), target=40, limit=90):
    """durations/rukus: {verse_number: value}. Returns [(first, last)] ranges."""
    out, first, total, prev = [], None, 0, None
    for n in sorted(durations):
        if n in covered:
            if first: out.append((first, prev))
            first, total = None, 0
            continue
        if first and total + durations[n] > limit:
            out.append((first, prev)); first, total = None, 0
        first = first or n
        total += durations[n]; prev = n
        if total >= target and rukus.get(n) != rukus.get(n+1):
            out.append((first, n)); first, total = None, 0
    if first: out.append((first, prev))
    return out

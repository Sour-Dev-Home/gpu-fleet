"""Pick a shot's frames for the describe step (ADR 0104): 4 per second from the edge, at most 16, spread evenly.
Pure: frame times in, indexes out. The values are the ones the tuning measured; changing them is a new describe
version."""


def pick(times, duration, *, edge=0.2, fps=4.0, cap=16):
    if not times:
        return []
    if duration < 1.0:
        idx = list(range(len(times)))
    else:
        edge = min(edge, duration / 4)
        want, t = [], edge
        while t <= duration - edge + 1e-6:
            want.append(t)
            t += 1 / fps
        if want[-1] < duration - edge - 0.05:
            want.append(duration - edge)
        idx = sorted({min(range(len(times)), key=lambda i: abs(times[i] - w)) for w in want})
    if len(idx) > cap:
        idx = [idx[round(j * (len(idx) - 1) / (cap - 1))] for j in range(cap)]
    return sorted(set(idx))

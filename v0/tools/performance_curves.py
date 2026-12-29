"""Optional MPM-derived functions on *written* positions, not measured audio.

Use normalized x in [0,1]. Tempo is quarter notes/minute and length is
quarters. Inputs are finite binary64 values in a practical musical range.
No changes to directions, notes, rate keys, sample rounding or the score.
"""
from bisect import bisect_right
from dataclasses import dataclass
from fractions import Fraction
from math import cbrt, isfinite, log, log1p


def _check(*values):
    if any(type(v) not in (int, float) or not isfinite(v) for v in values):
        raise ValueError("Expected finite numbers")


def tempo_seconds(length, initial, target, x=1, *, mean_at=0.5, rate=1):
    """Elapsed seconds in one MPM tempo transition, excluding the next tempo."""
    _check(length, initial, target, x, mean_at, rate)
    if min(length, initial, target, rate) <= 0 or not 0 < mean_at < 1 or not 0 <= x <= 1:
        raise ValueError("Invalid tempo transition")
    scale = 60 * length / rate
    delta = target - initial
    if delta == 0 or not x:
        return x * scale / initial
    if mean_at == 0.5:
        return scale * log1p(x * delta / initial) / delta
    exponent = log(0.5) / log(mean_at)

    # Change the integration variable to u = x*t^4 to smooth steep starts.
    def f(t):
        return 4 * scale * x * t**3 / (initial + delta * (x * t**4)**exponent)

    def integrate(a, b, left, mid, right, tolerance, depth):
        m = (a+b)/2
        l, r = f((a+m)/2), f((m+b)/2)
        coarse = (b-a)*(left + 4*mid + right)/6
        fine = (b-a)*(left + 4*l + 2*mid + 4*r + right)/12
        correction = (fine-coarse)/15
        if abs(correction) <= tolerance:
            return fine + correction
        if depth == 0:
            raise ValueError("Tempo integration did not converge")
        return (integrate(a, m, left, l, mid, tolerance/2, depth-1)
                + integrate(m, b, mid, r, right, tolerance/2, depth-1))

    return integrate(0, 1, 0, f(0.5), f(1), 1e-9, 22)


def dynamics_progress(x, *, curvature=0, protraction=0):
    """Fraction of a dynamic transition. The caller supplies the level scale."""
    _check(x, curvature, protraction)
    if not 0 <= x <= 1 or not 0 <= curvature <= 1 or not -1 <= protraction <= 1:
        raise ValueError("Invalid transition shape")
    if x in (0, 1) or curvature == protraction == 0:
        return x
    if curvature == 1 and protraction == 0:
        u = (1 + cbrt(2*x-1))/2
    else:
        width = 1 - abs(protraction)
        x1 = curvature*width + max(0, protraction)
        x2 = (1-curvature)*width + max(0, protraction)
        lo, hi = 0, 1
        for _ in range(54):
            u = (lo + hi)/2
            if 3*u*(1-u)*((1-u)*x1 + u*x2) + u**3 < x:
                lo = u
            else:
                hi = u
    return u*u*(3-2*u)


def dynamics_value(x, initial, target, *, curvature=0, protraction=0):
    """MPM volume in the caller's explicit units, before any instrument mapping."""
    _check(initial, target)
    progress = dynamics_progress(x, curvature=curvature, protraction=protraction)
    return (1 - progress) * initial + progress * target


def rubato_position(x, *, intensity, late_start=0, early_end=1):
    """Position within one frame, before conversion to seconds."""
    _check(x, intensity, late_start, early_end)
    if intensity <= 0 or not 0 <= x <= 1 or not 0 <= late_start < early_end <= 1:
        raise ValueError("Invalid rubato window")
    return late_start + x**intensity * (early_end - late_start)


def _fraction(value):
    if type(value) in (int, Fraction):
        return Fraction(value)
    _check(value)
    return Fraction(str(value))


def articulated_duration(ticks, *, relative=1, change=0):
    """Single symbolic duration adjustment. Never silently shorten a requested cut."""
    ticks, relative, change = map(_fraction, (ticks, relative, change))
    if relative != 1 and change:
        raise ValueError("Choose either a duration ratio or a tick change")
    result = ticks * relative + change
    if ticks <= 0 or result <= 0:
        raise ValueError("Expected a positive sounding duration")
    return result


@dataclass(frozen=True)
class Tempo:
    """Explicit MPM tempo at a written tick. Beat length is a fraction of a whole."""
    at: int
    bpm: int | float | Fraction
    target: int | float | Fraction | None = None
    beat_length: int | float | Fraction = Fraction(1, 4)
    mean_at: float = 0.5


class TempoMap:
    """Sparse written ticks to seconds. A transition lasts to the next entry or end.

    Keep the entire step-only path rational, even for compound beats and stretches.
    Each continuous transition adds one integration at construction, then one for
    each requested interior position. No sampling at intervening ticks.
    """
    def __init__(self, quarter, end, entries):
        if type(quarter) is not int or type(end) is not int or min(quarter, end) <= 0:
            raise ValueError("Expected positive integral grid and length")
        entries = tuple(entries)
        self.end = end
        self.starts = tuple(row.at for row in entries)
        if not entries or self.starts[0] != 0:
            raise ValueError("Missing initial tempo")
        segments = []
        elapsed = Fraction(0)
        for row, stop in zip(entries, (*self.starts[1:], end), strict=True):
            if type(row.at) is not int or type(stop) is not int or row.at >= stop:
                raise ValueError("Expected increasing tempo ticks within the score")
            _check(row.mean_at)
            unit = 4 * _fraction(row.beat_length)
            initial = _fraction(row.bpm) * unit
            target = initial if row.target is None else _fraction(row.target) * unit
            if min(unit, initial, target) <= 0 or not 0 < row.mean_at < 1:
                raise ValueError("Invalid tempo entry")
            width = stop - row.at
            if initial == target:
                period = Fraction(60, quarter) / initial
                curve = None
                duration = period * width
            else:
                period = None
                curve = dict(length=width / quarter, initial=float(initial),
                             target=float(target), mean_at=row.mean_at)
                duration = tempo_seconds(**curve)
            segments.append((elapsed, width, period, curve))
            elapsed += duration
        self._segments = tuple(segments)
        self.duration = elapsed

    def __eq__(self, other):
        if not isinstance(other, TempoMap):
            return NotImplemented
        return (self.end, self.starts, self._segments) == (other.end, other.starts, other._segments)

    def seconds(self, tick):
        tick = _fraction(tick)
        if not 0 <= tick <= self.end:
            raise ValueError("Outside the tempo map")
        if tick == self.end:
            return self.duration
        i = bisect_right(self.starts, tick) - 1
        offset = tick - self.starts[i]
        elapsed, width, period, curve = self._segments[i]
        if not offset:
            return elapsed
        if curve is None:
            return elapsed + offset * period
        return elapsed + tempo_seconds(x=float(offset / width), **curve)

    def window(self, at, ticks, *, relative=1, change=0, delay=0):
        """Map both sounding boundaries after symbolic articulation, before rate scaling."""
        start = _fraction(at) + _fraction(delay)
        stop = start + articulated_duration(ticks, relative=relative, change=change)
        return self.seconds(start), self.seconds(stop)


class PerformanceClock:
    """Time a checked score in seconds before any audio or device latency.

    Use from_checked only after validating directions against this score.
    Hints are annotations, not timed events. A repeated frame costs O(1) space.
    """
    def __init__(self, score, directions, *, report=None):
        from directions import check_directions
        check_directions(directions, score, report=report)
        self._build(score, directions)

    @classmethod
    def from_checked(cls, score, directions):
        result = cls.__new__(cls)
        result._build(score, directions)
        return result

    def _build(self, score, directions):
        length = sum(m["ticks"] for m in score["measures"])
        rows = directions.get("tempos", [])
        events = {r["at"]: Tempo(r["at"], r["quartersPerMinute"]) for r in rows}
        if not events:
            raise ValueError("Missing initial tempo")
        for row in rows:
            if "transition" in row:
                start, t = row["at"], row["transition"]
                stop = t["until"]
                target = t["target"] if "target" in t else events[stop].bpm
                events[start] = Tempo(start, row["quartersPerMinute"], target, mean_at=t.get("meanTempoAt", .5))
                if stop < length:
                    events.setdefault(stop, Tempo(stop, target))
        base = events.copy()
        starts = sorted(base)
        for row in directions.get("stretches", []):
            tick = row["at"]
            bpm = _fraction(base[starts[bisect_right(starts, tick)-1]].bpm)
            for written, played in row["spans"]:
                events[tick] = Tempo(tick, bpm * Fraction(written, played))
                tick += written
            if tick < length:
                events.setdefault(tick, Tempo(tick, bpm))
        self.base = TempoMap(score["ticksPerQuarter"], length, (events[k] for k in sorted(events)))
        self.windows = tuple(directions.get("rubato", ()))
        self.end = length
        self.duration = self.base.duration

    def seconds(self, tick, *, rate=1):
        tick, rate = _fraction(tick), _fraction(rate)
        if rate <= 0:
            raise ValueError("Expected positive practice speed")
        i = bisect_right(self.windows, tick, key=lambda r: r["at"])-1
        if i >= 0:
            row = self.windows[i]
            start, end = row["at"], row["until"]
            if tick < end and row["intensity"] != 1:
                width = row.get("frameLength", end-start)
                dx = (tick-start) % width
                if dx:
                    tick += width * Fraction(rubato_position(float(dx / width), intensity=row["intensity"])) - dx
        return self.base.seconds(tick) / rate

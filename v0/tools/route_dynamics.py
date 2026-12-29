"""Read relative dynamics from a checked vocal score. No engine or default gain scale."""
from bisect import bisect_right
from dataclasses import dataclass
from itertools import pairwise
from math import isfinite

from performance_curves import dynamics_value, dynamics_progress


@dataclass(frozen=True)
class Span:
    start: int
    stop: int
    level: str | None
    target: str | None
    change: str | None
    curve: dict | None = None
    interval: tuple | None = None
    unresolved: bool = False

    def progress(self, tick):
        """Progress in this written segment, independently of any gain scale."""
        if not self.start <= tick < self.stop:
            raise ValueError("Outside this dynamics span")
        if not self.change:
            return None
        curve = self.curve or {}
        start, stop = self.interval or (self.start, self.stop)
        return dynamics_progress(float((tick-start)/(stop-start)),
                                 curvature=curve.get("curvature", 0), protraction=curve.get("protraction", 0))

    def value(self, tick, scale, *, curvature=0, protraction=0):
        """Return None when the score leaves a level open. Never extend past a boundary."""
        if not self.start <= tick < self.stop:
            raise ValueError("Outside this dynamics span")
        if self.unresolved:
            raise ValueError(f"Interior level needs interpretation in curve {self.interval}")
        if self.level is None:
            return None
        def mapped(name):
            if name not in scale:
                raise ValueError(f"Missing scale value for {name}")
            v = scale[name]
            if type(v) not in (int, float) or not isfinite(v):
                raise ValueError(f"Invalid scale value for {name}")
            return v
        initial = mapped(self.level)
        if self.change is None or tick == self.start:
            return initial
        if self.target is None:
            return None
        target = mapped(self.target)
        if initial == target or (target > initial) != (self.change == "louder"):
            raise ValueError("Level scale conflicts with the directed change")
        if self.curve is not None:
            if curvature or protraction:
                raise ValueError("Do not override an explicit dynamics curve")
            return initial + (target-initial) * self.progress(tick)
        x = float((tick-self.start)/(self.stop-self.start))
        return dynamics_value(x, initial, target, curvature=curvature, protraction=protraction)


class RouteDynamics:
    """Half-open spans on performed score ticks, independently for each route."""
    def __init__(self, directions, score, *, report=None):
        from directions import check_directions
        check_directions(directions, score, report=report)
        self._build(directions, score)

    @classmethod
    def from_checked(cls, directions, score):
        """For readers that already verified D1–D9 against this exact score."""
        result = cls.__new__(cls)
        result._build(directions, score)
        return result

    def _build(self, directions, score):
        length = sum(m["ticks"] for m in score["measures"])
        rows = {route: [] for route in score["vocalLines"]}
        for item in directions.get("dynamics", ()):
            for route in item["routes"]:
                rows[route].append(item)
        self._routes = {}
        for route, items in rows.items():
            levels = {row["at"]: row["level"] for row in items if "level" in row}
            ramps = {row["at"]: row for row in items if "change" in row}
            edges = sorted({0, length, *levels, *ramps, *(row["until"] for row in ramps.values())})
            ramp = level = None
            spans = []
            unresolved = {r["at"] for r in ramps.values() if "curve" in r and
                          any(r["at"] < t < r["until"] for t in levels)}
            for start, stop in pairwise(edges):
                if ramp and start == ramp["until"]:
                    # A completed wedge invalidates the earlier steady level.
                    level = ramp = None
                level = levels.get(start, level)
                ramp = ramps.get(start, ramp)
                # An interior written level anchors both neighbouring segments.
                curve = ramp.get("curve") if ramp else None
                target = levels.get(stop, (curve or {}).get("target")) if ramp else None
                interval = (ramp["at"], ramp["until"]) if curve is not None else None
                spans.append(Span(start, stop, level, target, ramp["change"] if ramp else None,
                                  curve, interval, bool(interval and interval[0] in unresolved)))
            self._routes[route] = edges, spans

    def at(self, route, tick):
        if route not in self._routes:
            raise ValueError("Unknown route")
        edges, spans = self._routes[route]
        if isinstance(tick, bool) or not 0 <= tick < edges[-1]:
            raise ValueError("Outside the performed score")
        return spans[bisect_right(edges, tick)-1]

    def sample(self, route, onset, tick, scale, *, sustain=None):
        """Query one sounding note. A caller may select only an unspecified policy."""
        if onset > tick:
            raise ValueError("Sample precedes onset")
        initial, current = self.at(route, onset), self.at(route, tick)
        def policy(span):
            return (span.curve or {}).get("subNoteDynamics", sustain)
        if (initial.curve or {}).get("subNoteDynamics") is False:
            return initial.value(onset, scale)
        if current.change and tick != onset:
            mode = policy(current)
            if mode is None:
                raise ValueError(f"Unspecified sustained dynamics on {route} at {tick}")
            if mode is False:
                return initial.value(onset, scale)
        return current.value(tick, scale)

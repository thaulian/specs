"""Validate media declarations. Mapping never crosses an unaligned gap."""
from itertools import pairwise
from typing import NamedTuple
from pathlib import Path

from jsonschema import Draft202012Validator
from validate import load, seconds

schema = load(Path(__file__).resolve().parents[1] / "schemas" / "performances.schema.json")
Draft202012Validator.check_schema(schema)
validator = Draft202012Validator(schema)


def _points(span):
    return [(tick, seconds(time)) for tick, time in span]


class Coverage(NamedTuple):
    end: int
    routes: frozenset[str]

    def check(self, score):
        if self.end > score.end:
            raise ValueError("Out-of-range span")
        if not self.routes <= score.routes:
            raise ValueError("Invalid vocal route assignment")


def score_coverage(score):
    return Coverage(sum(m["ticks"] for m in score["measures"]), frozenset(score["vocalLines"]))


def check_performances(data, score, names):
    used, required = inspect_performances(data, names)
    required.check(score_coverage(score))
    return used


def inspect_performances(data, names):
    """Check the recording itself and retain just the constraints on the score."""
    validator.validate(data)
    end = 0
    required = set()
    referenced = set()
    for version in data["versions"].values():
        duration = seconds(version["duration"])
        previous = 0
        for raw in version["spans"]:
            span = _points(raw)
            if span[0][1] < previous or span[-1][1] > duration:
                raise ValueError("Unordered or out-of-range span")
            if any(t >= u or a >= b for (t, a), (u, b) in pairwise(span)):
                raise ValueError("Split jumps and repetitions into separate spans")
            end = max(end, span[-1][0])
            previous = span[-1][1]
        for mix in version["mixes"].values():
            used = {}
            for track in mix["tracks"].values():
                file = track["file"]
                if file not in names:
                    raise ValueError(f"Missing audio {file}")
                referenced.add(file)
                routes = track.get("routes", [])
                required.update(routes)
                if routes and track["role"] != "vocals":
                    raise ValueError("Invalid vocal route assignment")
                channels = set(track.get("channels", []))
                if file in used and (not channels or not used[file] or channels & used[file]):
                    raise ValueError("Audio reused within one mix")
                used.setdefault(file, set()).update(channels)
    return referenced, Coverage(end, frozenset(required))


def positions(version, value, *, from_seconds=False):
    """Return every (span index, mapped position), using half-open intervals."""
    if from_seconds:
        value = seconds(value)
    for i, span in enumerate(version["spans"]):
        for left, right in pairwise(_points(span)):
            x, y = reversed(left) if from_seconds else left
            u, v = reversed(right) if from_seconds else right
            if x <= value < u:
                yield i, y + (value-x) / (u-x) * (v-y)
                break

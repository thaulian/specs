"""Validate expanded lines independently of any song library or synthesizer."""

import json
import sys
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path

from jsonschema import Draft202012Validator, ValidationError


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate key {key!r}")
        result[key] = value
    return result


class _RoundedFraction(float):
    """A fraction which binary64 rounds to a whole number is still not a JSON integer."""

    def __new__(cls, token):
        value = super().__new__(cls, token)
        value.token = token
        return value

    def __repr__(self):
        return self.token

    def is_integer(self):
        return False


def decimal_number(token):
    """Keep binary64 for times and never silently round ticks or channel indices."""
    value = float(token)
    if not value.is_integer():
        return value
    try:
        exact = Decimal(token)
    except InvalidOperation:
        raise ValueError("decimal exponent exceeds parser limits") from None
    if exact == exact.to_integral_value():
        return int(exact)
    return _RoundedFraction(token)


def is_integer(value):
    return Draft202012Validator.TYPE_CHECKER.is_type(value, "integer")


def parse(data):
    """Decode UTF-8 JSON, rejecting ambiguous keys and non-JSON constants."""
    def invalid(value):
        raise ValueError(f"invalid constant {value}")
    return json.loads(data.decode("utf-8"), object_pairs_hook=unique_keys,
                      parse_float=decimal_number, parse_constant=invalid)


def encoded_result(value):
    """The reference tools share the bytes of newly generated results, including lines."""
    return (json.dumps(value, ensure_ascii=False, allow_nan=False, indent=1) + "\n").encode("utf-8")


def load(path):
    return parse(Path(path).read_bytes())


schema = load(Path(__file__).resolve().parents[1] / "schemas" / "vocal-lines.schema.json")
Draft202012Validator.check_schema(schema)
validator = Draft202012Validator(schema)
OLD_LINES = "thaulian.vocal-lines/v0"


def before_curves(schema, version):
    """Restore the pre-curve grammar before applying earlier migrations."""
    from copy import deepcopy
    old = deepcopy(schema)
    old["properties"]["format"]["const"] = version
    defs = old["$defs"]
    for k in ("rubato", "tempoHints"):
        defs.get("directions", old)["properties"].pop(k)
    defs["tempo"]["properties"].pop("transition")
    defs["dynamic"]["properties"].pop("curve")
    defs["dynamic"].pop("dependentRequired")
    for k in ("transition", "curve", "rubato", "tempoHint"):
        del defs[k]
    return old


def legacy_schema(schema, version, *, practice=False):
    """The previous mark grammar required unique symbols and had no ordinal."""
    from copy import deepcopy

    old = deepcopy(schema)
    node = old["$defs"]["practice"] if practice else old
    node["properties"]["format"]["const"] = version
    if "head" in old.get("$defs", {}):
        old["$defs"]["head"]["properties"]["marks"]["uniqueItems"] = True

    if "otherMark" in old.get("$defs", {}):
        old["$defs"]["otherMark"]["properties"].pop("notation", None)

    def strip(value):
        if isinstance(value, dict):
            value.get("properties", {}).pop("occurrence", None)
            for child in value.values():
                strip(child)
        elif isinstance(value, list):
            for child in value:
                strip(child)

    strip(old)
    return old


old_validator = Draft202012Validator(legacy_schema(schema, OLD_LINES))


def duration(note):
    """A tie chain is one sung note, whatever the number of written heads."""
    if "ticks" in note:
        return note["ticks"]
    return sum(head["ticks"] for head in note["heads"])


def head_marks(note):
    """Compare marks at the written time without losing their source spelling."""
    offset = 0
    for head in note.get("heads", ()):
        for mark in head.get("marks", ()):
            if isinstance(mark, str):
                yield offset, mark
            elif "notation" in mark:
                info = mark["notation"]
                yield offset, ("other", mark["other"], info["category"], info["mark"])
            else:
                yield offset, ("other", mark["other"])
        offset += head["ticks"]


# A local work bound, not a constraint on the exchange format.
GROUP_VISITS = 2_000_000


class _Groups:
    """Apply simultaneous assignments before inspecting either side of a move."""

    def __init__(self):
        self.current = {}
        self.members = defaultdict(dict)
        self.left = GROUP_VISITS

    def move(self, changes):
        touched = {}
        for route, group in changes:
            old = self.current.get(route)
            if old == group:
                continue
            if old is not None:
                del self.members[old][route]
                touched[old] = None
            self.current[route] = group
            self.members[group][route] = None
            touched[group] = None
        return touched

    def visit(self, touched):
        for group in touched:
            members = self.members[group]
            if not members:
                del self.members[group]
                continue
            self.left -= len(members)
            if self.left < 0:
                raise ValueError("cannot verify this score because the reference tool "
                                 "group comparison limit was exceeded")
            yield group, members

    def check(self, touched, at, state):
        for group, members in self.visit(touched):
            routes = iter(members)
            other = next(routes)
            expected = state(other)
            for name in routes:
                if state(name) != expected:
                    raise ValueError(f"group {group}: {other} and {name} disagree at {at}")


def group_changes(lines, *, until=None):
    """Yield new sets of singers in time order, including initial groups.

    A rename or a swap changes no memberships. Compare only the groups
    involved in each simultaneous move. Unaffected groups persist.
    """
    changes = defaultdict(list)
    for route, line in lines.items():
        for row in line["groups"]:
            if until is not None and row["at"] >= until:
                break
            changes[row["at"]].append((route, row["group"]))
    groups, previous = _Groups(), {}
    for at, due in sorted(changes.items()):
        touched = groups.move(due)
        before = {previous.pop(g) for g in touched if g in previous}
        new = set()
        for name, routes in groups.visit(touched):
            members = previous[name] = tuple(sorted(routes))
            if members not in before:
                new.add(members)
        for members in sorted(new):
            yield at, members


def validate(score):
    """Raise ValidationError or ValueError for a violation of README.md."""
    reader = old_validator if isinstance(score, dict) and score.get("format") == OLD_LINES else validator
    reader.validate(score)
    visits = Counter()
    length = 0
    for measure in score["measures"]:
        source = measure["source"]
        visits[source] += 1
        if measure["visit"] != visits[source]:
            raise ValueError(f"{source}: expected visit {visits[source]}")
        length += measure["ticks"]

    if "practice" in score:
        validate_practice(score["practice"], score["vocalLines"], length)

    # Apply all simultaneous changes before comparing members of each group.
    events = defaultdict(list)
    for name, line in score["vocalLines"].items():
        previous = -1
        for change in line["groups"]:
            at = change["at"]
            if not previous < at < length or (previous == -1 and at != 0):
                raise ValueError(f"{name}: invalid group boundary at {at}")
            events[at].append((name, "group", change["group"]))
            previous = at

        notes = line["notes"]
        if sum(s["notes"] for s in line["syllables"]) != len(notes):
            raise ValueError(f"{name}: syllables must cover the notes exactly")
        end = 0
        index = 0
        for syllable in line["syllables"]:
            for offset in range(int(syllable["notes"])):
                note = notes[index]
                width = duration(note)
                if note.get("fall", {}).get("ticks", 0) >= width:
                    raise ValueError("fall must follow a sustained pitch")
                at = note["at"]
                if at < end or at + width > length:
                    raise ValueError(f"{name}: overlapping or out-of-range note at {at}")
                if offset and at > end:
                    raise ValueError(f"{name}: syllable across rest from {end} to {at}")
                end = at + width
                state = (note["pitch"], syllable["lang"], syllable["text"],
                         syllable.get("reading"))
                events[at].append((name, "voice", state))
                events[at].append((name, "attack", offset == 0))
                for k, kind in head_marks(note):
                    events[at + k].append((name, "mark", kind))
                if "fall" in note:
                    fall = note["fall"]
                    depth = fall.get("cents")
                    if depth is not None and depth > 100 * note["pitch"]:
                        raise ValueError("fall below MIDI range")
                    if "ticks" in fall:
                        # Compare a measured fall only during its own interval.
                        tail = fall["ticks"]
                        events[end - tail].append((name, "voice", state + (end, tail, depth)))
                    else:
                        # No onset was specified. Compare the release itself,
                        # before simultaneous regrouping for the next note.
                        events[end].append((name, "release", ("fall", depth)))
                events[end].append((name, "voice", None))
                index += 1

    groups, voices = _Groups(), {}
    for at, due in sorted(events.items()):
        # A fall without an onset belongs to the group before this tick.
        releases = {name: value for name, field, value in due if field == "release"}
        if releases:
            ending = dict.fromkeys(groups.current[name] for name in releases)
            groups.check(ending, at, releases.get)

        touched = groups.move((name, value) for name, field, value in due if field == "group")
        attacks, marks = {}, defaultdict(list)
        for name, field, value in due:
            if field in ("group", "release"):
                continue
            touched[groups.current[name]] = None
            if field == "mark":
                marks[name].append(value)
            elif field == "attack":
                attacks[name] = value
            else:
                voices[name] = value
        # All other groups agreed already. Their attacks and marks, if
        # any, expire together. A moved singer may still be holding a note.
        def state(name):
            return voices.get(name), attacks.get(name), frozenset(Counter(marks.get(name, ())).items())

        groups.check(touched, at, state)


def seconds(value):
    """Compare playback seconds as finite binary64 values, including JSON integers."""
    from math import isfinite
    try:
        result = float(value)
    except OverflowError:
        raise ValueError("Nonfinite seconds") from None
    if not isfinite(result):
        raise ValueError("Nonfinite seconds")
    return result


def validate_practice(rows, lines, length):
    """Check all segment boundaries, including notes sustained across a row change."""
    ids, names = set(), set()
    edges = [row["start"] for row in rows] + [length]
    previous = dict.fromkeys(rows[0]["times"], 0)
    # Walk the starts once. A note on the boundary enters only the new
    # segment. A note that spans the boundary belongs to both segments.
    starts = sorted(((n["at"], part, index, n["at"] + duration(n))
                     for part, line in lines.items() for index, n in enumerate(line["notes"])), reverse=True)
    active = {}
    for row, end in zip(rows, edges[1:], strict=True):
        at = row["at"]
        if at in names or edges[0] != 0 or row["start"] >= end:
            raise ValueError("Repeated bookmark or invalid segment position")
        names.add(at)
        if at.split("-")[-1].startswith("v") != ("id" in row) or at.split("-")[-1].startswith("v") != bool(row["parts"]):
            raise ValueError("Inconsistent segment kind")
        if "id" in row:
            if row["id"] in ids:
                raise ValueError("Repeated progress key")
            ids.add(row["id"])
        expected = {part: [i, i + 1] for part, (i, _) in active.items()}
        while starts and starts[-1][0] < end:
            _, part, i, stop = starts.pop()
            expected.setdefault(part, [i, i + 1])[1] = i + 1
            active[part] = i, stop
        active = {part: note for part, note in active.items() if note[1] > end}
        if row["parts"] != expected:
            raise ValueError(f"{at}: notes do not match the score")
        if row["times"].keys() != previous.keys():
            raise ValueError("Missing playback rate")
        for rate,(a,b) in row["times"].items():
            a, b = seconds(a), seconds(b)
            if not (0 < float(rate) and previous[rate] == a < b):
                raise ValueError(f"{at}: invalid playback range")
            previous[rate] = b


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit("Usage: python3 validate.py FILE ...")
    failed = False
    for filename in sys.argv[1:]:
        try:
            validate(load(filename))
        except (ValueError, OSError, ValidationError) as error:
            print(f"{filename}: {error}", file=sys.stderr)
            failed = True
        else:
            print(f"{filename}: OK")
    sys.exit(int(failed))

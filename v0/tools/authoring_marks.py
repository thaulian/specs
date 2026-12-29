"""Associate score-level expressions with the vocal parts active at each written head."""

from vocal_assignments import segments
from collections import defaultdict, namedtuple
from fractions import Fraction

Mark = namedtuple("Mark", "part staff measure item at kind")
KINDS = {"dynamics", "words"}


def locate(tree, quarter, instruments):
    """Number every direction-type child in document order within its measure."""
    marks = []
    for part in tree.findall("part"):
        name = part.get("id")
        if name in instruments:
            continue
        divisions = None
        for number, bar in enumerate(part.findall("measure"), 1):
            at = index = 0
            for node in bar:
                if node.tag == "attributes" and node.find("divisions") is not None:
                    divisions = Fraction(node.findtext("divisions"))
                elif node.tag in ("note", "backup", "forward"):
                    if node.find("chord") is not None or node.find("grace") is not None:
                        continue
                    amount = Fraction(node.findtext("duration")) * quarter / divisions
                    at += -amount if node.tag == "backup" else amount
                elif node.tag == "direction":
                    t = at
                    if node.find("offset") is not None:
                        t += Fraction(node.findtext("offset")) * quarter / divisions
                    staff = node.findtext("staff")
                    for child in node.findall("direction-type/*"):
                        index += 1
                        if int(t) != t or t < 0:
                            raise ValueError("Off-grid printed direction")
                        here = int(staff) if staff is not None else None
                        marks.append(Mark(name, here, number, index, int(t), child.tag))
    return marks


def check(case, problem):
    if not case:
        raise ValueError(problem)


def slot(x):
    """Compare validated positions by exact beat, leaving the manuscript untouched."""
    return x["part"], x["staff"], x["measure"], Fraction(x["beat"]), x["kind"], x.get("number")


def catalog(tree, quarter, instruments):
    """Resolve physical staff, printed measure label, quarter beat and local ordinal only."""
    bars = {}
    excluded = set()
    ambiguous = set()
    for part in tree.findall("part"):
        name = part.get("id")
        if name in instruments:
            continue
        labels = [m.get("number") for m in part.findall("measure")]
        multi = any(int(x.text) > 1 for x in part.findall("measure/attributes/staves"))
        for m, measure in enumerate(part.findall("measure"), 1):
            label = labels[m - 1]
            bars[name, m] = (label, multi)
            if not label or labels.count(label) != 1:
                ambiguous.add((name, m))
            rank = 0
            for d in measure.findall("direction"):
                for x in d.findall("direction-type/*"):
                    rank += 1
                    if d.find("sound[@tempo]") is not None:
                        excluded.add((name, m, rank))
    by_spot = defaultdict(list)
    pending = []
    for mark in locate(tree, quarter, instruments):
        if mark.kind not in KINDS:
            continue
        label, multi = bars[mark.part, mark.measure]
        if (
            (mark.part, mark.measure) in ambiguous
            or (mark.staff is None and multi)
            or (mark.part, mark.measure, mark.item) in excluded
        ):
            pending.append(mark)
            continue
        beat = 1 + Fraction(mark.at, quarter)
        code = beat.numerator if beat.denominator == 1 else str(beat)
        loc = dict(
            part=mark.part,
            staff=mark.staff if mark.staff is not None else 1,
            measure=label,
            beat=code,
            kind=mark.kind,
        )
        by_spot[slot(loc)].append((mark, loc))
    listed = {}
    for rows in by_spot.values():
        for number, (mark, loc) in enumerate(rows, 1):
            listed[mark] = dict(loc, number=number) if len(rows) > 1 else loc
    return listed, pending


def readers(roles, measure, at, index):
    for name, part in roles.items():
        (v,) = [p for lo, hi, p in segments(part, name, index, measure) if lo <= at < hi]
        if "notesFrom" in v:
            src = v["notesFrom"]
            yield name, (src["part"], src["staff"])


def at_time(groups, at):
    for route, row in groups.items():
        active = next((p["group"] for p in reversed(row) if p["at"] <= at), None)
        check(active is not None, "Missing route assignment")
        yield route, active


def resolve(tree, quarter, instruments, roles, measures, groups, rules):
    check(rules.keys() == {"staffMarks", "exceptions"}, "Unknown direction rules")
    which = rules["staffMarks"]
    check(
        isinstance(which, list) and set(which) <= KINDS and len(set(which)) == len(which),
        "Specify the point kinds that are staff instructions",
    )
    marks, dropped = catalog(tree, quarter, instruments)
    pending = [m for m in dropped if m.kind in which]
    times = defaultdict(dict)
    start = 0
    for m in measures:
        source = int(m["source"])
        check(m["visit"] not in times[source], "Repeated visit number")
        times[source][m["visit"]] = start, m
        start += m["ticks"]
    overrides = {}
    by_key = {slot(x): mark for mark, x in marks.items() if mark.kind in which}
    for rule in rules["exceptions"]:
        check(set(rule) - {"visits"} == {"where", "vocalParts", "basis"}, "Unknown direction exception")
        mark = by_key.get(slot(rule["where"]))
        check(mark is not None, "Unmatched or ambiguous source, staff, beat, kind or local ordinal")
        parts = rule["vocalParts"]
        check(
            isinstance(parts, list)
            and parts
            and all(type(v) is str for v in parts)
            and len(parts) == len(set(parts))
            and set(parts) <= roles.keys(),
            "Invalid vocal parts",
        )
        check(
            rule["basis"] in ("score", "marking", "directive", "editor", "reference"), "Unknown authority"
        )
        allowed = times[mark.measure]
        visits = rule.get("visits", list(allowed))
        check(
            type(visits) is list and visits and all(type(v) is int and v in allowed for v in visits),
            "Visit not present in this selection",
        )
        for v in visits:
            check((mark, v) not in overrides, "Overlapping instructions")
            overrides[mark, v] = rule
    result = []
    for mark, loc in marks.items():
        if mark.kind not in which:
            continue
        if not times[mark.measure]:
            pending.append(mark)
            continue
        for visit, (start, m) in times[mark.measure].items():
            check(0 <= mark.at < m["ticks"], "Point beyond measure")
            t = start + mark.at
            source = loc["part"], loc["staff"]
            implicit = sorted(p for p, s in readers(roles, m, mark.at, mark.measure) if s == source)
            rule = overrides.get((mark, visit))
            owners = sorted(rule["vocalParts"]) if rule else implicit
            if not owners:
                pending.append((mark, visit))
                continue
            members = dict(at_time(groups, t))
            result.append(
                dict(
                    where=loc,
                    visit=visit,
                    at=t,
                    shared=len(implicit) > 1,
                    defaults=implicit,
                    vocalParts=owners,
                    explicit=bool(rule),
                    basis=rule["basis"] if rule else "score",
                    defaultRoutes=sorted(r for r, p in members.items() if p in implicit),
                    routes=sorted(r for r, p in members.items() if p in owners),
                )
            )
    return result, pending

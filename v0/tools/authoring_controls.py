"""Read explicitly requested MusicXML controls on the performed route grid."""

from fractions import Fraction
from copy import deepcopy
from vocal_assignments import segments
from authoring_marks import locate, readers, at_time, check


def speed(tree):
    """A printed opening tempo may be duplicated on the same score's parts."""
    tempos = set()
    for part in tree.findall("part"):
        for i, bar in enumerate(part.findall("measure")):
            start = i == 0
            for item in bar:
                if item.tag in ("note", "forward", "backup"):
                    start = False
                numeric = item.findall(".//sound[@tempo]")
                if item.tag == "sound" and item.get("tempo") is not None:
                    numeric.append(item)
                marks = item.findall(".//metronome")
                if not numeric and not marks:
                    continue
                check(
                    start
                    and item.tag in ("sound", "direction")
                    and all(Fraction(t.text) == 0 for t in item.findall("offset")),
                    "Only an opening tempo is supported",
                )
                for n in numeric:
                    tempos.add(Fraction(n.get("tempo")))
                for m in marks:
                    check(
                        [c.tag for c in m] == ["beat-unit", "per-minute"]
                        and m.findtext("beat-unit") == "quarter",
                        "Use an unambiguous metronome marking in quarter notes",
                    )
                    tempos.add(Fraction(m.findtext("per-minute")))
    check(len(tempos) == 1, "Missing or conflicting printed tempo")
    value = tempos.pop()
    bpm = int(value) if value.denominator == 1 else float(value)
    check(value > 0 and Fraction(str(bpm)) == value, "Unrepresentable tempo")
    return bpm


def written(tree, book, take):
    """Keep direction-type order, even for compound directions and repeated numbers."""
    wanted = {
        (p["notesFrom"]["part"], p["notesFrom"]["staff"])
        for row in book["vocalParts"].values()
        for p in [row, *row.get("passages", [])]
        if "notesFrom" in p
    }
    locations = {}
    multi = set()
    for p in tree.findall("part"):
        name = p.get("id")
        if any(int(t.text) > 1 for t in p.findall("measure/attributes/staves")):
            multi.add(name)
        for i, bar in enumerate(p.findall("measure"), 1):
            children = [(d, x) for d in bar.findall("direction") for x in d.findall("direction-type/*")]
            for rank, pair in enumerate(children, 1):
                locations[name, i, rank] = pair
    begin = {}
    levels = []
    spans = []
    for m in locate(tree, book["ticksPerQuarter"], book.get("instruments", [])):
        if m.kind == "dynamics" and "dynamics" in take:
            pass
        elif m.kind in ("wedge", "dashes") and "wedges" in take:
            pass
        else:
            continue
        if m.staff is None and m.part in multi:
            check(not any(p == m.part for p, _ in wanted), "An implicit direction cannot be localized")
        staff = m.part, m.staff or 1
        if staff not in wanted:
            continue
        parent, node = locations[m.part, m.measure, m.item]
        if m.kind == "dynamics":
            check(len(node) == 1, "Multiple simultaneous levels")
            levels.append((staff, m, node[0].tag))
            continue
        key = staff, m.kind, int(node.get("number", "1"))
        how = node.get("type")
        if how == "stop":
            check(key in begin, "Missing start of gradual dynamics")
            start, way = begin.pop(key)
            spans.append((staff, start, m, way))
            continue
        check(key not in begin, "Overlapping printed directions")
        if m.kind == "dashes":
            words = parent.findall("direction-type/words")
            check(how == "start" and len(words) == 1, "Missing direction on a dashed line")
            symbol = "".join(words[0].itertext()).strip()
            way = {"cresc.": "louder", "dim.": "softer", "decresc.": "softer"}.get(symbol)
        else:
            way = {"crescendo": "louder", "diminuendo": "softer"}.get(how)
        check(way is not None, "Unrecognized gradual dynamics")
        begin[key] = m, way
    check(not begin, "Unmatched gradual dynamics")
    check("dynamics" not in take or levels, "No written vocal levels")
    check("wedges" not in take or spans, "No written gradual dynamics")
    return levels, spans


def scopes(source, parts, measures, groups, begin, until):
    """Half-open intervals. A staff indication follows the staff, including on a return."""
    check(0 <= begin < until <= sum(x["ticks"] for x in measures), "Span outside performance")
    result = []
    changes = {k["at"] for row in groups.values() for k in row if begin < k["at"] < until}
    base = 0
    for bar in measures:
        edge = base + bar["ticks"]
        m = int(bar["source"])
        a, b = max(base, begin), min(edge, until)
        if a < b:
            cuts = {a, b} | {t for t in changes if a < t < b}
            for part, row in parts.items():
                cuts.update(base + lo for lo, hi, _ in segments(row, part, m, bar) if a < base + lo < b)
            ordered = sorted(cuts)
            for lo, hi in zip(ordered, ordered[1:]):
                roles = sorted(key for key, staff in readers(parts, bar, lo - base, m) if staff == source)
                routes = sorted(r for r, role in at_time(groups, lo) if role in roles)
                # Do not join across a change of role even when both people keep singing.
                if result and result[-1][1:] == (lo, roles, routes):
                    lo = result.pop()[0]
                result.append((lo, hi, roles, routes))
        base = edge
    return result


def trace(measures, bar, visit, at, last, end):
    """Check whether the actual itinerary traverses the paired printed endpoint."""
    check(type(bar) is int and type(last) is int and bar <= last, "Backwards printed span")
    start = None
    cursor = 0
    expected = bar
    for m in measures:
        number = int(m["source"])
        if start is None and (number, m["visit"]) == (bar, visit):
            check(0 <= at < m["ticks"], "Start outside source")
            start = cursor + at
        if start is not None:
            if number != expected:
                return start, None
            if number == last:
                check(0 <= end <= m["ticks"] and start < cursor + end, "End outside source")
                return start, cursor + end
            expected += 1
        cursor += m["ticks"]
    check(start is not None, "Unknown occurrence")
    return start, None


def controls(tree, book, grid, lines, take, item, explicit=None):
    """Keep explicitly assigned singing directions. Never infer an omitted option from a filename."""
    doc = deepcopy(explicit) if explicit is not None else {
        "format": grid.direction_version}
    if "tempo" in take:
        check("tempos" not in doc, "Opening tempo already specified")
        doc["tempos"] = [dict(basis="score", at=0, quartersPerMinute=speed(tree))]
    if not {"dynamics", "wedges"} & set(take):
        return doc
    levels, spans = written(tree, book, take)
    measures = lines["measures"]
    roles = book["vocalParts"]
    groups = {k: v["groups"] for k, v in lines["vocalLines"].items()}
    rows = []
    exceptions = {}
    for rule in item.get("staffInstructions", []):
        loc = rule["where"]
        if loc["kind"] == "dynamics":
            key = loc["part"], loc["staff"], rule["at"]
            check(key not in exceptions, "Several levels at one location")
            exceptions[key] = rule

    def occurrences(m):
        for i, bar in enumerate(measures):
            if int(bar["source"]) == m.measure:
                check(0 <= m.at < bar["ticks"], "Direction outside measure")
                yield bar, grid.starts[i] + m.at

    for staff, m, level in levels:
        for bar, t in occurrences(m):
            names = {name for name, origin in readers(roles, bar, m.at, m.measure) if origin == staff}
            rule = exceptions.get((*staff, t))
            if rule:
                routes = rule["routes"]
                basis = {
                    "score": "score",
                    "marking": "score",
                    "directive": "directive",
                    "editor": "practice",
                    "reference": "practice",
                }[rule["basis"]]
            else:
                routes = sorted(r for r, p in at_time(groups, t) if p in names)
                basis = "score"
            check(routes, "No active recipient for a vocal level")
            rows.append(dict(at=t, basis=basis, level=level, routes=routes))
    skipped = []
    for staff, start, stop, way in spans:
        for bar, t in occurrences(start):
            visit = bar["visit"]
            a, z = trace(measures, start.measure, visit, start.at, stop.measure, stop.at)
            check(a == t, "Unmatched start of a gradual change")
            basis = "score"
            if z is None:
                length = sum(grid.written_ticks[start.measure - 1 : stop.measure - 1]) + stop.at - start.at
                z = a + length
                basis = "practice"
                skipped.append(
                    dict(
                        part=staff[0],
                        staff=staff[1],
                        measure=start.measure,
                        visit=visit,
                        skippedMeasure=stop.measure,
                        at=a,
                        until=z,
                    )
                )
            cuts = scopes(staff, roles, measures, groups, a, z)
            for lo, hi, _, routes in cuts:
                if not routes:
                    continue
                # A staff gesture continues through a change of singer.
                rows.append(dict(basis=basis, at=lo, until=hi, routes=routes, change=way))
    check(rows, "No applicable vocal dynamics")
    rows.sort(key=lambda row: (row["at"], "change" in row, row["routes"]))
    levels = [r for r in rows if "level" in r]
    inside = [
        dict(at=x["at"], until=x["until"], levelAt=y["at"], routes=sorted(common))
        for x in rows
        if "change" in x
        for y in levels
        if x["at"] < y["at"] < x["until"] and (common := set(x["routes"]) & set(y["routes"]))
    ]
    if inside:
        item["interiorLevels"] = inside
    if skipped:
        item["skippedEnds"] = skipped
    rows.extend(doc.pop("dynamics", []))
    return dict(format=doc.pop("format"), dynamics=rows, **doc)

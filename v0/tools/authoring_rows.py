"""Resolve the rehearsal from the supplied singing routes. No inferred group membership."""

from bisect import bisect_right
from collections import Counter
from copy import deepcopy
import json
from authoring_score import (
    require,
    fields,
    positive,
    select,
    restore_words as mark_text,
    WORD_FIELDS,
    PHRASE_FIELDS,
)
from validate import duration


def canonical(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, ensure_ascii=False, separators=(",", ":"))


def route_list(v):
    require(
        type(v) is list and v and all(type(k) is str and k for k in v) and len(v) == len(set(v)),
        "empty or repeated route",
    )
    return v


def unflatten_words(items, limit):
    total = 0
    for item in items:
        if "singles" in item:
            fields(item, {"singles"})
            n = positive(item["singles"])
            total += n
            require(total <= limit, "word count exceeds phrase length")
            for _ in range(n):
                yield dict(syllables=1)
        else:
            fields(item, set(), WORD_FIELDS)
            total += 1
            require(total <= limit, "word count exceeds phrase length")
            if "syllables" not in item:
                amount = (
                    sum(item["sourceCounts"]) if "sourceCounts" in item else len(item.get("reading", []))
                )
                yield dict(item, syllables=positive(amount))
            else:
                yield item


KEEP = PHRASE_FIELDS - {"tick", "id", "words", "countIn", "downbeats", "endMeasure"}
WRITABLE = KEEP | {"enter", "endMeasure", "noEndLabel", "lead", "downbeats", "words", "wordMarks"}


def syllables(line):
    i = 0
    result = {}
    for j, s in enumerate(line["syllables"]):
        count = positive(s["notes"])
        require(i + count <= len(line["notes"]), "note count mismatch")
        note = line["notes"][i]
        last = line["notes"][i + count - 1]
        i += count
        at = note["at"]
        require(at not in result, "ambiguous syllable onset")
        result[at] = (j, last["at"] + duration(last) - 1)
    require(i == len(line["notes"]), "unclaimed notes")
    return result


def spans(route, score):
    # The first onset for every phrase, including any delayed entry, is supplied explicitly.
    # The next such boundary partitions the route's own original syllables.
    line = score["vocalLines"][route["id"]]
    index = syllables(line)
    entries = list(index.values())
    start = 0
    for j, q in enumerate(route["phrases"]):
        require(
            q["tick"] in index and index[q["tick"]][0] == start, "a phrase must begin at its first syllable"
        )
        later = route["phrases"][j + 1 : j + 2]
        if later:
            require(later[0]["tick"] in index, "missing next phrase boundary")
            stop = index[later[0]["tick"]][0]
        else:
            stop = len(entries)
        require(start < stop, "empty or out-of-order phrase")
        yield q, stop - start, entries[stop - 1][1]
        start = stop
    require(start == len(entries), "unassigned syllables in this route")


def restore_words(item, grid, count, last):
    # Called with the resolved number of syllables only after checking all starts.
    require(not ("noEndLabel" in item and "endMeasure" in item), "two end labels")
    if "noEndLabel" in item:
        require(item.pop("noEndLabel") is True, "expected explicit label omission")
    elif "endMeasure" not in item:
        item["endMeasure"] = grid.label(last)
    if "words" in item:
        require("wordMarks" not in item, "conflicting word sources")
        words = list(unflatten_words(item["words"], count))
        require(sum(positive(w["syllables"]) for w in words) == count, "words cross phrase boundary")
        item["words"] = words
    else:
        words = [dict(syllables=1) for _ in range(count)]
        seen = set()
        for patch in item.pop("wordMarks", []):
            fields(patch, {"word"}, WORD_FIELDS - {"syllables"})
            n = positive(patch["word"])
            require(n <= count and n not in seen, "word not present or addressed twice")
            words[n - 1].update(select(patch, WORD_FIELDS))
            seen.add(n)
        item["words"] = words


def key_for(grid, t, cycle, tag, style, visits):
    number = grid.locate(t) + 1 if style == "played" else grid.label(t)
    if isinstance(number, str):
        if grid.legacy_labels:
            return None
        if not number.isascii() or not number.isdigit() or (len(number) > 1 and number.startswith("0")):
            return None
    if cycle is None:
        return None
    stem = f"{cycle}-{number}-{tag}"
    visits[stem] += 1
    return stem + str(visits[stem])


def read(position, order):
    fields(position, {"id", "start", "entries"}, {"reference", "displayMeasure", "singingGroups"})
    route_list(order)
    values = {}
    require(isinstance(position["entries"], list) and position["entries"], "Missing participants")
    for item in position["entries"]:
        fields(item, {"for"}, WRITABLE)
        for member in route_list(item["for"]):
            require(member in order and member not in values, "Unknown or repeated route")
            values[member] = deepcopy({k: v for k, v in item.items() if k != "for"})
    groups = position.get("singingGroups")
    if "singingGroups" in position:
        require(
            type(groups) is list
            and groups
            and Counter(k for g in groups for k in route_list(g)) == Counter(values.keys()),
            "Every participating route must appear in one explicit group",
        )
    return values, deepcopy(groups)


def role(line, begin, end):
    """Find the single declared vocal part over actual sung portions, not text or staff labels."""
    names = set()
    groups = line["groups"]
    notes = line["notes"]
    start = bisect_right(notes, begin, key=lambda x: x["at"]) - 1
    require(start >= 0 and notes[start]["at"] == begin, "Phrase not at written note")
    for idx in range(start, len(notes)):
        note = notes[idx]
        t = note["at"]
        if end is not None and t >= end:
            break
        stop = t + duration(note)
        require(end is None or stop <= end, "Cut note")
        first = bisect_right(groups, t, key=lambda r: r["at"]) - 1
        require(first >= 0, "Unassigned note")
        for group in groups[first:]:
            if group["at"] >= stop:
                break
            names.add(group["group"])
    return next(iter(names)) if len(names) == 1 else None


def refs(routes):
    declared = {}
    for r in routes.values():
        a = r.get("name", {}).get("assignment")
        if not a:
            continue
        path = []
        for part in a["base"]:
            path.append(part["id"])
            key = canonical(dict(base=path))
            require(declared.setdefault(key, part["label"]) == part["label"], "Conflicting role label")
        if a.get("duty"):
            key = canonical(dict(duty=a["duty"]["id"]))
            require(
                declared.setdefault(key, a["duty"]["label"]) == a["duty"]["label"], "Conflicting duty label"
            )
    return declared


def labels(names, routes):
    declared = refs(routes)
    result = {}
    for key, value in names.items():
        if isinstance(value, str):
            require(value.strip(), "Blank role label")
            result[key] = value
        else:
            k = canonical(value)
            require(k in declared, "Undefined role label")
            result[key] = declared[k]
    return result


def counts(row, item, grid):
    q = deepcopy(item)
    q["id"] = row["id"]
    at = grid.read(row["start"])
    q["tick"] = grid.read(q.pop("enter")) if "enter" in q else at
    require(q["tick"] >= at, "entry before location")
    require(("lead" in q) == ("downbeats" in q), "incomplete count-in")
    if "lead" in q:
        lead = q.pop("lead")
        if type(lead) is list:
            q["countIn"] = [grid.read(a) for a in lead]
        else:
            require(positive(lead) <= q["tick"] // grid.bars.resolution, "count-in outside score")
            q["countIn"] = [q["tick"] - j * grid.bars.resolution for j in range(lead, 0, -1)]
    return q


def rows(value, grid, lanes):
    style = value.pop("referenceBars")
    require(style in ("played", "printed"), "missing numbering convention")
    keys = set()
    ids = set()
    counter = Counter()
    locs = []
    previous = -1
    for section in value.pop("sections"):
        fields(section, {"name", "cycle", "rows"})
        cycle = section["cycle"]
        if cycle is not None:
            positive(cycle)
        require(section["rows"], "empty section")
        for row in section["rows"]:
            vocal = "label" not in row
            t = grid.read(row["start"])
            require(previous < t < grid.starts[-1], "locations must follow the score")
            previous = t
            ordinal = key_for(grid, t, cycle, "v" if vocal else "i", style, counter)
            key = row.get("reference", ordinal)
            require(type(key) is str and key and key not in keys, "provide a unique position reference")
            keys.add(key)
            loc = dict(
                tick=t,
                cycle=cycle,
                section=section["name"],
                at=key,
                measure=row.get("displayMeasure", grid.label(t)),
            )
            locs.append(loc)
            if not vocal:
                fields(row, {"start", "label"}, {"reference", "displayMeasure", "until"})
                loc["label"] = row["label"]
                if "until" in row:
                    loc["until"] = grid.read(row["until"])
                continue
            name = loc["id"] = row["id"]
            require(type(name) is str and name and name not in ids, "missing or duplicated phrase id")
            ids.add(name)
            items, groups = read(row, list(lanes))
            if groups is not None:
                loc["singingGroups"] = groups
            for route, item in items.items():
                lanes[route]["phrases"].append(counts(row, item, grid))
    for i, loc in enumerate(locs):
        if "label" in loc:
            loc.setdefault("until", locs[i + 1]["tick"] if i + 1 < len(locs) else grid.starts[-1])
            require(loc["tick"] < loc["until"] <= grid.starts[-1], "instrumental end outside range")
    return locs


def beats(value, grid):
    if "hiddenBeats" in value:
        value["hiddenBeats"] = [[grid.read(a), grid.read(b)] for a, b in value["hiddenBeats"]]
    if "pulse" in value:
        require(
            "beats" not in value and value.pop("pulse") == "quarterWithDownbeat", "conflicting beat grid"
        )
        q = grid.bars.resolution
        require(all(x % q == 0 for x in grid.starts), "not all measures have complete quarter pulses")
        require(grid.starts[-1] // q <= 1000000, "too many explicit beats")
        value["beats"] = [
            [t, 2 if t == start else 0]
            for start, stop in zip(grid.starts, grid.starts[1:])
            for t in range(start, stop, q)
        ]
    elif "beats" in value:
        value["beats"] = [[grid.read(t), v] for t, v in value["beats"]]


def expand_practice_guide(plan, grid, lines, singing):
    value = deepcopy(plan)
    fields(
        value,
        {"order", "sections", "wordUnit", "referenceBars"},
        {
            "abbreviations",
            "metronome",
            "extendReviews",
            "hiddenBeats",
            "choices",
            "beats",
            "pulse",
            "performerLabels",
        },
    )
    require(value.pop("wordUnit") == "syllable", "give an explicit default for word boundaries")
    order = route_list(value.pop("order"))
    routes = singing["routes"]
    require(set(order) <= (routes.keys() & lines["vocalLines"].keys()), "unknown routes")
    require(all("name" in routes[k] for k in order), "missing route name")
    lanes = {k: dict(id=k, **routes[k]["name"], phrases=[]) for k in order}
    locs = rows(value, grid, lanes)
    lookup = value.pop("performerLabels", {})
    require(not lookup or not singing["score"].get("choices"), "label needs per-selection review")
    names = labels(lookup, routes)
    used = set()
    for rid, lane in lanes.items():
        for i, (q, n, last) in enumerate(spans(lane, lines)):
            restore_words(q, grid, n, last)
            if not names:
                continue
            rows0 = lane["phrases"]
            stop = rows0[i + 1]["tick"] if i + 1 < len(rows0) else None
            part = role(lines["vocalLines"][rid], q["tick"], stop)
            if part in names:
                used.add(part)
                require("performer" not in q, "two labels for one phrase")
                q["performer"] = names[part]
        mark_text(lane, routes[rid]["textKinds"])
    require(used == set(names), "unused label")
    beats(value, grid)
    return dict(format="thaulian.practice-guide/v0.3", **value, routes=list(lanes.values()), locations=locs)

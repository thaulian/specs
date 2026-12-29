"""Reference projection for fixed routes. A producer supplies measured times, not lyrics."""
from decimal import Decimal

from check_practice import check, CURRENT, OLD
from directions import OLD_DIRECTIONS, check_directions, mark_references, require_resolved_marks
from practice_guide import check_practice_guide, display_cells
from validate import OLD_LINES, duration, head_marks, parse, validate


def fields(row, *names):
    return {k: row[k] for k in names if k in row}


def display_word(word, group, notes, quarter, intervals):
    cells = list(display_cells(word, group))
    written = word.get("written", [dict(text=text, syllables=1) for text, _ in cells])
    labels = word.get("reading", [g["text"] for g in written])
    out = fields(word, "vocalise", "extend", "groupStart")
    lang = group[0]["lang"]
    if word["vocalise"] and lang == "und":
        lang = "zxx"
    out.update(text="".join(g["text"] for g in written), lang=lang,
               notes=[intervals[n["at"]] for n in notes],
               pitches=[n["pitch"] for n in notes],
               rhythm=dict(ticksPerQuarter=quarter,
                           notes=[fields(n, "at", "heads", "ticks", "fall") for n in notes]))
    if not word["vocalise"] or len(cells) > 1 or "reading" in word:
        out["syllables"] = [dict(text=t, notes=n) for t, (_, n) in zip(labels, cells, strict=True)]
    for i in word.get("pitchOptional", []):
        out["syllables"][int(i)]["pitchOptional"] = True
    if "reading" in word:
        out.update(reading="".join(labels), written=written)
    return out


def omit_ending(word, ending):
    """H10 validates the original spelling. Leave pronunciation and source data alone."""
    word["text"] = word["text"].removesuffix(ending)
    key = "written" if "reading" in word else "syllables"
    if key in word:
        *rest, last = word[key]
        word[key] = [*rest, dict(last, text=last["text"].removesuffix(ending))]


def filter_beats(beats, spans, *, inside):
    """Both streams are ordered and the half-open spans never overlap."""
    spans = iter(spans)
    span = next(spans, None)
    result = []
    for beat in beats:
        tick = beat[0]
        while span and tick >= span[1]:
            span = next(spans, None)
        if (span is not None and span[0] <= tick) == inside:
            result.append(beat)
    return result


def performance_changes(score, directions, report):
    """Keep changes to audible timing separate from notices on written note heads."""
    if directions is None:
        return {}, {}
    review = check_directions(directions, score, report=report)
    notices = {}
    if directions.get("marks"):
        pending = require_resolved_marks(review, include_notices=True,
                                         supported_effects={"durationRatio", "scoop", "dip"})
        for row in pending:
            if row["effect"] not in ("plain", "fullValue"):
                raise ValueError("Only plain and fullValue support provisional notices")
            for key, occurrence in mark_references(row):
                notices[key, occurrence or 1] = row["effect"], occurrence
    # D4 and D5 rule out both a release and a loan on the same note.
    offsets = {(name, row["at"]): -row["ticks"]
               for row in directions.get("releases", []) for name in row["routes"]}
    offsets.update({(name, row["at"]): row["borrow"]
                    for row in directions.get("falls", []) if "borrow" in row for name in row["routes"]})
    if any(step["effect"] == "durationRatio" for step in review.get("effects", ())):
        ends = {(r, n["at"]): n["at"] + duration(n)
                for r, line in score["vocalLines"].items() for n in line["notes"]}
        for step in review["effects"]:
            if step["effect"] == "durationRatio":
                key = step["route"], step["at"]
                offsets[key] = step["until"] - ends[key]
    return offsets, notices


def add_notices(word, route, notices):
    for note in word["rhythm"]["notes"]:
        counts = {}
        for offset, sign in head_marks(note):
            name = sign[1] if isinstance(sign, tuple) else sign
            at = note["at"] + offset
            key = route, at, name
            counts[key] = counts.get(key, 0) + 1
            if entry := notices.pop((key, counts[key]), None):
                effect, occurrence = entry
                notice = dict(at=at, mark=name, effect=effect)
                if occurrence is not None:
                    notice["occurrence"] = occurrence
                word.setdefault("markNotices", []).append(notice)


def audible(beats, route, source, offsets=None):
    offsets = offsets or {}
    name = route["id"]
    windows = []
    for row in route["phrases"]:
        last = source[row["id"]][-1][1][-1]
        end = last["at"] + duration(last) + offsets.get((name, last["at"]), 0)
        if windows and "countIn" in row and row["countIn"][0] < windows[-1][1]:
            raise ValueError(f"{name} {row['id']}: count-in at {row['countIn'][0]} overlaps "
                             f"the previous note ending at {windows[-1][1]}")
        if not windows or "countIn" in row or row.get("watchConductor"):
            windows.append([row["tick"], end])
        else:
            windows[-1][1] = end
    return filter_beats(beats, windows, inside=True)


def measured(beats, clock):
    return {rate: [[values[t], strength] for t, strength in beats] for rate, values in clock.items()}


def project(score, plan, *, rates, locations, notes, phrases, interludes, counts, prompts,
            instruments=None, clock=None, inseparable=None, defaults=None, onsets=None,
            cutoffs=None, responses=None, rests=None, players=None, kinds=None, directions=None, report=None):
    """Return a checked practice fragment and the annotations it cannot carry."""
    validate(score)
    sources = check_practice_guide(plan, score)
    offsets, notices = performance_changes(score, directions, report)
    old = score.get("format") == OLD_LINES and (directions is None or directions["format"] == OLD_DIRECTIONS)
    view = dict(format=OLD if old else CURRENT, rates=rates, locations=locations,
                routes=[], accompaniment=[], scores=[], interludes=[])
    if instruments is not None:
        view["instruments"] = instruments
    if rests is not None:
        view["unaccompanied"] = rests
    view.update(fields(plan, "abbreviations"))
    if "beats" in plan:
        if clock is None or set(clock) != {format(Decimal(str(r)).normalize(), "f") for r in rates}:
            raise ValueError("missing or unexpected beat clock")
        for rate, times in clock.items():
            for tick, _ in plan["beats"]:
                if times.get(tick) is None:
                    raise ValueError(f"missing beat time at {tick} for rate {rate}")
        visible = filter_beats(plan["beats"], plan.get("hiddenBeats", []), inside=False)
        view["beats"] = measured(visible, clock)
    annotations = []
    partners = {}
    places = {}
    for entry in plan["locations"]:
        place = fields(entry, "at", "measure", "cycle", "section", "label", "id")
        if "id" in place:
            key = place["id"]
            places[key] = place
            for group in entry.get("singingGroups", []):
                if inseparable is not None and not any((name, key) in inseparable for name in group):
                    for owner in group:
                        partners[owner, key] = [other for other in group if other != owner]
        else:
            if kinds and entry["at"] in kinds:
                place["kinds"] = kinds[entry["at"]]
            view["interludes"].append(dict(place, words=[], times=interludes[entry["at"]]))
    for route in plan["routes"]:
        name = route["id"]
        result = dict(id=name, label=route["label"], phrases=[])
        if defaults and name in defaults:
            result["defaultFor"] = defaults[name]
        result.update(fields(route, "assignment", "section"))
        # Count-ins must also be clear of the preceding note when clicks are off.
        if plan.get("metronome") or offsets:
            beats = audible(plan.get("beats", ()), route, sources[name], offsets)
            if plan.get("metronome"):
                view.setdefault("metronome", []).append(dict(route=name, picks={}, beats=measured(beats, clock)))
        view["routes"].append(result)
        for item in route["phrases"]:
            key = item["id"]
            row = dict(places[key], times=phrases[name][key], words=[])
            row.update(fields(item, "cue", "joinAfter", "entryMeasure", "endMeasure",
                              "watchConductor", "downbeats"))
            row.update(fields(item, "performer", "scoreEnding"))
            if (name, key) in partners:
                row["together"] = partners[name, key]
            if onsets and key in onsets.get(name, {}):
                row["onset"] = onsets[name][key]
            if players and key in players.get(name, {}):
                row["players"] = players[name][key]
            if "annotation" in item:
                annotations.append(dict(route=name, id=key, annotation=item["annotation"]))
            if "meaning" in item:
                row["meaning"] = item["meaning"]
            if "countIn" in item:
                row["countIn"] = {r: [by_tick[t] for t in item["countIn"]]
                                  for r, by_tick in counts[name].items()}
            for word, (group, rhythm) in zip(item["words"], sources[name][key], strict=True):
                shown = display_word(word, group, rhythm, score["ticksPerQuarter"], notes[name])
                if notices:
                    add_notices(shown, name, notices)
                row["words"].append(shown)
            if "scoreEnding" in item:
                omit_ending(row["words"][-1], item["scoreEnding"])
            result["phrases"].append(row)
        if "questions" in route:
            questions = []
            for q in route["questions"]:
                question = dict(q, leadIn=prompts[name][q["id"]])
                if cutoffs and q["id"] in cutoffs.get(name, {}):
                    question["voicesUntil"] = cutoffs[name][q["id"]]
                questions.append(question)
            deck = dict(route=name, picks={}, questions=questions)
            if responses and name in responses:
                deck["responses"] = responses[name]
            view.setdefault("recall", []).append(deck)
    if notices:
        raise ValueError("D9 mark notice was not placed on a word")
    check(view, fragment=True)
    return view, annotations


def project_package(package, **measurements):
    """Use one verified score package, including any performance directions."""
    from package import ScorePackage
    if not isinstance(package, ScorePackage):
        raise TypeError("expected a score from read_score")
    files = package.expanded_files
    if "practice-guide.json" not in files:
        raise ValueError("score package has no practice-guide.json")
    directions = parse(files["directions.json"]) if "directions.json" in files else None
    source = package.derived if directions and directions.get("marks") else None
    return project(parse(files["vocal-lines.json"]), parse(files["practice-guide.json"]),
                   directions=directions, report=source["report"] if source else None, **measurements)

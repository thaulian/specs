"""Check performance directions against a validated, expanded vocal score."""
from bisect import bisect_right
from collections import defaultdict
from fractions import Fraction
from itertools import pairwise
from math import isfinite
from pathlib import Path

from jsonschema import Draft202012Validator
from performance_curves import articulated_duration
from validate import before_curves, legacy_schema, OLD_LINES, duration, group_changes, head_marks, is_integer, load

schema = load(Path(__file__).resolve().parents[1] / "schemas" / "directions.schema.json")
Draft202012Validator.check_schema(schema)
validator = Draft202012Validator(schema)
OLD_DIRECTIONS = "thaulian.directions/v0.3"
V4 = "thaulian.directions/v0.4"
previous = before_curves(schema, V4)
v4_validator = Draft202012Validator(previous)
old_validator = Draft202012Validator(legacy_schema(previous, OLD_DIRECTIONS))


def require(condition, rule, where):
    if not condition:
        raise ValueError(f"{rule} {where}")


def check_clock(data, length):
    tempos = []
    for row in data.get("tempos", []):
        at, rate = row["at"], row["quartersPerMinute"]
        require((at == 0 if not tempos else at > tempos[-1]) and at < length
                and (isinstance(rate, int) or isfinite(rate)), "D2", f"tempo at {at}")
        tempos.append(at)
    end = 0
    for row in data.get("stretches", []):
        start = row["at"]
        written = sum(width for width, _ in row["spans"])
        played = sum(width for _, width in row["spans"])
        faster = row["kind"] == "accelerando"
        require(played < written if faster else played > written, "D2", f"duration at {start}")
        stop = start + written
        i = bisect_right(tempos, start)
        require(end <= start and stop <= length and (i == len(tempos) or tempos[i] >= stop),
                "D2", f"stretch at {start}")
        end = stop
    check_curves(data, length)


def check_curves(data, length):
    """D2. No implicit ramp or alignment to an unrelated tempo change."""
    tempos = data.get("tempos", [])
    ticks = [t["at"] for t in tempos]
    stretches = [(s["at"], s["at"] + sum(w for w, _ in s["spans"]))
                 for s in data.get("stretches", [])]

    def disjoint(start, end):
        require(all(end <= a or b <= start for a, b in stretches), "D2", f"stretch overlap at {start}")

    previous_at = -1
    for hint in data.get("tempoHints", []):
        at = hint["at"]
        require(previous_at < at < length, "D2", f"hint at {at}")
        previous_at = at
    for i, row in enumerate(tempos):
        if "transition" not in row:
            continue
        t, start = row["transition"], row["at"]
        end = t["until"]
        following = ticks[i+1] if i+1 < len(ticks) else None
        require(start < end <= length and (following is None or end <= following)
                and ("target" in t or following == end) and isfinite(t.get("target", 1)),
                "D2", f"transition at {start}")
        disjoint(start, end)
    last = 0
    for row in data.get("rubato", []):
        start, end = row["at"], row["until"]
        width = row.get("frameLength", end-start)
        require(last <= start < end <= length and isfinite(row["intensity"])
                and (end-start) % width == 0 and (row.get("loop") or width == end-start),
                "D2", f"rubato at {start}")
        require(all((tick-start) % width == 0 for tick in ticks if start < tick < end),
                "D2", f"rubato moves tempo at {start}")
        disjoint(start, end)
        last = end


def check_dynamics(rows, length, *, interior_levels=False):
    for route, entries in rows.items():
        end = 0
        score_span = False
        seen = set()
        for row in sorted(entries, key=lambda r: (r["at"], "change" in r)):
            at = row["at"]
            key = at, "change" in row
            inside = interior_levels and score_span and "level" in row and row["basis"] == "score"
            require(key not in seen and (at >= end or inside), "D6", f"{route} at {at}")
            seen.add(key)
            if "change" in row:
                score_span = row["basis"] == "score"
                end = row["until"]
                require("target" not in row.get("curve", {}) or end == length,
                        "D6", f"{route} curve target only at score end {at}")
                require(at < end <= length, "D6", f"{route} at {at}")


def check_connections(rows, score, releases):
    if not rows:
        return
    # Syllables keep their own onsets even when a vowel spans a boundary.
    # Only an explicit direction connects two notes. Never infer it from text.
    adjacent = {(route, right["at"]): (left, right)
                for route, line in score["vocalLines"].items()
                for left, right in pairwise(line["notes"])}
    seen = set()
    for row in rows:
        for route in row["routes"]:
            key = route, row["at"]
            require(key in adjacent and key not in seen, "D7", key)
            seen.add(key)
            left, right = adjacent[key]
            require(left["at"] + duration(left) == right["at"]
                    and left["pitch"] == right["pitch"]
                    and (route, left["at"]) not in releases and "fall" not in left
                    and not any(head_marks(left)) and not any(head_marks(right)), "D7", key)


def check_borrow_groups(lines, windows):
    """Every member stays through [end, end + borrow). Borrowed intervals cannot overlap."""
    if not windows:
        return
    for spans in windows.values():
        spans.sort()
    end = max(spans[-1][1] for spans in windows.values())
    for at, members in group_changes(lines, until=end):
        for route in members:
            if spans := windows.get(route):
                i = bisect_right(spans, at, key=lambda span: span[0])
                if i:
                    _, until, note_at = spans[i - 1]
                    require(at >= until, "D5", (route, note_at))


def written_positions(report, field, score):
    # The expanded score and the supplied lines may use different tick grids.
    if report is not None:
        for source in report.get(field, ()):
            tick, fraction = divmod(int(source["expandedAt"]) * int(score["ticksPerQuarter"]),
                                    int(report["sourceTicksPerQuarter"]))
            if not fraction:
                yield (source["route"], tick), source


def check_endings(rows, score, notes, releases, falls, report):
    if not rows:
        return
    endings, seen = {}, set()
    printed = defaultdict(list)
    for location, source in written_positions(report, "restLyrics", score):
        printed[location].append(source["text"])
    for route, line in score["vocalLines"].items():
        index = 0
        for syllable in line["syllables"]:
            index += syllable["notes"]
            note = line["notes"][index - 1]
            at = note["at"] + duration(note)
            endings[route, at] = (route, note["at"]), syllable["text"]
    for row in rows:
        at, suffix = row["at"], row["suffix"]
        for route in row["routes"]:
            key = route, at
            require(key in endings and key not in seen, "D8", key)
            seen.add(key)
            start, text = endings[key]
            _, following = notes[start]
            require(at < following and text.endswith(suffix) and text != suffix, "D8", key)
            require(start not in releases and "borrow" not in falls.get(start, {}), "D8", key)
            require(all(text == suffix for text in printed.get(key, ())), "D8", key)


def printed_name(source):
    """Use the typed XML evidence. An interval needs a matching end in this route."""
    category, name = source["category"], source["mark"]
    if category == "notations":
        return source.get("other") if "until" in source else None
    if name in ("scoop", "staccato"):
        return name if category == "articulations" and "other" not in source else None
    if name in ("mordent", "inverted-mordent", "trill-mark", "turn") and category != "ornaments":
        return None
    if name in ("tenuto", "accent", "caesura", "breath-mark") and category != "articulations":
        return None
    return source.get("other")


def mark_targets(row):
    """Position-only view for producers that cannot render repeated symbols."""
    for key, number in mark_references(row):
        require(number in (None, 1), "D9", (key, "producer cannot distinguish occurrences"))
        yield key


def mark_references(row):
    for position in row["where"]:
        for route in position["routes"]:
            number = None
            if "occurrence" in position:
                raw = position["occurrence"]
                require(is_integer(raw) and raw > 0, "D9", position)
                number = int(raw)
            yield (route, position["at"], row["mark"]), number


def review_marks(rows, score, report=None, releases=()):
    """Check printed witnesses separately from the descriptions in expanded lines."""
    pending, unverified, seen = [], [], set()
    available, unpaired = defaultdict(list), []
    for route, line in score["vocalLines"].items():
        for note in line["notes"]:
            for offset, mark in head_marks(note):
                other = isinstance(mark, tuple)
                key = route, note["at"] + offset, mark[1] if other else mark
                available[key].append((note, mark))
    proof = defaultdict(list)
    for (route, at), source in written_positions(report, "sourceMarks", score):
        if source.get("endpoint") == "stop" and "from" not in source:
            unpaired.append((route, at, source["mark"] + " stop"))
        if score.get("format") == OLD_LINES:
            if name := printed_name(source):
                proof[route, at, name].append(source)
            continue
        name = source.get("other", source["mark"])
        if "other" in source or name in ("scoop", "staccato"):
            proof[route, at, name].append(source)
    def describe(key, number):
        route, at, mark = key
        item = dict(route=route, at=at, mark=mark)
        if len(available[key]) > 1:
            item["occurrence"] = number
        return item

    for row in rows:
        for key, occurrence in mark_references(row):
            route, at, name = key
            matches = available.get(key, ())
            number = occurrence or 1
            ref = key, number
            require((occurrence is not None or len(matches) == 1)
                    and 1 <= number <= len(matches) and ref not in seen, "D9", ref)
            seen.add(ref)
            note, sign = matches[number - 1]
            other = isinstance(sign, tuple)
            if row["effect"] in ("scoop", "dip"):
                require(sign == "scoop", "D9", ref)
            if row["effect"] == "fullValue":
                require(sign in (("other", "tenuto"), ("other", "tenuto", "articulations", "tenuto"))
                        and (route, note["at"]) not in releases and
                        all(mark != "staccato" for _, mark in head_marks(note)), "D9", key)
            if report is None:
                unverified.append(describe(key, number))
            else:
                witness = proof.get(key, ())
                require(len(witness) == len(matches), "D9", ref)
                source = witness[number - 1]
                require(printed_name(source) == name and ("other" in source) == other, "D9", ref)
                if other and len(sign) > 2:
                    require(sign[2:] == (source["category"], source["mark"]), "D9", ref)
                if name in ("caesura", "breath-mark"):
                    last = note["heads"][-1]
                    end = note["at"] + duration(note)
                    require(other and row["effect"] == "plain" and source["mark"] == name
                            and source["category"] == "articulations" and at + last["ticks"] == end
                            and not any(note["at"] < g["at"] < end for g in score["vocalLines"][route]["groups"]),
                            "D9", key)
                if row["effect"] == "fullValue":
                    require(source["category"] == "articulations"
                            and source["mark"] == "tenuto", "D9", key)
        if "question" in row:
            pending.append(dict(direction="marks", **row))
    missing = [describe(key, number) for key in sorted(available)
               for number in range(1, len(available[key]) + 1) if (key, number) not in seen]
    missing.extend(dict(route=r, at=t, mark=m) for r, t, m in sorted(unpaired))
    if score.get("format") == OLD_LINES:
        missing.sort(key=lambda row: (row["route"], row["at"], row["mark"]))
    return dict(pending=pending, unverifiedMarks=unverified, unresolvedMarks=missing)


def require_resolved_marks(review, *, include_notices=False, supported_effects=()):
    """A structural check never grants permission to ignore a mark when singing."""
    for field in ("unverifiedMarks", "unresolvedMarks"):
        if items := review[field]:
            raise ValueError(f"D9 {field}: {items[0]}")
    if review["pending"] and not include_notices:
        raise ValueError("D9 provisional marks require visible notices")
    for request in review.get("effects", ()):
        if request["effect"] not in supported_effects:
            raise ValueError("D9 unsupported effect: " + request["effect"])
    return review["pending"]


def apply_marks(rows, notes, releases, falls):
    """Resolve note-relative releases and the available windows, never an engine curve."""
    requests = []
    for row in rows:
        if row["effect"] != "durationRatio":
            continue
        part = Fraction(row["sounding"])
        require(part < 1 and str(part) == row["sounding"], "D9", row["sounding"])
        for (route, at, name), occurrence in mark_references(row):
            key = route, at
            require(key in notes and key not in releases, "D9", key)
            note = notes[key][0]
            require(len(note.get("heads", ())) == 1, "D9", key)
            ticks = articulated_duration(duration(note), relative=part)
            require(ticks.denominator == 1, "D9", (key, "finer grid required"))
            releases[key] = duration(note) - int(ticks)
            requests.append(dict(route=route, at=at, mark=name, effect="durationRatio",
                                 sounding=row["sounding"], until=at + int(ticks)))
            if occurrence is not None:
                requests[-1]["occurrence"] = occurrence
    motion = {}
    for row in rows:
        if row["effect"] not in ("scoop", "dip"):
            continue
        for (route, at, name), occurrence in mark_references(row):
            require((route, at) not in motion, "D9", (route, at))
            motion[route, at] = row, occurrence
    if not motion:
        return requests
    for key, (note, _) in notes.items():
        route, start = key
        at = start
        for index, head in enumerate(note.get("heads", ())):
            stop = at + head["ticks"]
            if action := motion.pop((route, at), None):
                row, occurrence = action
                require((index == 0) == (row["effect"] == "scoop") and
                        row["cents"] <= note["pitch"] * 100, "D9", (route, at))
                fall = {**note.get("fall", {}), **falls.get(key, {})}
                end = start + duration(note) - releases.get(key, 0)
                before = min(stop, end + fall.get("borrow", 0) - fall.get("ticks", 0))
                require(at < before, "D9", (route, at, "no room before release or fall"))
                step = dict(route=route, at=at, mark=row["mark"], effect=row["effect"],
                            cents=row["cents"], before=before)
                if "fall" in note and "ticks" not in fall:
                    step["needsFallTiming"] = True
                if occurrence is not None:
                    step["occurrence"] = occurrence
                requests.append(step)
            at = stop
    require(not motion, "D9", list(motion)[:1])
    return requests


def validate_document(data):
    reader = old_validator if isinstance(data, dict) and data.get("format") == OLD_DIRECTIONS else validator
    if isinstance(data, dict) and data.get("format") == V4:
        reader = v4_validator
    reader.validate(data)


def check_directions(data, score, *, report=None):
    validate_document(data)
    length = sum(m["ticks"] for m in score["measures"])
    check_clock(data, length)
    notes = {}
    for route, line in score["vocalLines"].items():
        following = length
        for note in reversed(line["notes"]):
            notes[route, note["at"]] = note, following
            following = note["at"]

    releases, falls, dynamics = {}, defaultdict(dict), defaultdict(list)
    for category in ("releases", "falls", "dynamics"):
        for row in data.get(category, []):
            at = row["at"]
            for route in row["routes"]:
                key = route, at
                require(route in score["vocalLines"] and at < length, "D3", key)
                if category == "dynamics":
                    dynamics[route].append(row)
                    continue
                require(key in notes, "D3", key)
                if category == "releases":
                    require(key not in releases, "D4", key)
                    releases[key] = row["ticks"]
                else:
                    printed = notes[key][0].get("fall")
                    require(printed is not None, "D5", key)
                    for field in ("ticks", "cents", "borrow"):
                        if field in row:
                            require(field not in falls[key] and
                                    (field not in printed or row["basis"] == "directive"),
                                    "D5", (key, field))
                            falls[key][field] = row[field]
    effects = apply_marks(data.get("marks", []), notes, releases, falls)
    check_connections(data.get("connections", []), score, releases)
    check_dynamics(dynamics, length, interior_levels=True)
    windows = defaultdict(list)
    for key in releases.keys() | falls.keys():
        route, at = key
        note, following = notes[key]
        width = duration(note)
        cut = releases.get(key, 0)
        fall = {**note.get("fall", {}), **falls.get(key, {})}
        borrow = fall.get("borrow", 0)
        require(cut < width and not (cut and borrow), "D4", key)
        end = at + width
        if borrow:
            require(end + borrow <= following, "D5", key)
            windows[route].append((end, end + borrow, at))
        require(fall.get("ticks", 0) < width - cut + borrow
                and fall.get("cents", 0) <= 100 * note["pitch"], "D5", key)
    check_borrow_groups(score["vocalLines"], windows)
    check_endings(data.get("endings", []), score, notes, releases, falls, report)
    review = review_marks(data.get("marks", []), score, report, releases)
    if effects:
        review["effects"] = effects
    return review

"""Offline structural and cross-reference checks for practice data."""
from argparse import ArgumentParser
from itertools import pairwise
from math import isfinite, prod
from decimal import Decimal
from collections import Counter
from sys import float_info
from pathlib import Path

from jsonschema import Draft202012Validator

from validate import load, duration, head_marks, legacy_schema
from practice_relations import check_relations

SCHEMA = load(Path(__file__).resolve().parents[1] / "schemas" / "practice.schema.json")
SONG = Draft202012Validator(SCHEMA)
PRACTICE = SONG.evolve(schema=SCHEMA["properties"]["practice"])
OLD = "thaulian.practice/v0.1"
OLD_SONG = Draft202012Validator(legacy_schema(SCHEMA, OLD, practice=True))
OLD_PRACTICE = OLD_SONG.evolve(schema=OLD_SONG.schema["properties"]["practice"])
CURRENT = SCHEMA["$defs"]["practice"]["properties"]["format"]["const"]


def require(condition, rule, path, message):
    if not condition:
        raise ValueError(f"{rule} {path}: {message}")


def index(rows, path):
    result = {}
    for i, row in enumerate(rows):
        key = row["id"]
        require(key not in result, "P1", f"{path}/{i}/id", f"duplicate id {key!r}")
        result[key] = row
    return result


def finite_seconds(value):
    try:
        return isfinite(value)
    except OverflowError:
        return False


def clocks(values, rates, path, *, nullable=False):
    require(values.keys() == rates, "P2a", path, "expected one interval per rate")
    for key, span in values.items():
        if nullable and span is None:
            continue
        start, end = span
        require(start < end and finite_seconds(end), "P2b", f"{path}/{key}", "expected start < end")


def check_notices(word, path):
    hits, shortened, optional = Counter(), set(), set()
    start = 0
    for group in word.get("syllables", ()):
        if group.get("pitchOptional"):
            optional.add(start)
        start += group["notes"]
    for index, note in enumerate(word["rhythm"]["notes"]):
        if index in optional:
            continue
        marks = list(head_marks(note))
        staccato = any(mark == "staccato" for _, mark in marks)
        for offset, mark in marks:
            name = mark[1] if isinstance(mark, tuple) else mark
            at = note["at"] + offset
            hits[at, name] += 1
            if name == "tenuto" and (staccato or len(mark) > 2 and mark[2:] != ("articulations", "tenuto")):
                shortened.add(((at, name), hits[at, name]))
    seen = set()
    for i, item in enumerate(word["markNotices"]):
        key = item["at"], item["mark"]
        number = item.get("occurrence", 1)
        require(("occurrence" in item or hits[key] == 1)
                and 1 <= number <= hits[key] and (key, number) not in seen and
                (item["effect"] != "fullValue" or (key, number) not in shortened),
                "P3f", f"{path}/markNotices/{i}", "expected one compatible sign in this word")
        seen.add((key, number))


def check_word(word, path, rates):
    for i, note in enumerate(word["notes"]):
        clocks(note, rates, f"{path}/notes/{i}")
    count = len(word["notes"])
    if "pitches" in word:
        require(len(word["pitches"]) == len(word["rhythm"]["notes"]) == count,
                "P3a", path, "pitches, rhythm and playback must cover the same notes")
        rhythm = word["rhythm"]["notes"]
        require(all(a["at"] + duration(a) <= b["at"] for a, b in pairwise(rhythm)),
                "P3c", path + "/rhythm/notes", "overlapping score notes")
        for i, note in enumerate(rhythm):
            fall = note.get("fall", {})
            require(fall.get("cents", 0) <= 100 * word["pitches"][i], "P3d",
                    f"{path}/rhythm/notes/{i}/fall/cents", "fall below MIDI range")
            require(fall.get("ticks", 0) < duration(note), "P3e", f"{path}/rhythm/notes/{i}/fall/ticks",
                    "fall must be shorter than note")
    if "markNotices" in word:
        check_notices(word, path)
    for field, size, text in (("syllables", "notes", word.get("reading", word["text"])),
                              ("written", "syllables", word["text"])):
        if field in word:
            groups = word[field]
            require(sum(g[size] for g in groups) == count and
                    "".join(g["text"] for g in groups) == text,
                    "P3b", f"{path}/{field}", f"expected {count} {size} and matching text")
            count = len(groups)


def check_rows(rows, path, view, rates):
    index(rows, path)
    seen = set()
    ends = dict.fromkeys(rates, 0)
    for i, row in enumerate(rows):
        here = f"{path}/{i}"
        at = row["at"]
        require(at in view["locations"] and at not in seen, "P4a", here + "/at",
                "expected a distinct location listed in locations")
        seen.add(at)
        clocks(row["times"], rates, here + "/times")
        for rate, (start, end) in row["times"].items():
            require(ends[rate] <= start, "P4b", here + "/times/" + rate, "overlap or out of order")
            ends[rate] = end
        for j, word in enumerate(row["words"]):
            check_word(word, f"{here}/words/{j}", rates)


def check_picks(picks, choices, path, *, complete):
    require(not complete or choices.keys() == picks.keys(), "P5c", path, "incomplete choice map")
    for key, option in picks.items():
        require(option in choices.get(key, {}), "P5d", path, f"unknown selection {key}={option}")


def check_deck(deck, path, routes, choices, rates):
    route = deck["route"]
    require(route in routes, "P5e", path + "/route", "unknown route")
    check_picks(deck["picks"], choices[route], path + "/picks", complete=True)
    rows = list(routes[route]["phrases"])
    for key, option in deck["picks"].items():
        rows.extend(choices[route][key][option]["phrases"])
    phrases = index(rows, path + "/resolved")
    questions = index(deck["questions"], path + "/questions")
    for i, q in enumerate(deck["questions"]):
        here = f"{path}/questions/{i}"
        require(all(k in phrases for k in q["answer"]) and
                (q["cue"] is None or q["cue"] in phrases), "P6a", here, "unknown phrase")
        children = q["children"]
        require(all(k in questions for k in children), "P6b", here + "/children", "unknown child")
        if children:
            require([p for k in children for p in questions[k]["answer"]] == q["answer"],
                    "P6c", here + "/children", "children must reconstruct the answer")
        clocks(q["leadIn"], rates, here + "/leadIn", nullable=True)
        cuts = q.get("voicesUntil", {})
        require(cuts.keys() <= rates, "P7a", here + "/voicesUntil", "unknown rate")
        for rate, lead in q["leadIn"].items():
            entry = phrases[q["answer"][0]]["times"][rate][0]
            require(lead is None or lead[1] == entry, "P7b", here + "/leadIn/" + rate,
                    "lead-in must end at entry")
            require(rate not in cuts or (lead and lead[0] < cuts[rate] < entry),
                    "P7c", here + "/voicesUntil/" + rate, "cut outside lead-in")
            if q["cue"] is not None:
                require(phrases[q["cue"]]["times"][rate][1] <= entry, "P7d", here + "/cue",
                        "cue overlaps answer")
    # Child answers are nonempty. Hence only a single-child edge
    # can preserve the answer length and participate in a cycle.
    done = set()
    for key in questions:
        chain = set()
        while key not in done and len(questions[key]["children"]) == 1:
            require(key not in chain, "P6d", path + "/questions", "cyclic child links")
            chain.add(key)
            key = questions[key]["children"][0]
        done.update(chain)
    for rate, windows in deck.get("responses", {}).items():
        prior = -1
        for i, (start, end) in enumerate(windows):
            require(rate in rates and prior < start < end and finite_seconds(end), "P7e",
                    f"{path}/responses/{rate}/{i}", "unknown rate or invalid response window")
            prior = end
        own = [extent(row, rate) for row in rows]
        others = []
        for key, other in routes.items():
            if key == route:
                continue
            others.extend(extent(row, rate) for row in other["phrases"])
            for block in other.get("choices", []):
                default = choices[key][block["id"]][block["default"]]
                others.extend(extent(row, rate) for row in default["phrases"])
        heard = merged(others)
        for i, (start, end) in enumerate(windows):
            here = f"{path}/responses/{rate}/{i}"
            require(any(b <= start for a, b in own) and any(a >= end for a, b in own)
                    and not any(a < end and b > start for a, b in own),
                    "P7f", here, "response outside internal rest")
            require(any(a <= start < end <= b for a, b in heard)
                    and not any(a < start < b or a < end < b for a, b in others),
                    "P7g", here, "response crosses silence or cuts a phrase")


def extent(row, rate):
    start, end = row["times"][rate]
    return start, max(end, vocal_window(row, rate)[1])


def merged(spans):
    result = []
    for start, end in sorted(spans):
        if not result or result[-1][1] < start:
            result.append([start, end])
        else:
            result[-1][1] = max(result[-1][1], end)
    return result


def increasing(values):
    return all(a < b for a, b in pairwise(values))


def check_beats(beats, rates, path):
    require(beats.keys() == rates, "P8a", path, "expected all rates")
    for rate, items in beats.items():
        require([b for _, b in items] == [b for _, b in beats["1"]], "P8b", path + "/" + rate,
                "beat count or accents differ")
        require(increasing(t for t, _ in items), "P8c", path + "/" + rate, "unordered beats")


def check_tracks(song, routes, rates):
    index(song["tracks"], "/tracks")
    for i, track in enumerate(song["tracks"]):
        path = f"/tracks/{i}"
        require(set(track.get("slow", {})) <= rates - {"1"}, "P9a", path + "/slow", "unknown rate")
        if "part" in track:
            require(track["part"] in routes, "P9b", path + "/part", "unknown route")
        if "channels" not in track:
            continue
        members = {r for lane in track["channels"] if lane for r in lane}
        require(members and members <= routes.keys(), "P9c", path + "/channels", "missing or unknown route")
        tones = sorted(track["probe"]["hz"])
        require(len(tones) == len(track["channels"]), "P9d", path + "/probe/hz", "one tone per channel")
        require(all(Decimal(str(b))-Decimal(str(a)) >= 200 for a, b in pairwise(tones)), "P9e", path + "/probe/hz", "tones too close")
        if "fallback" in track:
            require(track["fallback"].keys() == members, "P9f", path + "/fallback", "route mismatch")
    labels = {item["label"] for item in song["practice"]["scores"]}
    for i, source in enumerate(song.get("sources", [])):
        for j, item in enumerate(source.get("from", [])):
            if isinstance(item, dict) and "score" in item:
                require(item["score"] in labels, "P9g", f"/sources/{i}/from/{j}/score", "unknown score")


def check_entry(row, notes, rates, path):
    for rate, onset in row.get("onset", {}).items():
        require(rate in rates and onset < row["times"][rate][0], "P10a", path + "/onset/" + rate,
                "onset must precede playback")
    if "countIn" not in row:
        return
    count = row["countIn"]
    size = len(count["1"])
    require(count.keys() == rates and all(len(ts) == size for ts in count.values()),
            "P10b", path + "/countIn", "different count-in lengths")
    for rate, times in count.items():
        require(increasing(times) and times[-1] < notes[0][rate][0], "P10c", path + "/countIn/" + rate,
                "count-in must increase and precede the first note")
    indices = row["downbeats"]
    require(increasing(indices) and all(0 <= i < size for i in indices), "P10d",
            path + "/downbeats", "invalid downbeat index")


def check_timeline(view, routes, rates, tracks):
    points = [({r: 0 for r in rates}, "/start")]
    places = view["locations"]
    used = set()
    partners, omitted = {}, set()
    languages = set()

    def add_span(span, path):
        for i in (0, 1):
            points.append(({r: span[r][i] for r in rates}, f"{path}/{i}"))

    def enter(row, path, entry, kind):
        at = row["at"]
        require(at.split("-")[2][0] == kind, "P11g", path + "/at", "wrong locator kind")
        used.add(at)
        require(at in places and places[at].keys() == rates and
                all(places[at][r] <= entry[r][0] for r in rates),
                "P11a", path + "/at", "missing location or after first onset")
        add_span(row["times"], path + "/times")

    for i, row in enumerate(view["interludes"]):
        path = f"/interludes/{i}"
        clocks(row["times"], rates, path + "/times")
        enter(row, path, row["times"], "i")
    for i, route in enumerate(routes.values()):
        path = f"/routes/{i}"
        banks = [(path, route["phrases"])]
        for j, choice in enumerate(route.get("choices", [])):
            for k, option in enumerate(choice["options"]):
                banks.append((f"{path}/choices/{j}/options/{k}", option["phrases"]))
        for bank, rows in banks:
            for j, row in enumerate(rows):
                here = f"{bank}/phrases/{j}"
                notes = []
                for k, word in enumerate(row["words"]):
                    if not word.get("vocalise"):
                        languages.add(word["lang"])
                    for m, note in enumerate(word["notes"]):
                        add_span(note, f"{here}/words/{k}/notes/{m}")
                        notes.append(note)
                enter(row, here, notes[0], "v")
                check_entry(row, notes, rates, here)
                for rate in rates:
                    start, end = row["times"][rate]
                    require(start <= notes[0][rate][0] and end > notes[-1][rate][0],
                            "P11b", here + "/times/" + rate, "playback misses a note attack")
                    require(all(a[rate][1] <= b[rate][0] for a, b in pairwise(notes)),
                            "P11c", here + "/words", "overlapping notes")
                if "together" not in row:
                    omitted.add((row["at"], route["id"]))
                else:
                    members = set(row["together"])
                    require(route["id"] not in members and members <= routes.keys(), "P12a",
                            here + "/together", "unknown route or self")
                    key = (row["at"], route["id"])
                    partners.setdefault(key, []).append((members | {route["id"]}, here))
    for (at, owner), groups in partners.items():
        for group, path in groups:
            require(all(g == group for g, _ in groups) and
                    (len(group) == 1 or (at, owner) not in omitted),
                    "P12e", path + "/together", "inconsistent group across options")
            for other in group - {owner}:
                require(any(g == group for g, _ in partners.get((at, other), [])),
                        "P12b", path + "/together", "group not reciprocal")
    for i, track in enumerate(tracks):
        names = {name for channel in track.get("channels", []) for name in channel or []}
        for (_, owner), groups in partners.items():
            require(owner not in names or groups[0][0] <= names, "P12f",
                    f"/tracks/{i}/channels", "missing singing partner")
    require(used == places.keys(), "P11d", "/locations", "unreferenced location")
    for at, point in places.items():
        points.append((point, f"/locations/{at}"))
    # Group independently on each axis. The order within a simultaneous
    # group can legitimately differ between recordings.
    def together(a, b):
        return abs(a-b) <= 1e-6 + float_info.epsilon * max(abs(a), abs(b))

    def groups(rate):
        result = [0] * len(points)
        first = previous = 0
        group = 0
        for i in sorted(range(len(points)), key=lambda j: points[j][0][rate]):
            point, path = points[i]
            value = point[rate]
            if not together(value, previous):
                first = value
                group += 1
            require(together(value, first), "P11e", path, "ambiguous simultaneous positions")
            result[i] = group
            previous = value
        return result

    baseline = groups("1")
    for rate in rates - {"1"}:
        other = groups(rate)
        for i, (point, path) in enumerate(points):
            require(baseline[i] == other[i], "P11f", path + "/" + rate, "inconsistent position order")
    ordered = sorted(places, key=lambda at: places[at]["1"])
    for left, right in pairwise(ordered):
        require(all(places[left][r] < places[right][r] for r in rates),
                "P11h", "/locations/" + right, "ambiguous location order")
        a, b = (at.split("-")[0].lstrip("0") for at in (left, right))
        require((len(a), a) <= (len(b), b), "P11i", "/locations/" + right, "earlier round")
    return languages


def vocal_window(row, rate):
    return row["words"][0]["notes"][0][rate][0], row["words"][-1]["notes"][-1][rate][1]


def compatible(lane, other):
    return lane is None or other is None or lane == other or lane[0] != other[0]


def guaranteed(lanes, sizes, current):
    """A shared event is present if fixed, local, or supplied by every alternative."""
    if None in lanes or current in lanes:
        return True
    return any(n == sizes[block] for block, n in Counter(k for k, _ in lanes).items())


def check_lanes(rows, rates, sizes):
    # A lane is the fixed part or one particular alternative. The last row
    # in each compatible lane suffices for overlap and count-in checks.
    latest, seen, joins = {}, {}, {}
    for row, lane, here in sorted(rows, key=lambda x: x[0]["times"]["1"][0]):
        for key in ("id", "at"):
            lanes = seen.setdefault((key, row[key]), set())
            require(not any(compatible(lane, other) for other in lanes), "P15e", here, "repeated phrase")
            lanes.add(lane)
        for other, old in latest.items():
            if not compatible(lane, other):
                continue
            for rate in rates:
                end = vocal_window(old, rate)[1]
                require(old["times"][rate][1] <= row["times"][rate][0] and
                        end <= vocal_window(row, rate)[0] + 1e-9,
                        "P15f", here, "selected phrases overlap")
                if "countIn" in row:
                    require(row["countIn"][rate][0] >= end - 1e-9, "P15g", here,
                            "count-in starts during an earlier note")
        latest[lane] = row
        for rate in rates:
            entry = (rate, row["times"][rate][0], vocal_window(row, rate)[0])
            joins.setdefault(entry, set()).add(lane)
    for row, lane, here in rows:
        for rate in rates:
            stop = row["times"][rate][1]
            release = vocal_window(row, rate)[1]
            if stop < release:
                require(guaranteed(joins.get((rate, stop, release), set()), sizes, lane),
                        "P15j", here + "/times/" + rate, "cut without a matching next attack")


def check_sequences(view, routes, choices, rates):
    metadata, cues, sizes = {}, {}, {}
    for i, route in enumerate(routes.values()):
        path = f"/routes/{i}"
        blocks = route.get("choices", [])
        for rate in rates:
            intervals = sorted(c["switch"][rate] for c in blocks)
            require(all(a[1] <= b[0] for a, b in pairwise(intervals)), "P15a",
                    path + "/choices", "overlapping switches")
        banks = [(path, None, route["phrases"])]
        for j, block in enumerate(blocks):
            sizes[(i, j)] = len(block["options"])
            for k, option in enumerate(block["options"]):
                banks.append((f"{path}/choices/{j}/options/{k}", ((i, j), k), option["phrases"]))
        all_rows = []
        for bank, lane, rows in banks:
            for j, row in enumerate(rows):
                here = f"{bank}/phrases/{j}"
                at = row["at"]
                position = tuple(row[key] for key in ("id", "measure", "cycle", "section"))
                for other, value in metadata.setdefault(at, []):
                    if compatible(lane, other):
                        require(value == position, "P15b", here + "/at", "inconsistent shared location")
                metadata[at].append((lane, position))
                require("joinAfter" not in row or "cue" in row, "P15c", here, "late entry needs a cue")
                if "cue" in row:
                    prefix = row.get("joinAfter", 0)
                    cues.setdefault((at, row["cue"]), []).append((lane, prefix, prefix + len(row["words"]), here))
                require("groupStart" not in row["words"][0], "P15d", here, "first word starts a group")
                all_rows.append((row, lane, here))
        check_lanes(all_rows, rates, sizes)
    for group in cues.values():
        full = {lane for lane, prefix, _, _ in group if prefix == 0}
        for lane, _, total, here in group:
            require(guaranteed(full, sizes, lane) and
                    all(n == total for other, _, n, _ in group if compatible(lane, other)),
                    "P15h", here + "/cue", "inconsistent cue length or missing full phrase")
    positions = sorted(view["locations"], key=lambda at: view["locations"][at]["1"])
    cycles = [metadata[at][0][1][2] for at in positions if at in metadata]
    require(all(a <= b for a, b in pairwise(c for c in cycles if c is not None)),
            "P15i", "/locations", "cycle goes backwards")
    if "unaccompanied" in view:
        gaps = view["unaccompanied"]
        require(gaps.keys() == rates and len({len(v) for v in gaps.values()}) == 1,
                "P16a", "/unaccompanied", "different rest counts")
        for rate, spans in gaps.items():
            require(all(a < b for a, b in spans) and all(a[1] <= b[0] for a, b in pairwise(spans)),
                    "P16b", "/unaccompanied/" + rate, "invalid or overlapping rests")
    if "metronome" in view:
        expected = sum(prod(len(ways) for ways in blocks.values()) for blocks in choices.values())
        require(len(view["metronome"]) == expected, "P16c", "/metronome", "missing selection")
    for i, entry in enumerate(view.get("metronome", [])):
        route = entry["route"]
        rows = list(routes[route]["phrases"])
        for key, pick in entry["picks"].items():
            rows.extend(choices[route][key][pick]["phrases"])
        rows.sort(key=lambda r: r["times"]["1"][0])
        for rate, beats in entry["beats"].items():
            windows = []
            for row in rows:
                start, end = vocal_window(row, rate)
                if not windows or "countIn" in row or row.get("watchConductor"):
                    windows.append([start, end])
                else:
                    windows[-1][1] = end
            require(all(any(a-1e-9 <= t < b-1e-9 for a, b in windows) for t, _ in beats),
                    "P16d", f"/metronome/{i}/beats/{rate}", "beat outside singing window")


def check(data, *, fragment=False):
    view = data if fragment or not isinstance(data, dict) else data.get("practice")
    if isinstance(view, dict) and view.get("format") == OLD:
        validator = OLD_PRACTICE if fragment else OLD_SONG
    else:
        validator = PRACTICE if fragment else SONG
    error = next(validator.iter_errors(data), None)
    if error:
        raise ValueError(f"P0 {error.json_path}: {error.message}")
    view = data if fragment else data["practice"]
    rates = {format(Decimal(str(n)).normalize(), "f") for n in view["rates"]}
    routes = index(view["routes"], "/routes")
    choices = {}
    for i, route in enumerate(view["routes"]):
        path = f"/routes/{i}"
        check_rows(route["phrases"], path + "/phrases", view, rates)
        options = choices[route["id"]] = {}
        blocks = route.get("choices", [])
        index(blocks, path + "/choices")
        for j, block in enumerate(blocks):
            here = f"{path}/choices/{j}"
            ways = options[block["id"]] = index(block["options"], here + "/options")
            require(block["default"] in ways, "P5f", here + "/default", "unknown default")
            clocks(block["switch"], rates, here + "/switch")
            for k, way in enumerate(block["options"]):
                check_rows(way["phrases"], f"{here}/options/{k}/phrases", view, rates)
        for j, rule in enumerate(route.get("defaultFor", [])):
            check_picks(rule.get("picks", {}), options, f"{path}/defaultFor/{j}/picks", complete=False)
    for label, members in view.get("abbreviations", {}).items():
        require(set(members) <= routes.keys(), "P12c", "/abbreviations/" + label, "unknown member")
    if "beats" in view:
        check_beats(view["beats"], rates, "/beats")
    for field in ("metronome", "recall"):
        seen = set()
        for i, item in enumerate(view.get(field, [])):
            path = f"/{field}/{i}"
            key = (item["route"], tuple(sorted(item["picks"].items())))
            require(key not in seen, "P5a", path, "duplicate route and picks")
            seen.add(key)
            if field == "metronome":
                require(item["route"] in routes, "P5b", path + "/route", "unknown route")
                check_picks(item["picks"], choices[item["route"]], path + "/picks", complete=True)
                check_beats(item["beats"], rates, path + "/beats")
    for i, deck in enumerate(view.get("recall", [])):
        check_deck(deck, f"/recall/{i}", routes, choices, rates)
    languages = check_timeline(view, routes, rates, data.get("tracks", []))
    check_sequences(view, routes, choices, rates)
    if not fragment:
        check_tracks(data, routes, rates)
        require(set(data["languages"]) <= languages, "P12d", "/languages", "unsung language")
    check_relations(view, None if fragment else data["tracks"], require)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--fragment", action="store_true", help="read the practice object alone")
    parser.add_argument("files", nargs="+", type=Path)
    args = parser.parse_args()
    for filename in args.files:
        try:
            check(load(filename), fragment=args.fragment)
        except (OSError, ValueError) as error:
            parser.exit(1, f"{filename}: {error}\n")
        print(f"{filename}: OK")

"""Read printed quarter positions and explicit singing assignments. No playback clock."""

from collections import Counter, defaultdict
from copy import deepcopy
from fractions import Fraction
from hashlib import sha256
from itertools import accumulate, groupby
import bisect
import re

import score_expansion

NAME_FIELDS = {"label", "section", "assignment"}


def require(ok, why):
    if not ok:
        raise ValueError(why)


def select(obj, fields):
    return {k: v for k, v in obj.items() if k in fields}


WORD_FIELDS = {"syllables", "reading", "sourceCounts", "written", "pitchOptional", "extend", "groupStart"}
PHRASE_FIELDS = {
    "id",
    "tick",
    "words",
    "performer",
    "scoreEnding",
    "meaning",
    "annotation",
    "cue",
    "joinAfter",
    "entryMeasure",
    "endMeasure",
    "watchConductor",
    "countIn",
    "downbeats",
}


def count(word):
    n = word.get("syllables")
    require(type(n) is int and n > 0, "missing or invalid syllable count")
    return n


def words(row):
    for phrase in row["phrases"]:
        require(set(phrase) <= PHRASE_FIELDS, "unclassified phrase field")
        yield from phrase["words"]


def checked(spans):
    previous = None
    for span in spans:
        require(set(span) == {"syllables", "vocalise"}, "invalid text kind")
        kind = span["vocalise"]
        require(type(kind) is bool and kind != previous, "missing or repeated text kind")
        previous = kind
        yield count(span), kind


def restore_words(row, spans):
    stream = checked(spans)
    left = 0
    for word in words(row):
        require(set(word) <= WORD_FIELDS, "unclassified word field or duplicated vocalise decision")
        if not left:
            left, kind = next(stream, (0, None))
        n = count(word)
        require(n <= left, "word mixes two text kinds or extends past the source")
        word["vocalise"] = kind
        left -= n
    require(not left and next(stream, None) is None, "unused source syllables")


def classify(sing, lines):
    """Read just the selected vocal lines without a rehearsal plan. Never guess from language."""
    result = {}
    for key, line in lines.items():
        row = sing["routes"].get(key, {})
        require("textKinds" in row, "text kind not supplied for this route")
        flags = result[key] = []
        expected = len(line["syllables"])
        for n, kind in checked(row["textKinds"]):
            require(n <= expected - len(flags), "text kind past end of line")
            flags.extend([kind] * n)
        require(len(flags) == expected, "text kind missing from line")
    return result


def positive(n):
    require(type(n) is int and n > 0, "expected positive count")
    return n


def fields(row, must, maybe=()):
    require(
        type(row) is dict and set(must) <= row.keys() <= set(must) | set(maybe),
        "missing, extra or duplicated information",
    )


def exact(value):
    if type(value) is int:
        return Fraction(positive(value))
    require(
        type(value) is str and re.fullmatch(r"[1-9][0-9]{0,11}/[1-9][0-9]{0,11}", value),
        "use a positive integer or fraction",
    )
    return Fraction(value)


class Bars:
    """One-based quarter-note positions. Never treat a printed number as an array index."""

    def __init__(self, numbers, resolution):
        self.labels = list(numbers)
        self.resolution = positive(resolution)
        self.positions = {}
        for index, label in enumerate(self.labels, 1):
            require(isinstance(label, str) and label, "missing measure number")
            self.positions.setdefault(label, []).append(index)

    @classmethod
    def read(cls, xml, score):
        require(sha256(xml).hexdigest() == score["scoreSha256"], "source changed")
        doc = score_expansion._document(xml)
        all_labels = [[m.get("number") for m in p.findall("measure")] for p in doc.findall("part")]
        require(all_labels and all(x == all_labels[0] for x in all_labels), "separate measure numbering")
        return cls(all_labels[0], score["ticksPerQuarter"])

    def printed(self, index):
        require(positive(index) <= len(self.labels), "source measure absent")
        label = self.labels[index - 1]
        if len(self.positions[label]) > 1 or label == "end":
            return dict(number=label, index=index)
        return label

    def resolve(self, number):
        if type(number) is dict:
            fields(number, {"number", "index"})
            i = positive(number["index"])
            require(i in self.positions.get(number["number"], []), "mismatched measure ID")
            return i
        require(type(number) is str, "use a printed number as text")
        matches = self.positions.get(number, [])
        require(len(matches) == 1, f"number {number!r}, possible indices {matches}")
        return matches[0]

    def expand(self, value):
        if value == "end":
            return value
        if type(value) is not list:
            return dict(measure=self.resolve(value))
        require(len(value) == 2, "expected number and quarter position")
        offset = (exact(value[1]) - 1) * self.resolution
        require(offset.denominator == 1 and offset >= 0, "unrepresentable position")
        return dict(measure=self.resolve(value[0]), at=int(offset))

    def transform(self, score, routes):
        convert = self.expand
        bar = self.resolve
        for span in score.get("order", []):
            for end in ("first", "last"):
                span[end] = bar(span[end])
        for row in [*score["vocalParts"].values(), *routes.values()]:
            for item in row.get("passages", []):
                for boundary in ("from", "until"):
                    item[boundary] = convert(item[boundary])
        for row in [*score.get("repeats", []), *score.get("choices", {}).values()]:
            for boundary in ("from", "until"):
                row[boundary] = convert(row[boundary])


# Contiguous groups avoid sorting away the order of decisions or of targets.
HEADER = {"about", "status", "basis", "question", "routes"}
TARGET = {"part", "staff", "layer", "visits"}


def address(w):
    return select(w, TARGET)


class Grid:
    def __init__(self, bars, played, lengths):
        self.bars = bars
        self.legacy_labels = self.legacy_marks = False
        self.direction_version = "thaulian.directions/v0.5"
        self.played = list(played)
        require(self.played and len(self.played) == len(lengths), "incomplete measure order")
        self.starts = list(accumulate(map(positive, lengths), initial=0))
        self.seen = defaultdict(list)
        self.visit = []
        for i, m in enumerate(self.played):
            bars.printed(m)
            self.seen[m].append(i)
            self.visit.append(len(self.seen[m]))

    def locate(self, t):
        require(type(t) is int and 0 <= t < self.starts[-1], "position outside the played score")
        return bisect.bisect_right(self.starts, t) - 1

    def read(self, addr):
        if addr == "end":
            return self.starts[-1]
        if type(addr) is list:
            require(len(addr) in (2, 3), "expected printed number, quarter position and optional visit")
            point = self.bars.expand(addr[:2])
            turn = positive(addr[2]) if len(addr) == 3 else None
        else:
            point = self.bars.expand(addr)
            turn = None
        indices = self.seen.get(point["measure"], [])
        require(
            indices and ((turn is None and len(indices) == 1) or turn in range(1, len(indices) + 1)),
            f"visit required or absent, possible measures in played order {[i + 1 for i in indices]}",
        )
        i = indices[(turn or 1) - 1]
        t = self.starts[i] + point.get("at", 0)
        require(t < self.starts[i + 1], "beat beyond this measure")
        return t

    def label(self, t):
        s = self.bars.labels[self.played[self.locate(t)] - 1]
        return int(s) if self.legacy_labels and s.isascii() and s.isdigit() and len(s) < 12 and str(int(s)) == s else s


def axis(x):
    return x["part"], x["staff"], x["layer"]


def place(x):
    return x["measure"], x["at"]


def printed(x):
    return (x["measure"], *axis(x), x["at"], x["visits"])


def visits(turns):
    require(
        type(turns) is list and turns and len({positive(i) for i in turns}) == len(turns),
        "specify each visit once",
    )
    return turns


def single(bars, code):
    p = bars.expand(code)
    require(type(p) is dict and "at" in p, "expected a written position")
    return p


class Index:
    """Order written onsets by the declared source layer. Chords are not a unique target."""

    def __init__(self, bars, parts):
        self.bars = bars
        raw = defaultdict(list)
        for p, rows in parts.items():
            for h in rows:
                if not h["grace"] and not h["stop"]:
                    raw[axis(h)].append(place(h))
        self.places = {}
        self.number = {}
        self.unique = {}
        for lane, coords in raw.items():
            counts = Counter(coords)
            self.places[lane] = sorted(counts)
            self.number[lane] = {p: i for i, p in enumerate(self.places[lane])}
            self.unique[lane] = {p for p, n in counts.items() if n == 1}

    def interval(self, lane, start, through):
        endpoints = tuple(place(single(self.bars, c)) for c in (start, through))
        require(
            lane in self.places and all(x in self.unique[lane] for x in endpoints),
            "range endpoints must identify a single written onset",
        )
        i, j = [self.number[lane][x] for x in endpoints]
        require(i <= j, "backward range")
        chosen = self.places[lane][i : j + 1]
        require(all(p in self.unique[lane] for p in chosen), "chord or ambiguous onset inside range")
        return [dict(measure=m, at=t) for m, t in chosen]


def read_spans(idx, declaration):
    fields(declaration, {"order", "lanes"})
    require(declaration["order"] in ("printed", "given") and declaration["lanes"], "unknown sequence")
    targets = []
    claimed = set()
    for r in declaration["lanes"]:
        fields(r, TARGET | {"points"})
        lane = axis(r)
        positive(r["staff"])
        positive(r["layer"])
        visits(r["visits"])
        require(r["points"], "empty source range")
        for item in r["points"]:
            if type(item) is dict:
                fields(item, {"from", "through"})
                points = idx.interval(lane, item["from"], item["through"])
            else:
                points = idx.interval(lane, item, item)
            for point in points:
                for turn in r["visits"]:
                    key = lane, place(point), turn
                    require(key not in claimed, "overlap in target range")
                    claimed.add(key)
                targets.append(dict(point, **address(r)))
    if declaration["order"] == "printed":
        targets.sort(key=printed)
    return targets


def ownership(w):
    return "-{part}-{measure}-{at}".format(**w)


def unpack_answers(idx, table):
    fields(table, {"idPrefix", "staff", "layer", "visits", "rules"})
    prefix = table["idPrefix"]
    require(type(prefix) is str and table["rules"], "missing rules")
    staff, layer = positive(table["staff"]), positive(table["layer"])
    selected = visits(table["visits"])
    result = []
    names = set()
    for h in table["rules"]:
        fields(h, {"about", "status", "basis", "answers"}, HEADER)
        require(h["about"] == "text" and h["answers"], "not a text rule")
        for d in h["answers"]:
            fields(d, {"places", "value"}, {"printed"})
            require(d["places"], "no targets")
            for x in d["places"]:
                require(
                    type(x) is list and len(x) in (3, 4), "part, bar, quarter and optional visits required"
                )
                w = dict(
                    single(idx.bars, x[1:3]),
                    part=x[0],
                    staff=staff,
                    layer=layer,
                    visits=selected if len(x) == 3 else visits(x[3]),
                )
                require(place(w) in idx.unique.get(axis(w), ()), "ambiguous or missing target")
                key = prefix + ownership(w)
                require(key not in names, "duplicate position or ID")
                names.add(key)
                result.append(dict(select(h, HEADER), id=key, where=[w], **select(d, {"printed", "value"})))
    result.sort(key=lambda d: printed(d["where"][0]))
    return result


DIMENSIONS = ("part", "staff", "layer", "visits")
ATTRS = HEADER


def align(text, phrases):
    """Resolve an explicitly chosen character-aligned lexicon, only if the entire reading is unique."""
    require(type(text) is str and text and type(phrases) is dict and phrases, "expected text and a lexicon")
    starts = defaultdict(list)
    for k, value in phrases.items():
        require(
            type(k) is str and k and type(value) is str and len(k) == len(value),
            "aligned readings require one output character per input character",
        )
        starts[k[0]].append(k)
    ways = [0] * (len(text) + 1)
    edges = [None] * (len(text) + 1)
    ways[0] = 1
    for i, char in enumerate(text):
        if not ways[i]:
            continue
        for k in starts[char]:
            if text.startswith(k, i):
                j = i + len(k)
                ways[j] = min(2, ways[j] + ways[i])
                edges[j] = (i, k)
    require(ways[-1] == 1, "no complete match or multiple complete segmentations")
    tokens = []
    index = len(text)
    while index:
        index, key = edges[index]
        tokens.append(phrases[key])
    return "".join(reversed(tokens))


def identifier(rules):
    result = {}
    for rule in rules:
        fields(rule, {"language", "notation", "phrases"})
        lang = rule["language"]
        require(
            type(lang) is str and lang and lang not in result, "missing or duplicate dictionary language"
        )
        require(rule["notation"] in ("kana", "aligned"), "unrecognized dictionary alignment")
        result[lang] = rule["phrases"]
    return result


def table(xml, book, profiles, routes, extra):
    # First resolve the musical syllables without the dictionary. This cannot use a lesson.
    dictionaries = identifier(profiles)
    if not dictionaries:
        return {}
    require(not book.get("choices"), "dictionary scope needs an explicit branch for this choice")
    expanded, _, sources, _ = score_expansion.derive(xml, book, locate_instruments=True, instrument_scores=extra)
    lines = expanded["vocalLines"]
    flags = classify({"routes": routes}, lines)
    result = defaultdict(list)
    for route, line in lines.items():
        note = 0
        tagged = zip(line["syllables"], flags[route], strict=True)
        for (language, vocalise), segment in groupby(tagged, lambda item: (item[0]["lang"], item[1])):
            syllables = [x[0] for x in segment]
            if vocalise or language not in dictionaries:
                note += sum(s["notes"] for s in syllables)
                continue
            letters = "".join(s["text"] for s in syllables)
            reading = align(letters, dictionaries[language])
            offset = 0
            for s in syllables:
                require("reading" not in s, "dictionary conflicts with existing explicit reading")
                head = sources[route][note][0]
                target = select(head, {"part", "staff", "layer", "measure", "at"})
                target["visits"] = [head["visit"]]
                stop = offset + len(s["text"])
                result[language, route, reading[offset:stop]].append(target)
                offset = stop
                note += s["notes"]
        require(note == len(line["notes"]), "incomplete note binding")
    require(set(dictionaries) == {lang for lang, route, value in result}, "unused dictionary")
    return dict(result)


def rebuild(idx, blocks, tables, *, skip_lookup=False):
    bars = idx.bars
    decisions = []
    consumed = set()
    ids = set()
    for h in blocks:
        if "textAt" in h or "onsets" in h:
            decisions.extend(explicit_set(idx, h))
            continue
        lookup = "dictionary" in h
        fields(
            h,
            {"basis", "about", "status", "entries", "dictionary" if lookup else "on"},
            ATTRS | (set() if lookup else {"columns"}),
        )
        require(h["entries"], "empty decision group")
        if lookup:
            require(
                h["about"] == "reading"
                and h["basis"] == "editor"
                and h["status"] == "confirmed"
                and len(h.get("routes", [])) == 1,
                "invalid dictionary scope",
            )
            if skip_lookup:
                continue
        else:
            fields(h["on"], set(), DIMENSIONS)
            columns = [k for k in DIMENSIONS if k not in h["on"]]
            require(
                h.get("columns", ["number", "quarter"]) == ["number", "quarter"] + columns,
                "target columns do not account for the source dimensions",
            )
        for row in h["entries"]:
            require(row["id"] not in ids, "duplicate decision id")
            ids.add(row["id"])
            decision = dict(select(h, ATTRS), **select(row, {"id", "printed", "value"}))
            if lookup:
                fields(row, {"id", "value"})
                key = (h["dictionary"], h["routes"][0], row["value"])
                require(key in tables and key not in consumed, "missing or duplicate reading id")
                consumed.add(key)
                decision["where"] = deepcopy(tables[key])
            else:
                fields(row, {"id", "at" if "at" in row else "points"}, {"printed", "value", "continues"})
                coords = [row["at"]] if "at" in row else row["points"]
                require(coords, "empty targets")
                points = decision["where"] = []
                for pos in coords:
                    require(
                        type(pos) is list and len(pos) == 2 + len(columns), "incomplete or surplus position"
                    )
                    target = bars.expand(pos[:2])
                    target.update(h["on"])
                    target.update(dict(zip(columns, pos[2:], strict=True)))
                    points.append(target)
                if "continues" in row:
                    src = row["continues"].copy()
                    require(
                        "start" in src and not {"measure", "at"} & src.keys(), "invalid borrowed syllable"
                    )
                    decision["continues"] = dict(bars.expand(src.pop("start")), **src)
            decisions.append(decision)
    require(consumed == tables.keys(), "undeclared dictionary entries")
    return decisions


def replace(items, overrides, bars):
    """An explicit, narrower exception to a single prior reading. Never use last-writer wins."""
    pending = deepcopy(items)
    known = {d["id"]: d for d in pending}
    require(len(known) == len(items), "duplicate decision")
    taken = set(known)
    extra = []
    for item in overrides:
        fields(item, {"id", "replaces", "basis", "status", "value", "on", "at"})
        fields(item["on"], {"visits"}, TARGET)
        require(item["id"] not in taken and item["replaces"] in known, "ambiguous replacement")
        taken.add(item["id"])
        earlier = known[item["replaces"]]
        require(
            earlier["about"] == "reading"
            and earlier["status"] == "confirmed"
            and item["status"] == "confirmed",
            "need a resolved reading and a confirmed exception",
        )
        require(
            item["basis"] == "directive" or (item["basis"] == "editor" and earlier["basis"] == "editor"),
            "weaker basis cannot supersede an instruction",
        )
        require(type(item["value"]) is str and item["value"].strip(), "missing replacement")
        target = dict(item["on"], **bars.expand(item["at"]))
        visits = target["visits"]
        require(
            type(visits) is list and visits and len({positive(n) for n in visits}) == len(visits),
            "name every applicable visit once",
        )
        match = {k: v for k, v in target.items() if k != "visits"}
        require("at" in match, "need one printed number and a beat")
        found = [
            w
            for w in earlier["where"]
            if all(type(w[k]) is type(v) and w[k] == v for k, v in match.items())
            and isinstance(w["visits"], list)
            and set(visits) <= set(w["visits"])
        ]
        if len(found) != 1:
            options = [select(w, TARGET) for w in found]
            raise ValueError(f"missing, already superseded, or ambiguous head. Candidates {options}")
        old = found[0]
        target = dict(old, visits=visits)
        old["visits"] = [v for v in old["visits"] if v not in visits]
        if not old["visits"]:
            earlier["where"].remove(old)
        override = dict(
            select(earlier, {"about", "routes"}),
            where=[target],
            **select(item, {"id", "value", "basis", "status"}),
        )
        extra.append(override)
    return [d for d in pending if d["where"]] + extra


def explicit_set(idx, record):
    if "textAt" in record:
        fields(record, {"textAt"})
        return unpack_answers(idx, record["textAt"])
    fields(record, {"onsets"})
    require(record["onsets"], "empty declaration")
    claims = []
    for item in deepcopy(record["onsets"]):
        fields(item, {"id", "about", "status", "basis", "order", "lanes"}, HEADER | {"value"})
        require(item["about"] == "lang", "wrong instruction type")
        group = dict(order=item.pop("order"), lanes=item.pop("lanes"))
        claims.append(dict(item, where=read_spans(idx, group)))
    return claims


def instructions(source):
    for item in source:
        if "sequence" not in item:
            yield item
            continue
        fields(item, {"sequence"})
        h = deepcopy(item["sequence"])
        fields(h, {"prefix", "first", "values", "dictionary", "about", "basis", "status", "routes"}, HEADER)
        prefix, start, values = h.pop("prefix"), positive(h.pop("first")), h.pop("values")
        require(type(prefix) is str and type(values) is list and values, "invalid dictionary ID sequence")
        h["entries"] = [dict(id=prefix + str(i), value=v) for i, v in enumerate(values, start)]
        yield h


def expand_score(xml, singing, extra):
    """Expand the declarations once. Read a separate word table only if requested."""
    fields(
        singing,
        {"score", "routes"},
        {"directions", "staffInstructions", "fromScore", "dictionaries", "overrides"},
    )
    score = deepcopy(singing["score"])
    fields(
        score,
        {"scoreSha256", "ticksPerQuarter", "language", "vocalParts"},
        {"repeats", "instruments", "instrumentScores", "choices", "order", "orderBasis", "instructions"},
    )
    bars = Bars.read(xml, score)
    routes = singing["routes"]
    require(isinstance(routes, dict) and routes, "Expected singing routes")
    roster = score["routes"] = {}
    for key, item in routes.items():
        require("textKinds" in item, "Supply the text kinds for every route")
        fields(item, {"textKinds", "basis"}, {"name", "vocalPart", "passages", "question", "rest"})
        if "name" in item:
            fields(item["name"], {"label"}, NAME_FIELDS)
        roster[key] = deepcopy({k: v for k, v in item.items() if k not in ("name", "textKinds")})
    bars.transform(score, roster)
    src = score_expansion.read_score(xml, bars.resolution)
    ids = [i for i, _ in score_expansion.main_order(src, score)]
    grid = Grid(bars, ids, [src["shape"][i - 1]["ticks"] for i in ids])
    grid.written_ticks = [row["ticks"] for row in src["shape"]]
    index = Index(bars, src["parts"])
    profiles = singing.get("dictionaries")
    overrides = singing.get("overrides")
    if "instructions" in score:
        blocks = list(instructions(score.pop("instructions")))
        lookups = {}
        if profiles:
            first = dict(score, decisions=rebuild(index, blocks, {}, skip_lookup=True))
            if not first["decisions"]:
                del first["decisions"]
            lookups = table(xml, first, profiles, routes, extra)
        decisions = rebuild(index, blocks, lookups)
        if overrides:
            decisions = replace(decisions, overrides, bars)
        if decisions:
            score["decisions"] = decisions
        else:
            raise ValueError("Empty list of score decisions")
    else:
        require(not (profiles or overrides), "No decisions to override")
    return score, grid

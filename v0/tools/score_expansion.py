"""Internal selection and score expansion for authoring."""
import hashlib
import re
from bisect import bisect_right
import xml.etree.ElementTree as ET
from collections import defaultdict
from fractions import Fraction
from pathlib import Path
from typing import NamedTuple
from xml.parsers import expat

from jsonschema import Draft202012Validator
from vocal_assignments import Unresolved, assignments, check_places, choose, collect, fail, place
from lyric_underlay import (WordSources, applies, last_word, read_decisions, position, report_position, sing,
                            word_for, word_starts)
from score_traversal import (MEASURE_LIMIT, align, check_sources, main_order,
                           play_order)
from validate import load, parse, validate

schema = load(Path(__file__).resolve().parents[1] / "schemas" / "authoring.schema.json")
Draft202012Validator.check_schema(schema)
# Internal expanded scores are also read from the v0.4 adapter.
rank = schema["$defs"]["noteSelector"]["properties"]
rank["chord"] = {"oneOf": [rank["chord"], {"enum": ["highest", "lowest"]}]}
validator = Draft202012Validator(schema).evolve(schema=schema["$defs"]["expandedScore"])
STEPS = dict(C=0, D=2, E=4, F=5, G=7, A=9, B=11)
MARKS = {"staccato": "staccato", "scoop": "scoop"}
# Structure and layout. Everything else that is not read gets reported.
QUIET = {"print", "sound", "key", "time", "clef", "staves", "divisions", "transpose", "tied",
         "staff-details", "beam", "stem", "accidental", "type", "dot", "time-modification", "extend", "tuplet"}
# Children of a note that are read, or that only say how it looks.
NOTE = {"pitch", "duration", "voice", "staff", "chord", "grace", "tie", "lyric", "notations", "instrument"}
# Attributes of a note that change how it sounds, or whether it is there at all.
PLAYED = {"dynamics", "end-dynamics", "attack", "release", "pizzicato", "time-only"}
JUMPS = {"segno", "dalsegno", "dacapo", "tocoda", "coda", "fine"}
XML_LIMIT = 32 * 1024**2
NOTE_LIMIT = 50000


def whole(value):
    """JSON may spell an integer as 2.0. The schema has already refused real fractions."""
    if isinstance(value, dict):
        return {k: whole(v) for k, v in value.items()}
    if isinstance(value, list):
        return [whole(v) for v in value]
    return int(value) if isinstance(value, float) else value


# ---- printed score -----------------------------------------------------------

def _document(data):
    """Bound the tree before allocating it, including for UTF-16 and files received in a package."""
    if len(data) > XML_LIMIT:
        raise ValueError("score.musicxml too large")
    parser = expat.ParserCreate()
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    elements = notes = 0

    def doctype(name, system, public, internal):
        # Exporters commonly name the MusicXML DTD. Never load it or allow local declarations.
        if internal:
            raise ValueError("internal DTD subsets and entity declarations are not accepted")

    def element(name, attrs):
        nonlocal elements, notes
        elements += 1
        notes += name == "note"
        if elements > 500000 or notes > NOTE_LIMIT:
            raise ValueError("score exceeds the element or note limit")

    parser.StartDoctypeDeclHandler = doctype
    parser.StartElementHandler = element
    try:
        parser.Parse(data, True)
        return ET.fromstring(data)
    except (expat.ExpatError, ET.ParseError, LookupError) as exc:
        raise ValueError(f"unreadable MusicXML: {exc}") from exc


def read_score(data, tpq):
    """Read heads in the expanded score's own ticks. Exporters are free to change divisions."""
    root = _document(data)
    if root.tag != "score-partwise":
        raise ValueError("expected an uncompressed score-partwise document")
    skipped = defaultdict(set)
    boundaries, rest_words = [], []
    parts, shapes, present, overlaps = {}, {}, {}, {}
    for part in root.findall("part"):
        name = part.get("id")
        if not name:
            raise ValueError("a part needs an id")
        if name in parts:
            raise ValueError(f"two parts are called {name}")
        try:
            parts[name], shapes[name] = read_part(part, tpq, skipped, present, overlaps, boundaries, rest_words)
        except (ArithmeticError, KeyError, TypeError) as exc:
            raise ValueError(f"invalid MusicXML in part {name}: {exc}") from exc
    if not parts:
        raise ValueError("the score has no parts")
    first, *others = shapes
    for other in others:
        if len(shapes[other]) != len(shapes[first]):
            raise ValueError(f"part {first} has {len(shapes[first])} measures, {other} has {len(shapes[other])}")
        for index, (a, b) in enumerate(zip(shapes[first], shapes[other]), 1):
            if a["ticks"] != b["ticks"]:
                raise ValueError(f"measure {index} has {a['ticks']} ticks in part {first}, {b['ticks']} in {other}")
    # Repeats may be written in one part only. Parts that do write them have to agree.
    agreed = all(len({signs for shape in shapes.values()
                      if any(signs := tuple(tuple(row[k] or ()) if k == "ending" else row[k]
                                            for row in shape for k in keys))}) <= 1
                 for keys in (("forward", "backward"), ("ending",)))
    names = {}
    for p in root.findall("part-list/score-part"):
        if not p.get("id") or p.get("id") in names:
            raise ValueError("missing or repeated score-part id")
        names[p.get("id")] = p.findtext("part-name") or ""
    shape = [dict(row) for row in next(iter(shapes.values()))]
    for other in shapes.values():      # repeats may be written in only one part
        for row, more in zip(shape, other):
            for key in ("forward", "backward", "jump"):
                row[key] = row[key] or more[key]
            row["ending"] = row["ending"] or more["ending"]
    return dict(tpq=tpq, agreed=agreed, parts=parts, names=names, shape=shape, skipped=skipped,
                present=present, overlaps=overlaps, restWords=rest_words, pauseAndBreathMarks=[
                    boundary_location(h, mark) for h, mark in boundaries])


def decimal(raw, field, where):
    """Accept bounded MusicXML decimals, never exponents or expressions understood by Fraction."""
    text = raw.strip() if raw is not None else ""
    if len(text) > 64 or not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", text):
        fail(where, f"expected a decimal of at most 64 characters for {field}")
    return Fraction(text)


def read_part(part, tpq, skipped, present, overlaps, boundaries, rest_words):
    heads, rests, shape = [], [], []
    divisions = shift = 0
    ending = None
    for index, measure in enumerate(part.findall("measure"), 1):
        where = f"{part.get('id')} measure {index}"
        now = top = onset = note = 0
        chord_span = None
        begun = closed = False
        row = dict(label=measure.get("number"), forward=False, backward=0, jump=False, ending=None)

        def ticks(node):
            if not divisions or not node.findtext("duration"):
                fail(where, "a duration is missing, or comes before the divisions")
            value = decimal(node.findtext("duration"), "duration", where) / divisions * tpq
            if value <= 0:
                fail(where, "duration must be positive")
            if value.denominator != 1:
                fail(where, "a note does not fit the expanded score's ticksPerQuarter")
            return int(value)

        for node in measure:
            if node.tag == "attributes":
                if node.find("divisions") is not None:
                    divisions = decimal(node.findtext("divisions"), "divisions", where)
                if divisions <= 0:
                    fail(where, "divisions must be positive")
                for kind in node:
                    if kind.tag not in QUIET:
                        skipped[kind.tag].add(index)
                if len(node.findall("transpose")) > 1:
                    fail(where, "multiple transpositions in one attributes element are not supported")
                if (t := node.find("transpose")) is not None:
                    if t.get("number") or t.find("double") is not None:
                        fail(where, "transposing one staff apart, or doubling an octave, is not supported")
                    move = decimal(t.findtext("chromatic"), "chromatic", where)
                    move += 12 * decimal(t.findtext("octave-change", "0"), "octave-change", where)
                    if move.denominator != 1:
                        fail(where, "transposing between semitones is not supported")
                    shift = int(move)
            elif node.tag == "backup":
                chord_span = None
                now -= ticks(node)
                if now < 0:
                    fail(where, "backup before the barline")
            elif node.tag == "forward":
                chord_span = None
                now += ticks(node)
            elif node.tag == "note":
                note += 1
                begun = True
                if closed:
                    fail(where, "a repeat sign or ending is not at the edge of the measure, split the measure")
                chord, grace = node.find("chord") is not None, node.find("grace") is not None
                size = 0 if grace else ticks(node)
                for sign in unread_signs(node):
                    skipped[sign].add(index)
                if chord:
                    if chord_span is None:
                        fail(where, "chord without a starting note")
                    if size > chord_span:
                        fail(where, "chord tone outlasts its starting note")
                else:
                    chord_span = None if node.find("rest") is not None else size
                    onset, now = now, now + size
                position = dict(part=part.get("id"), measure=index, note=note, at=onset, ticks=size)
                pitch = node.find("pitch")
                if (pitch is not None and node.find("cue") is None) or node.find("rest") is not None:
                    staff = node.findtext("staff", "1").strip()
                    if not re.fullmatch(r"\+?[0-9]{1,64}", staff) or int(staff) < 1:
                        fail(f"{where} note {note}", "expected a positive staff number")
                    position.update(xmlVoice=node.findtext("voice"), printedStaff=int(staff), grace=grace)
                    if pitch is None:
                        rests.append(position)
                        if node.find("lyric/text") is not None and size:
                            rest_words.append((position, node))
                    else:
                        heads.append(read_head(node, pitch, shift, position))
                else:
                    skipped["cue or unpitched note"].add(index)
                read_signs(node, position, skipped, boundaries)
            elif node.tag == "barline":
                turns_back = [r.get("direction") == "backward" for r in node.findall("repeat")]
                turns_back += [e.get("type") != "start" for e in node.findall("ending")]
                side = node.get("location", "right")
                if turns_back and (side == "middle" or side == "left" and begun):
                    fail(where, "a repeat sign or ending is not at the edge of the measure, split the measure")
                if any(back != (side == "right") for back in turns_back):
                    fail(where, f"a repeat sign or ending is on the wrong side, at the {side} barline")
                closed = closed or bool(turns_back) and side == "right"
                if (r := node.find("repeat")) is not None:
                    if r.get("direction") == "forward":
                        row["forward"] = True
                    else:
                        row["backward"] = int(r.get("times") or 2)
                        if row["backward"] < 1:
                            fail(where, "a repeat cannot be played less than once")
                if (e := node.find("ending")) is not None and e.get("type") == "start":
                    ending = [int(n) for n in e.get("number", "").replace(",", " ").split()] or [0]   # unknown
                row["ending"] = ending
                if e is not None and e.get("type") != "start":
                    ending = None
                row["jump"] = row["jump"] or bool(JUMPS & node.attrib.keys())
                for kind in node:
                    if kind.tag not in ("bar-style", "repeat", "ending"):
                        row["jump"] = row["jump"] or kind.tag in JUMPS
                        skipped[kind.tag].add(index)
            elif node.tag == "direction":
                for kind in node.findall("direction-type/*"):
                    if kind.tag in JUMPS:
                        row["jump"] = True
                    skipped[kind.tag].add(index)
            elif node.tag not in QUIET:
                skipped[node.tag].add(index)
            if node.tag in ("sound", "direction"):
                for sound in [node, *node.iter("sound")]:
                    row["jump"] = row["jump"] or bool(JUMPS & sound.attrib.keys())
                    if sound.tag == "sound":
                        for name in [*sound.attrib, *(kind.tag for kind in sound)]:
                            skipped[f"sound {name}"].add(index)
            # Later voices can finish earlier. A backup never shortens the measure.
            top = max(top, now)
        row["ending"] = row["ending"] or ending
        row["ticks"] = top
        shape.append(row)
    # A cross-staff rest must not change the home staff established by a note.
    all_events = heads + rests
    number_layers(all_events)
    # A forward only moves the cursor. Never use it to infer an unprinted rest.
    ends = defaultdict(lambda: [0, 0])
    for h in sorted(all_events, key=lambda item: item["at"]):
        if h["ticks"]:
            key = h["part"], h["measure"], h["staff"], h["layer"]
            spans = present.setdefault(key, [])
            a, b = h["at"], h["at"] + h["ticks"]
            # Detect contradictory occupancy only where the selector will be used.
            # Multiple chord heads in a single layer can legitimately coincide.
            kind = int("pitch" in h)
            other = ends[key][1 - kind]
            if a < other:
                overlaps.setdefault(key, []).append((a, min(b, other)))
            ends[key][kind] = max(b, ends[key][kind])
            if spans and a <= spans[-1][1]:
                spans[-1] = (spans[-1][0], max(b, spans[-1][1]))
            else:
                spans.append((a, b))
    return heads, shape


def number_layers(heads):
    """Give each MusicXML voice an ordinal on its home staff. Exporters may renumber voices."""
    home = {}
    for h in heads:
        home.setdefault(h["xmlVoice"] or "1", h["printedStaff"])
    ranks = defaultdict(int)
    names = {}
    for voice in sorted(home, key=lambda v: (len(v), v)):
        ranks[home[voice]] += 1
        names[voice] = home[voice], ranks[home[voice]]
    for h in heads:
        staff, rank = names[h["xmlVoice"] or "1"]
        if h["printedStaff"] != staff:
            h["crossStaff"] = h["printedStaff"]
        h.update(staff=staff, layer=rank)


def unread_signs(node):
    """Name every sign on one note or rest that the outputs leave out."""
    for kind in node:
        if kind.tag not in NOTE | QUIET | {"rest", "cue", "unpitched"} and (kind.text or "").strip() != "normal":
            yield kind.tag
    yield from (f"note {name}" for name in sorted(PLAYED & node.attrib.keys()))
    if node.find("pitch") is not None and node.get("print-object") == "no":
        yield "hidden note"
    heard = {t.get("type") for t in node.findall("tie")}
    for tied in node.findall("notations/tied"):      # a drawn tie says nothing new next to a played one
        if tied.get("type") not in heard | {"continue"}:
            yield f"tied {tied.get('type')}"
    if node.find("pitch") is None:
        yield from {"lyric without a pitch" for _ in node.iter("lyric")}
    for group in node.findall("notations"):
        for kind in group:
            if kind.tag not in QUIET | {"articulations", "ornaments", "technical"}:
                yield kind.tag


def other_description(mark):
    """Use plain text. A label that happens to say 'staccato' is not a staccato mark."""
    name = mark.tag
    if mark.tag in ("other-ornament", "other-technical", "other-articulation") and "smufl" in mark.attrib:
        name += f"[{mark.get('smufl')}]"
    if mark.tag == "tremolo":
        name += " " + mark.get("type", "single")
    if mark.tag in ("mordent", "inverted-mordent") and mark.get("long") == "yes":
        name += " long"
    if mark.tag == "strong-accent" and "type" in mark.attrib:
        name += " " + mark.get("type")
    return name + " " + mark.text if mark.text else name


def written_signs(node, where):
    """Use 1-based positions within the note's notations, not a label as proof."""
    for i, notation in enumerate(node.findall("notations"), 1):
        for j, group in enumerate(notation, 1):
            if group.tag not in ("articulations", "ornaments", "technical"):
                if group.tag not in QUIET:
                    yield "notations", group, [i, j], ()
                continue
            # An ornament owns all immediately following accidental marks.
            k = 0
            while k < len(group):
                mark = group[k]
                k += 1
                path = [i, j, k]
                if group.tag == "ornaments":
                    if mark.tag == "accidental-mark":
                        fail(where, "accidental-mark without an ornament")
                    while k < len(group) and group[k].tag == "accidental-mark":
                        k += 1
                yield group.tag, mark, path, group[path[-1]:k]


def label(category, mark, accidentals):
    if category == "technical":
        return "technical/" + other_description(mark)
    name = other_description(mark)
    for accidental in accidentals:
        name += " accidental-mark"
        if "placement" in accidental.attrib:
            name += " " + accidental.get("placement")
        name += " " + (accidental.text or "")
    return name


def read_signs(node, head, skipped, boundaries):
    """Read signs once, before selecting, tying and repeating written heads."""
    where = f"{head['part']} measure {head['measure']} note {head['note']}"
    for category, mark, path, accidentals in written_signs(node, where):
        articulation = category == "articulations"
        if articulation and mark.tag in ("caesura", "breath-mark", "other-articulation") and len(mark):
            fail(where, f"unexpected child in {mark.tag}")
        boundary = mark.tag in ("caesura", "breath-mark")
        if boundary:
            if not articulation:
                fail(where, f"{mark.tag} needs articulations")
            # Preserve the original shape once. The selectable name is stable
            # across shapes and addresses the preceding head on each visit.
            boundaries.append((head, mark))
        kind = f"tremolo {mark.get('type', 'single')}" if mark.tag == "tremolo" else mark.tag
        if "pitch" not in head or head["grace"]:
            skipped[kind].add(head["measure"])
            continue
        address = dict(category=category, mark=mark.tag, path=path)
        head.setdefault("writtenSigns", []).append(address)
        if category == "notations":
            if mark.tag in ("slide", "glissando"):
                address.update(endpoint=mark.get("type"), number=mark.get("number", "1"))
                if address["endpoint"] not in ("start", "stop"):
                    fail(where, f"{mark.tag} needs a start or stop")
                if address["endpoint"] == "start":
                    name = mark.tag + " start"
                    address["other"] = name
                    head["marks"].append({"other": name})
            continue  # no interpretation of an interval from a single endpoint
        head.setdefault("signKinds", set()).add(kind)
        if articulation and mark.tag == "falloff":
            head["fall"] = True
        elif articulation and mark.tag in MARKS:
            head["marks"].append(MARKS[mark.tag])
        else:
            description = mark.tag if boundary else label(category, mark, accidentals)
            address["other"] = description
            head["marks"].append({"other": description})


def source_marks(events):
    for route, entries in events.items():
        active = {}
        for event in entries:
            h = event.selected_head
            at = event.at
            signs = [dict(sign, route=route, note=h["note"], expandedAt=at, **position(h, event.visit))
                     for sign in h.get("writtenSigns", ())]
            # A new interval can start on the last head of an earlier one.
            for mark in sorted(signs, key=lambda x: x.get("endpoint") == "start"):
                if "endpoint" not in mark:
                    continue
                key = h["part"], mark["mark"], mark["number"]
                if mark["endpoint"] == "start":
                    active[key] = mark if key not in active else None
                elif (first := active.pop(key, None)) and first["expandedAt"] < at:
                    first["until"] = at
                    mark["from"] = first["expandedAt"]
            yield from signs


def rest_text(node, turn):
    """Select a rest lyric as for a note. A conflict has no safe spelling."""
    words = {}
    for lyric in node.findall("lyric"):
        only = lyric.get("time-only")
        if only and not applies(only, turn):
            continue
        texts = lyric.findall("text")
        if not texts:
            continue
        number = lyric.get("number") or "1"
        if number in words:
            return None
        words[number] = dict(only=only, text=texts[0].text if len(texts) == 1 else None)
    if not words:
        return ""  # no text on this pass
    word = word_for(dict(lyrics_by_number=words), turn)
    return word["text"] if word else None


def source_rest_lyrics(score, events):
    """Report the written rest at an exact release, including across a barline."""
    if not score["restWords"]:
        return
    rests = defaultdict(list)
    for h, node in score["restWords"]:
        layer = h["part"], h["staff"], h["layer"]
        rests[h["measure"], h["at"], layer].append((h, node))
    for route, entries in sorted(events.items()):
        for event in entries:
            end = event.at + event.selected_head["ticks"]
            i = bisect_right(score["starts"], end) - 1
            measure, turn = score["order"][i]
            at = end - score["starts"][i]
            for layer in dict.fromkeys(event.source_layers):
                for h, node in rests.get((measure, at, layer), ()):
                    text = rest_text(node, turn)
                    if text != "":
                        yield dict(route=route, expandedAt=end, measure=measure, visit=score["measures"][i]["visit"],
                                   part=h["part"], staff=h["staff"], layer=h["layer"],
                                   note=h["note"], at=at, text=text)


def boundary_location(head, mark):
    """Use the source note's onset. Only numbered notes and rests have a layer."""
    fields = ("part", "measure", "note", "at", "ticks", "staff", "layer", "crossStaff")
    item = {k: head[k] for k in fields if k in head}
    item["kind"] = mark.tag
    if mark.text:
        item["shape"] = mark.text
    return item


def read_ties(node, head, where):
    """Keep the two ends separate. A middle note can arrive and leave on different turns."""
    head.update(start=False, stop=False)
    for tie in node.findall("tie"):
        end = tie.get("type")
        if end not in ("start", "stop"):
            fail(where, "expected tie type start or stop")
        key = end + "Times"
        raw = tie.get("time-only")
        if head[end] and (raw is None or key not in head):
            fail(where, f"repeated tie {end} requires time-only on each mark")
        if raw is not None:
            head[key] = head.get(key, 0) | tie_times(raw, where)
        head[end] = True


def tie_times(raw, where):
    """A bit per turn. Bound the list and each number before converting or shifting."""
    error = "expected tie time-only to list increasing positive turns within the measure limit"
    if raw.count(",") >= MEASURE_LIMIT:
        fail(where, error)
    mask = last = 0
    for field in raw.strip(" \t\r\n").split(","):
        number = field.lstrip(" \t\r\n")
        if len(number) > len(str(MEASURE_LIMIT)) or not re.fullmatch("[1-9][0-9]*", number):
            fail(where, error)
        if not last < int(number) <= MEASURE_LIMIT:
            fail(where, error)
        last = int(number)
        mask |= 1 << (last - 1)
    return mask


def read_head(node, pitch, shift, head):
    where = f"{head['part']} measure {head['measure']} note {head['note']}"
    alter = decimal(pitch.findtext("alter", "0"), "alter", where)
    if alter.denominator != 1:
        fail(place(head | {"pitch": pitch.findtext("step")}), "pitches between semitones are not supported")
    octave, step = pitch.findtext("octave"), pitch.findtext("step")
    if step not in STEPS or not re.fullmatch(r"[+-]?[0-9]{1,64}", (octave or "").strip()):
        fail(where, "invalid pitch step or octave")
    head["pitch"] = 12 * (int(octave) + 1) + STEPS[step] + int(alter) + shift
    if not 0 <= head["pitch"] <= 127:
        fail(place(head), "pitches outside MIDI 0-127 are not supported")
    read_ties(node, head, where)
    head.update(marks=[], fall=False, lyrics_by_number={})
    head["extends"] = {}
    for lyric in node.findall("lyric"):
        number = lyric.get("number") or "1"
        if (mark := lyric.find("extend")) is not None:
            if number in head["extends"]:
                fail(place(head), f"two lyric extensions numbered {number}")
            head["extends"][number] = mark.get("type", "unspecified"), lyric.get("time-only")
        texts = [t.text or "" for t in lyric.findall("text")]
        if not texts:
            continue
        key = lyric.get("number") or "1"
        if key in head["lyrics_by_number"]:
            fail(place(head), f"two lyrics numbered {key}")
        text = lyric.find("text")
        head["lyrics_by_number"][key] = dict(
            text="‿".join(texts), several=len(texts) > 1, only=lyric.get("time-only"),
            number=number, extension=mark is not None,
            carried=mark is not None or lyric.findtext("syllabic") in ("begin", "middle"),
            lang=text.get("{http://www.w3.org/XML/1998/namespace}lang"))
    return head


# ---- order of performance ----------------------------------------------------

def instrument_notes(heads, ties, locate):
    """Match individual heads of one part by sounding pitch and exact tick."""

    def origin(entry):
        head, visit, _, _ = entry
        return {k: head[k] for k in ("part", "measure", "staff", "layer", "at", "pitch", "note")} | {"visit": visit}

    def match(before, after, *, across=False):
        if len(before) != 1 or len(after) != 1:
            return False
        a, b = before[0], after[0]
        if a[0]["grace"] and a[3] >= b[3]:
            return False
        ties.hold(a[0], a[1], "start")
        ties.hold(b[0], b[1], "stop")
        if across:
            ties.review["crossLayerInstrumentTies"].append(dict(start=origin(a), stop=origin(b)))
        return True

    result = []
    links = defaultdict(lambda: defaultdict(lambda: {"start": [], "stop": []}))
    for seq, (h, start, visit) in enumerate(heads):
        note = dict(at=start + h["at"], ticks=h["ticks"], pitch=h["pitch"], staff=h["staff"], layer=h["layer"])
        # A grace note and the next regular head may share the exact tick.
        for side in ("start", "stop"):
            if ties.active(h, visit, side):
                tick = note["at"] + (h["ticks"] if side == "start" else 0)
                links[tick, h["pitch"]][h["staff"], h["layer"]][side].append((h, visit, note, seq))
                if side == "stop":
                    note["tie"] = True
        if h["grace"]:
            note["grace"] = True
        if "crossStaff" in h:
            note["crossStaff"] = h["crossStaff"]
        if locate:
            note["source"] = dict(measure=h["measure"], visit=visit, note=h["note"])
            if ties.active(h, visit, "start"):
                note["tieStart"] = True
        result.append(note)
    for (tick, _), layers in links.items():
        # Resolve the home layers first. The remaining ends may cross layers
        # only if one start and one stop are left in the entire part.
        remaining = {"start": [], "stop": []}
        for ends in layers.values():
            if not match(ends["start"], ends["stop"]):
                for side in remaining:
                    remaining[side].extend(ends[side])
        if match(remaining["start"], remaining["stop"], across=True):
            continue
        ambiguous = all(remaining.values())
        for side, entries in remaining.items():
            for entry in entries:
                head, _, note, _ = entry
                ties.unmatched(head, origin(entry), side, tick, ambiguous=ambiguous)
                note.pop("tie" if side == "stop" else "tieStart", None)
    return sorted(result, key=lambda n: (n["at"], n["staff"], n["pitch"]))


class Ties:
    """Resolve playback ties across the whole performance, without changing printed heads."""

    def __init__(self, score, order, counts, starts, duration):
        self.jumps = {0, duration}
        self.jumps.update(starts[i] for i in range(1, len(order)) if order[i][0] != order[i - 1][0] + 1)
        self.held = set()
        self.missing = []
        self.review = defaultdict(list)
        self.score, self.order = score, order
        self.allowed = {i: (1 << n) - 1 for i, n in counts.items()}
        self.turns = None

    def ending_turns(self):
        # A shared second/third ending is visited twice, on turns two and three.
        # Written passes select lyrics and cannot supply those turn numbers.
        try:
            printed = play_order(self.score["shape"], None, self.score["agreed"])
        except ValueError as exc:
            raise ValueError(f"cannot resolve tie time-only in an ending: {exc}") from exc
        if [i for i, _ in printed] != [i for i, _ in self.order]:
            fail("order", "cannot resolve tie time-only in an ending with a different measure order")
        visits, turns = defaultdict(int), {}
        for i, turn in printed:
            if self.score["shape"][i - 1]["ending"]:
                if not visits[i]:
                    self.allowed[i] = 0
                visits[i] += 1
                turns[i, visits[i]] = turn
                self.allowed[i] |= 1 << (turn - 1)
        return turns

    def active(self, head, visit, end):
        if (times := head.get(end + "Times")) is None:
            return head[end]
        # Only an actual singer or player can require resolving a repeat turn.
        i = head["measure"]
        turn = visit
        if self.score["shape"][i - 1]["ending"]:
            if self.turns is None:
                self.turns = self.ending_turns()
            turn = self.turns[i, visit]
        if times & ~self.allowed[i]:
            fail(place(head), "tie time-only names a turn not in the performance")
        return bool(times & (1 << (turn - 1)))

    def hold(self, head, visit, end):
        self.held.add((end, id(head), visit))

    def unmatched(self, head, origin, end, tick, message=None, *, ambiguous=False):
        key = (end, id(head), origin["visit"])
        at_jump = tick in self.jumps and end + "Times" not in head
        if at_jump and ambiguous and message:
            message += " (same pitch at the jump with no new word; check tie time-only)"
        self.missing.append((key, origin, at_jump and not ambiguous, message))

    def resolve(self):
        # A shared head need only be held by one singer on this visit. At a
        # jump, an unqualified mark also needs a real partner on another visit.
        ever = {(end, head) for end, head, _ in self.held}
        others = []
        for key, origin, may_skip, message in self.missing:
            entry = dict(end=key[0], **origin)
            if key in self.held:
                others.append(entry)
            elif may_skip and key[:2] in ever:
                self.review["tiesSkippedAtJumps"].append(entry)
            elif message is None:   # instruments retain both heads for review
                self.review["unmatchedInstrumentTies"].append(entry)
            else:
                raise ValueError(message)
        return others


# ---- derivation --------------------------------------------------------------

class Assignments(NamedTuple):
    expanded_score: dict
    score: dict
    events: dict
    groups: dict
    pending: list
    picks: dict
    used: set
    word_issues: list


def roster_ids(data):
    """Use the existing, complete route-name file. Labels and abbreviations do not assign parts."""
    from check_authoring import check
    from jsonschema import ValidationError
    if not isinstance(data, dict) or data.get("format") != "thaulian.route-names/v0":
        raise ValueError("route roster: expected thaulian.route-names/v0")
    try:
        check(data)
    except ValidationError as exc:
        raise ValueError(f"route roster: {exc.message}") from exc
    return [row["id"] for row in data["routes"]]


def check_roster(routes, expected_routes):
    """A rehearsal can intentionally cover a subset. Only use an independently complete roster."""
    if expected_routes is None:
        return
    if not isinstance(expected_routes, (tuple, list, set, frozenset)) or not expected_routes:
        raise ValueError("route roster: expected a non-empty collection of route IDs")
    if not all(isinstance(r, str) and r.strip() for r in expected_routes):
        raise ValueError("route roster: invalid ID")
    expected = set(expected_routes)
    if len(expected) != len(expected_routes):
        raise ValueError("route roster: duplicate ID")
    if expected != routes.keys():
        raise ValueError(f"route roster: missing {sorted(expected - routes.keys())}, "
                         f"unexpected {sorted(routes.keys() - expected)}")


def check_expansion(score, counts, remaining):
    remaining -= sum(counts.get(h["measure"], 0) for part in score["parts"].values() for h in part)
    if remaining < 0:
        fail("order", "too many notes after expansion")
    return remaining


def read_assignments(score_bytes, expanded_score, *, picks=None, expected_routes=None, instrument_scores=None):
    """Resolve the selected parts and printed heads before processing words or audio."""
    if isinstance(expanded_score, dict) and (old := {"score", "groups", "vocalLines", "together"} & expanded_score.keys()):
        fields = ", ".join(sorted(old))
        fail("expandedScore", f"這是改版前的編訂檔，或混用了舊欄位（{fields}）。請核對規格快照和分工。")
    if error := next(validator.iter_errors(expanded_score), None):
        fail("expandedScore " + "/".join(map(str, error.absolute_path)), error.message)
    expanded_score = whole(expanded_score)
    check_roster(expanded_score["routes"], expected_routes)
    if expanded_score["scoreSha256"] != hashlib.sha256(score_bytes).hexdigest():
        raise ValueError("the expanded score was written for another score")
    files = {} if instrument_scores is None else instrument_scores
    check_sources(expanded_score, files)
    score = read_score(score_bytes, expanded_score["ticksPerQuarter"])
    score["places"], by_measure = defaultdict(list), defaultdict(list)     # never scan the score per note
    for part, heads in score["parts"].items():
        for h in heads:
            score["places"][part, h["measure"], h["staff"], h["layer"]].append(h)
            by_measure[part, h["measure"]].append(h)
    order = main_order(score, expanded_score)
    counts = defaultdict(int)
    for i, _ in order:
        counts[i] += 1
    remaining = check_expansion(score, counts, 250000)
    visits, turns, measures, starts, at = defaultdict(list), {}, [], [], 0
    for index, turn in order:
        visits[index].append(len(visits[index]) + 1)
        turns[index, visits[index][-1]] = turn
        measures.append(dict(source=str(index), visit=visits[index][-1], ticks=score["shape"][index-1]["ticks"]))
        starts.append(at)
        at += measures[-1]["ticks"]
    questions = check_places(expanded_score, score, visits)
    plans, sets, chosen = assignments(expanded_score, score, order, measures, starts, picks)
    score.update(by_measure=by_measure, order=order, counts=counts, visits=visits, turns=turns,
                 measures=measures, starts=starts, length=at)
    score["instrumentScores"] = {}
    for name in sorted(files):
        spec = expanded_score["instrumentScores"][name]
        other = read_score(files[name], score["tpq"])
        align(name, spec, other, score, expanded_score["order"])
        remaining = check_expansion(other, other["counts"], remaining)
        score["instrumentScores"][name] = other
    used, word_issues = set(), []
    events = {r: collect(r, plan, score, order, measures, starts, used, word_issues) for r, plan in plans.items()}
    return Assignments(expanded_score, score, events, sets, questions, chosen, used, word_issues)


def render_selection(score_bytes, expanded_score, *, locate_instruments=False, picks=None, expected_routes=None,
                     instrument_scores=None, legacy_marks=False):
    """Render only this choice of parts. Its unused decisions still require evidence."""
    prepared = read_assignments(score_bytes, expanded_score, picks=picks, expected_routes=expected_routes,
                                instrument_scores=instrument_scores)
    result, claims, applied = render(prepared, locate_instruments, legacy_marks=legacy_marks)
    selection = {k: v["option"] for k, v in prepared.picks.items()}
    return result, selection, claims, applied


def other_choices(expanded_score, selection, claims, applied, lookup):
    """Use the same one-change rule for one request and an exhaustive audit.

    lookup returns only the applied targets for a rendered alternative, or None
    if the alternative could not be rendered.
    """
    missing = {k: message for k, message in claims.items() if k not in applied}
    if not missing:
        return []

    # A decision on the alternative layer may have no target in this take.
    # Require an actual application in an otherwise identical, valid selection.
    # Never infer a match just from the printed address or silence a true typo.
    other = []
    for key, choice in sorted(expanded_score.get("choices", {}).items()):
        for option in sorted(choice["options"]):
            if not missing or option == selection[key]:
                continue
            alternative = {**selection, key: option}
            used = lookup(alternative)
            if used is None:
                continue
            for claim in list(missing):
                if claim in used:
                    item, index, route, visit = claim
                    row = dict(decision=item, target=index, picks=alternative)
                    if route:
                        row["route"] = route
                    if visit:
                        row["visit"] = visit
                    other.append(row)
                    del missing[claim]
    if missing:
        raise ValueError(next(iter(missing.values())))
    return other


def finish_selection(expanded_score, selection, claims, applied, lookup, result=None):
    """Verify the evidence and attach it only when keeping this result."""
    other = other_choices(expanded_score, selection, claims, applied, lookup)
    if other and result is not None:
        result[3]["otherChoices"] = other
    return result


def derive(score_bytes, expanded_score, *, locate_instruments=False, picks=None, expected_routes=None,
           instrument_scores=None, legacy_marks=False):
    def lookup(alternative):
        try:
            return render_selection(score_bytes, expanded_score, locate_instruments=locate_instruments,
                                    picks=alternative, expected_routes=expected_routes,
                                    instrument_scores=instrument_scores, legacy_marks=legacy_marks)[3]
        except ValueError:
            return None

    result, selection, claims, applied = render_selection(
        score_bytes, expanded_score, locate_instruments=locate_instruments, picks=picks, expected_routes=expected_routes,
        instrument_scores=instrument_scores, legacy_marks=legacy_marks)
    return finish_selection(expanded_score, selection, claims, applied, lookup, result)


def play_parts(score, played, vocal, by_measure, spans, ties, locate, path):
    for part in played:
        if part not in score["parts"]:
            fail(path, f"no part {part}")
        if part in vocal:
            fail(path, f"{part} is sung")
        if not score["parts"][part]:
            fail(path, f"{part} has no notes")
    for part in played:       # lines can write articulations, the instrument notes cannot
        for h in score["parts"][part]:
            for kind in h.get("signKinds", ()):
                score["skipped"][kind].add(h["measure"])
    result = {}
    for part in score["parts"]:
        if part in played:
            heads = ((h, start, visit) for index, visit, start in spans for h in by_measure[part, index])
            result[part] = dict(name=score["names"].get(part, ""), notes=instrument_notes(heads, ties, locate))
    return result


def source_findings(score, active, selected):
    missing = [i for i in range(1, len(score["shape"]) + 1) if i not in active]
    unused = {p: score["names"].get(p, "") for p, heads in score["parts"].items() if heads and p not in selected}
    empty = {p: score["names"].get(p, "") for p, heads in score["parts"].items() if not heads}
    report = dict(unsungMeasures=missing, unassignedParts=unused, emptyParts=empty,
                  notCarriedOver={k: sorted(v) for k, v in sorted(score["skipped"].items())})
    for key in ("orderReview", "pauseAndBreathMarks"):
        if score.get(key):
            report[key] = score[key]
    return report


def separate_parts(name, spec, score):
    played = spec["parts"]
    by_measure = defaultdict(list)
    for part in played:
        for head in score["parts"].get(part, ()):
            by_measure[part, head["measure"]].append(head)
    spans = [(i, visit, start) for (i, visit), start in zip(score["order"], score["starts"], strict=True)]
    ties = Ties(score, score["order"], score["counts"], score["starts"], score["length"])
    parts = play_parts(score, played, set(), by_measure, spans, ties, True, f"instrumentScores {name}")
    ties.resolve()
    report = source_findings(score, score["counts"], set(played))
    report.update(sha256=spec["sha256"], order=score["alignment"], **ties.review)
    return dict(sha256=spec["sha256"], parts=parts), report


def render(prepared, locate_instruments, *, legacy_marks=False):
    if prepared.word_issues:
        raise Unresolved("\n".join(prepared.word_issues))
    expanded_score, score, used = prepared.expanded_score, prepared.score, prepared.used
    order, measures, starts = score["order"], score["measures"], score["starts"]
    visits, turns, by_measure = score["visits"], score["turns"], score["by_measure"]
    found, pending, claims = read_decisions(expanded_score, score, visits, turns)
    pending.extend(prepared.pending)
    words_at = {}

    def word_before(route, layer, at):
        key = route, layer
        if key not in words_at:
            words_at[key] = word_starts(score, route, layer, found)
        return last_word(words_at[key], at)

    applied = set()
    problems, assumed = {}, []
    ties = Ties(score, order, score["counts"], starts, score["length"])
    sung = dict(heads=set(), words=set(), layers=set(), borrowed=[])
    words = WordSources(prepared, found, applied, sung, ties)
    lines, sources = {}, {}
    for route, events in prepared.events.items():
        for e in events:
            sung["heads"].add((id(e.selected_head), e.visit))
            sung["layers"].update(e.source_layers)
        questions = []
        lines[route], sources[route] = sing(route, events, found, applied, expanded_score, questions, assumed, ties,
                                           word_before, sung["words"], words)
        if questions:
            problems[route] = questions
    vocal = {p for p, _, _ in used}
    played = expanded_score.get("instruments", [])
    unsung = sorted({(h["part"], h["staff"], h["layer"]) for p in vocal for h in score["parts"][p]} - used)
    spans = [(i, m["visit"], start) for (i, _), start, m in zip(order, starts, measures, strict=True)]
    instruments = play_parts(score, played, vocal, by_measure, spans, ties, locate_instruments, "instruments")
    held_by_others = ties.resolve()
    for route in lines:
        lines[route]["groups"] = prepared.groups[route]
    if problems:
        messages = (m for route in sorted(problems) for m in problems[route])
        raise Unresolved("\n".join(dict.fromkeys(messages)))
    # What the singers leave out, judged by what they sing and not by what they could have sung.
    unsung_lyrics, unsung_notes = defaultdict(set), set()
    for part, heads in score["parts"].items():
        for h in heads:
            layer = part, h["staff"], h["layer"]
            if layer in sung["layers"]:
                for number, word in h["lyrics_by_number"].items():
                    if id(word) not in sung["words"]:
                        unsung_lyrics[number].add(h["measure"])
            if layer in used:
                unsung_notes |= {(*layer, h["measure"], v) for v in visits.get(h["measure"], ())
                                 if (id(h), v) not in sung["heads"]}
    report = dict(source_findings(score, visits, vocal | set(played)),
                  unsungLyrics={k: sorted(v) for k, v in sorted(unsung_lyrics.items())},
                  unsungNotes=[dict(zip(("part", "staff", "layer", "measure", "visit"), n))
                               for n in sorted(unsung_notes)], pending=pending, assumedMelismas=assumed,
                  tiesHeldByOthers=held_by_others,
                  unsungLayers=[list(v) for v in unsung])
    keys = dict(ticksPerQuarter=score["tpq"], parts=instruments)
    if score["instrumentScores"]:
        keys["instrumentScores"], report["instrumentScores"] = {}, {}
        for name, other in score["instrumentScores"].items():
            spec = expanded_score["instrumentScores"][name]
            if "question" in spec:
                pending.append(dict(instrumentScore=name, question=spec["question"]))
            tracks, findings = separate_parts(name, spec, other)
            keys["instrumentScores"][name] = tracks
            report["instrumentScores"][name] = findings
    if continued := words.resolve():
        report["continued"] = continued
    if prepared.picks:
        report["picks"] = prepared.picks
    if sung["borrowed"]:
        report["borrowedLyrics"] = sorted(sung["borrowed"], key=lambda x: report_position(x["to"]))
    if signs := sorted(source_marks(prepared.events), key=report_position):
        report["sourceMarks"] = signs
    if rests := list(source_rest_lyrics(score, prepared.events)):
        report["restLyrics"] = rests
    if signs or rests:
        report["sourceTicksPerQuarter"] = score["tpq"]
    report.update(ties.review)
    # Only these lists combine findings accumulated while visiting routes.
    # Keep the input order of decisions and of the lines and source maps.
    for name in ("assumedMelismas", "tiesHeldByOthers", "tiesSkippedAtJumps"):
        if name in report:
            report[name].sort(key=report_position)
    if legacy_marks:
        # Each projected head is new, but its marks array still belongs to the
        # prepared score. Replace only on the output so another render is safe.
        for line in lines.values():
            for note in line["notes"]:
                for head in note.get("heads", ()):
                    if "marks" not in head:
                        continue
                    seen, kept = set(), []
                    for mark in head["marks"]:
                        if isinstance(mark, dict):
                            if mark["other"] in seen:
                                continue
                            seen.add(mark["other"])
                        kept.append(mark)
                    head["marks"] = kept
    result = dict(format="thaulian.vocal-lines/v0" if legacy_marks else "thaulian.vocal-lines/v0.1", ticksPerQuarter=score["tpq"], measures=measures, vocalLines=lines)
    validate(result)
    return (result, keys, sources, report), claims, applied


def selection_arguments(parser):
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--pick", nargs=2, metavar=("CHOICE", "OPTION"), action="append", default=[])
    selection.add_argument("--picks-file", type=Path, action="append", metavar="FILE",
                           help="read one JSON object mapping choice IDs to option IDs")


def read_selection(args, parser):
    picks = dict(args.pick)
    if len(picks) != len(args.pick):
        parser.error("each choice can be selected only once")
    if args.picks_file and len(args.picks_file) != 1:
        parser.error("supply --picks-file only once")
    if args.picks_file:
        picks = load(args.picks_file[0])
        if not isinstance(picks, dict) or not all(isinstance(v, str) for v in picks.values()):
            parser.error("--picks-file expects a JSON object mapping choice IDs to option IDs")
    return picks

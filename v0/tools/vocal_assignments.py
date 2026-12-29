"""Bind each practice route to an explicitly assigned singing part and printed head.

The source reader supplies the printed positions and performance order.
Nothing in this module interprets a route ID as a layer or a vocal part ID.
"""
from bisect import bisect_right
from collections import defaultdict
from typing import NamedTuple


class Unresolved(ValueError):
    """Everything that has to be answered before the lines can be derived."""


def fail(where, message):
    raise ValueError(f"{where}: {message}")


class SelectedHead(NamedTuple):
    """A route's assigned note before lyric decisions, phrasing or audio processing."""
    route_id: str
    vocal_part_id: str
    selected_head: dict
    lyric_head: dict | None
    chord_has_lyrics: bool
    at: int
    visit: int
    lyric_pass: int
    source_layers: tuple

    @property
    def layer_ordinal(self):
        return self.selected_head["layer"]


def place(head):
    """The MusicXML voice label and the ordinal on the home staff can differ."""
    if "layer" in head:
        layer = f"homeStaff {head['staff']} layerOrdinal {head['layer']}"
    else:
        layer = f"printedStaff {head['printedStaff']}"
    if "xmlVoice" in head:
        raw = head["xmlVoice"] if head["xmlVoice"] is not None else "(absent)"
        layer += f" xmlVoice {raw}"
        if head.get("crossStaff"):
            layer += f" printedStaff {head['printedStaff']}"
    return (f"{head['part']} measure {head['measure']} {layer} "
            f"at {head['at']} pitch {head['pitch']}")


def check_places(expanded_score, score, visits):
    """Check declared bounds and references, even in branches nobody sings."""
    ticks = [row["ticks"] for row in score["shape"]]
    known = {k[:1] + k[2:] for k in score["present"]}
    pending = []

    def check_point(point, where):
        if point["measure"] > len(ticks) or point.get("at", 0) >= ticks[point["measure"] - 1]:
            fail(where, f"no such place {point}")

    def check_span(p, where):
        check_point(p["from"], where)
        if p["until"] != "end":
            check_point(p["until"], where)
        reached = set()
        for i in visits:
            low, high = window(p, i, ticks[i - 1])
            if low < high:
                reached.update(visits[i])
        if not reached:
            fail(where, "empty passage")
        if p["visits"] != "all" and (missing := set(p["visits"]) - reached):
            fail(where, f"a passage is never sung on visit {sorted(missing)}")

    def inspect(row, owner, name, where, parent=None):
        if parent is not None:
            check_span(row, where)
        if (part_id := row.get("vocalPart")) is not None and part_id not in expanded_score["vocalParts"]:
            fail(where, f"unknown vocal part {part_id}")
        for key in ("notesFrom", "wordsFrom"):
            v = row.get(key)
            if v and (v["part"], v["staff"], v["layer"]) not in known:
                fail(where, f"{key}: no notes in part {v['part']} staff {v['staff']} layer {v['layer']}")
        basis = row["basis"] if "basis" in row else parent["basis"]
        question = row.get("question")
        if not question and "basis" not in row:
            question = parent.get("question")
        if basis == "reference" and not question:
            fail(where, "a reference alone cannot confirm an assignment")
        if question:
            if not any(k in row for k in ("notesFrom", "vocalPart", "rest", "tacet")):
                raise Unresolved(f"{where}: {question}")
            pending.append({"assignment": {owner: name}, **row, "basis": basis, "question": question})

    def rule(row, where):
        check_span(row, where)
        if row["basis"] == "reference" and not row.get("question"):
            fail(where, "a reference alone cannot confirm an assignment")
        if row.get("question"):
            pending.append(dict(row, rule=where))

    for index, item in enumerate(expanded_score.get("repeats", ()), 1):
        rule(item, f"repeat {index}")
        v = item["wordsFrom"]
        if (v["part"], v["staff"], v["layer"]) not in known:
            fail(f"repeat {index}", "no such source layer")
    for name, choice in sorted(expanded_score.get("choices", {}).items()):
        rule(choice, f"choice {name}")
    for owner in ("vocalPart", "route"):
        for name, row in sorted(expanded_score[owner + "s"].items()):
            where = f"{owner} {name}"
            inspect(row, owner, name, where)
            for i, p in enumerate(row.get("passages", ())):
                inspect(p, owner, name, f"{where} passage {i+1}", row)
    return pending


def window(passage, index, ticks):
    """Intersection of a half-open printed interval with one printed measure."""
    def edge(point):
        if point == "end" or point["measure"] > index:
            return ticks
        return point.get("at", 0) if point["measure"] == index else 0
    return edge(passage["from"]), edge(passage["until"])


def segments(row, where, index, measure):
    """Resolve the current visit from its own instructions, never the previous state."""
    cuts = []
    visit, ticks = measure["visit"], measure["ticks"]
    for p in row.get("passages", ()):
        if p["visits"] == "all" or visit in p["visits"]:
            low, high = window(p, index, ticks)
            if low < high:
                cuts.append((low, high, p))
    end = 0
    for low, high, override in sorted(cuts, key=lambda item: item[:2]):
        if low < end:
            fail(where, f"measure {index} visit {visit} assigned twice at {low}")
        if end < low:
            yield end, low, row
        yield low, high, override
        end = high
    if end < ticks:
        yield end, ticks, row


def selections(expanded_score, picks):
    """Select whole options. Do not treat one coupled choice as independent switches."""
    choices = expanded_score.get("choices", {})
    if picks is None:
        picks = {}
    if not isinstance(picks, dict) or set(picks) - choices.keys():
        raise ValueError("expected picks for known choices")
    overlays, report = defaultdict(list), {}
    for name, choice in sorted(choices.items()):
        where = f"choice {name}"
        options = choice["options"]
        selected = picks.get(name, choice["default"])
        if choice["default"] not in options or not isinstance(selected, str) or selected not in options:
            fail(where, "unknown default or selection")
        targets = options[selected]["routes"]
        if set(targets) - expanded_score["routes"].keys():
            fail(where, "unknown route")
        for option in options.values():
            if option["routes"].keys() != targets.keys():
                fail(where, "all alternatives must name the same routes")
            for row in option["routes"].values():
                if "vocalPart" in row and row["vocalPart"] not in expanded_score["vocalParts"]:
                    fail(where, f"unknown vocal part {row['vocalPart']}")
        report[name] = dict(option=selected, under=[])
        for route, row in targets.items():
            bounds = {k: choice[k] for k in ("from", "until", "visits")}
            overlays[route].append(dict(bounds, choice=name, **row))
    return overlays, report


def selected_segments(route, base, m, measure, overrides, picks):
    """Choices may temporarily replace an assignment. They cannot cover gaps."""
    where = f"route {route}"
    for a, _, row in base:
        if not row.get("tacet") and "vocalPart" not in row:
            fail(where, f"measure {m} visit {measure['visit']} at {a} has neither a vocal part nor a tacet")
    if not overrides:
        yield from base
        return
    i = 0
    for x, y, option in segments({"passages": overrides}, f"choices for {where}", m, measure):
        while i < len(base) and base[i][0] < y:
            start, stop, original = base[i]
            a, b = max(start, x), min(stop, y)
            if "choice" in option:
                shadowed = dict(route=route, measure=m, visit=measure["visit"], at=a, ticks=b-a)
                for k in ("vocalPart", "tacet"):
                    if k in original:
                        shadowed[k] = original[k]
                picks[option["choice"]]["under"].append(shadowed)
            else:
                yield a, b, original
            if stop > y:
                break
            i += 1
        if "choice" in option:
            yield x, y, option


def part_spans(row, a, b, parts, where, m, place, score):
    if row.get("tacet"):
        return
    name = row["vocalPart"]
    for x, y, assignment in parts[name]:
        low, high = max(x, a), min(y, b)
        if low >= high or assignment.get("rest"):
            continue
        s = assignment.get("notesFrom")
        if s is None:
            fail(f"vocal part {name} on {where}", f"{place} at {low} has no note source")
        key = s["part"], m, s["staff"], s["layer"]
        for left, right in score.get("overlaps", {}).get(key, ()):
            if low < right and left < high:
                fail(where, f"{place} at {max(low, left)}: note and rest overlap in vocal part {name}")
        spans = score["present"].get(key, ())
        i = bisect_right(spans, low, key=lambda pair: pair[0]) - 1
        if i < 0 or spans[i][1] < high:
            gap = low if i < 0 else max(low, spans[i][1])
            fail(where, f"{place} at {gap}: vocal part {name} has no printed note or rest")
        yield low, high, name, assignment


def assignments(expanded_score, score, order, measures, starts, picks):
    """Map routes to vocal parts, then to printed layers. No lyrics or audio needed.

    Return one read plan per performed measure and the stable identities for lines.
    An explicitly inactive route has its own silent identity. Printed rests keep
    the identity of the part. Only the intervals actually sung need a note source.
    """
    overlays, chosen = selections(expanded_score, picks)
    used = {x["vocalPart"] for c in expanded_score.get("choices", {}).values()
            for option in c["options"].values() for x in option["routes"].values() if "vocalPart" in x}
    plans = {r: [] for r in expanded_score["routes"]}
    names = {r: [] for r in plans}
    for (m, turn), measure, start in zip(order, measures, starts):
        place = f"measure {m} visit {measure['visit']}"
        parts = {key: list(segments(g, f"vocal part {key}", m, measure))
                  for key, g in expanded_score["vocalParts"].items()}
        for route, membership in sorted(expanded_score["routes"].items()):
            where = f"route {route}"
            pieces = []
            plans[route].append(pieces)
            base = list(segments(membership, where, m, measure))
            for a, b, row in base:
                if "vocalPart" in row:
                    used.add(row["vocalPart"])
                    if overlays.get(route):
                        # Choices cannot conceal a broken assignment.
                        underlying = list(part_spans(row, a, b, parts, where, m, place, score))
                        collect(route, [underlying], score, [(m, turn)], [measure], [start], set(), [])
            for a, b, row in selected_segments(route, base, m, measure, overlays.get(route), chosen):
                name = row.get("vocalPart", "tacet:" + route)
                if not names[route] or names[route][-1]["group"] != name:
                    names[route].append(dict(at=start + a, group=name))
                pieces.extend(part_spans(row, a, b, parts, where, m, place, score))
    if unused := expanded_score["vocalParts"].keys() - used:
        fail("vocalParts", f"unused vocal parts {sorted(unused)}")
    return plans, names, chosen


def collect(route, plan, score, order, measures, starts, used, word_issues=None):
    """Select one printed head for each attack, with a separate lyric diagnostic."""
    def ambiguous(head, message):
        where = f"{route}: {place(head)} visit {measure['visit']}"
        if word_issues is None:
            fail(where, message)
        word_issues.append(f"{where}: {message}")
    events = []
    for (index, turn), measure, start, pieces in zip(order, measures, starts, plan):
        for low, high, vocal_part_id, assignment in pieces:
            s = assignment["notesFrom"]
            # Both selectors come from the same instruction. An override never borrows by inheritance.
            source = assignment.get("wordsFrom")
            used.add((s["part"], s["staff"], s["layer"]))
            slots = defaultdict(list)
            for h in score["places"][s["part"], index, s["staff"], s["layer"]]:
                if h["at"] < low < h["at"] + h["ticks"] or h["at"] < high < h["at"] + h["ticks"]:
                    fail(place(h), f"{route} changes layer in the middle of this note")
                if not low <= h["at"] < high:
                    continue
                if h["grace"]:
                    fail(place(h), "grace notes in a vocal line are not supported")
                slots[h["at"]].append(h)
            for at, heads in sorted(slots.items()):
                if len(heads) > 1 and "chord" not in s:
                    fail(place(heads[0]), f"{route} has a chord, say which note to sing")
                head = choose(heads, s.get("chord", "highest"), route)
                # A printed lyric belongs to the whole chord, whichever note carries it.
                with_words = [h for h in heads if h["lyrics_by_number"]]
                if len(with_words) > 1:
                    ambiguous(head, "several notes of one chord carry lyrics")
                lender = with_words[0] if len(with_words) == 1 else None
                if not with_words and source is not None:
                    near = [h for h in score["places"][source["part"], index, source["staff"], source["layer"]]
                            if h["lyrics_by_number"] and h["at"] == at]
                    if len(near) > 1:
                        ambiguous(head, "several sources for the borrowed word")
                    lender = near[0] if len(near) == 1 else None
                layers = tuple((v["part"], v["staff"], v["layer"]) for v in (s, source) if v)
                events.append(SelectedHead(route_id=route, vocal_part_id=vocal_part_id, selected_head=head,
                                           lyric_head=lender, chord_has_lyrics=bool(with_words), at=start + at,
                                           visit=measure["visit"], lyric_pass=turn, source_layers=layers))
    return events


def choose(heads, rank, route):
    """Everyone sings a single note. In a chord the singer takes one, counted from the top."""
    heads = sorted(heads, key=lambda h: -h["pitch"])
    if len(heads) == 1:
        return heads[0]
    index = {"highest": 1, "lowest": -1}.get(rank, rank)
    if not index or abs(index) > len(heads):
        fail(place(heads[0]), f"{route} sings note {rank} of a chord of {len(heads)}")
    chosen = heads[index - 1 if index > 0 else index]
    if sum(h["pitch"] == chosen["pitch"] for h in heads) > 1:
        fail(place(chosen), f"{route} has multiple heads at the same pitch for this chord selection")
    return chosen

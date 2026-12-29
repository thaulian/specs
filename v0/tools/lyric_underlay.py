"""Resolve printed underlay, editorial choices, repeated words and cross-part entries."""
from bisect import bisect_right
from collections import defaultdict

from vocal_assignments import Unresolved, fail, place, window


def report_position(item):
    """The printed location comes first, regardless of the order of JSON object keys."""
    return (item["part"], item["measure"], item["visit"], item["staff"], item["layer"],
            item["at"], item["pitch"], item.get("route", ""), item.get("end", ""), item.get("note", 0))


def position(h, visit):
    """A sung head and a printed word may come from different layers."""
    return {key: h[key] for key in ("part", "measure", "staff", "layer", "at", "pitch")} | {"visit": visit}


def lyric_position_key(h):
    return tuple(h[k] for k in ("part", "staff", "layer", "measure", "visit", "at"))


class WordSources:
    """Keep printed-word repetition separate from borrowing an actual sung word.

    A repeat searches a single printed layer, using the recipient's decisions.
    A continuation looks up a *different* fact after all routes have been read:
    the interval during which a particular original attack was still being sung.
    No syllable is identified by comparing text, pitch, or route names.
    """

    def __init__(self, prepared, found, applied, sung, ties):
        self.ties = ties
        self.singing = {r: {e.at: e.selected_head for e in events} for r, events in prepared.events.items()}
        self.found, self.applied, self.sung = found, applied, sung
        self.score, self.expanded_score = prepared.score, prepared.expanded_score
        self.spans = defaultdict(list)
        self.by_route = {}
        self.anchors, self.current, self.links = {}, {}, []
        self.continued = []
        self.extents = {}
        for rule in self.expanded_score.get("repeats", ()):
            v = rule["wordsFrom"]
            key = v["part"], v["staff"], v["layer"]
            for (m, _), measure, start in zip(self.score["order"], self.score["measures"], self.score["starts"]):
                if rule["visits"] == "all" or measure["visit"] in rule["visits"]:
                    lo, hi = window(rule, m, measure["ticks"])
                    if lo < hi:
                        self.spans[key].append((start + lo, start + hi))
        for spans in self.spans.values():
            spans.sort()
            if any(a[1] > b[0] for a, b in zip(spans, spans[1:])):
                raise ValueError("overlapping repeats for the same printed layer")

    def extension_end(self, layer, since, word):
        """Only the lender's own written marks can cover a borrowed word."""
        if not word or not word["carried"]:
            return since, False
        if not word["extension"]:
            return None, False  # a hyphen, not an extension line
        if layer not in self.extents:
            self.extents[layer] = self.written_extents(layer)
        return self.extents[layer].get((since, word["number"]), (since, True))

    def written_extents(self, layer):
        # One pass per printed layer, including heads held across ties. A
        # new word must not donate its stop to a previous unclosed line.
        part, staff, voice = layer
        extents, active = {}, {}
        for (m, turn), base in zip(self.score["order"], self.score["starts"]):
            heads = self.score["places"][part, m, staff, voice]
            for h in sorted(heads, key=lambda x: x["at"]):
                if h["grace"]:
                    continue
                at = base + h["at"]
                until = at + h["ticks"]
                if h["lyrics_by_number"]:
                    active.clear()
                    if (word := word_for(h, turn)) and word["extension"]:
                        number = word["number"]
                        active[number] = at, number
                        extents[at, number] = until, True
                for number, kind in extensions(h, turn):
                    if number in active and kind in ("continue", "stop"):
                        key = active[number]
                        extents[key] = max(until, extents[key][0]), kind != "stop"
                        if kind == "stop":
                            del active[number]
        return extents

    def corrected_loan(self, route, event):
        # A declared onset may be an editorial insertion with no printed lyric.
        if len(event.source_layers) < 2 or event.chord_has_lyrics or event.lyric_head is not None:
            return event
        part, staff, layer = event.source_layers[1]
        at = event.selected_head["at"]
        heads = self.score["places"][part, event.selected_head["measure"], staff, layer]
        answers = {}
        for h in heads:
            if h["at"] == at and (entry := self.found.get((id(h), event.visit, "text", route))):
                answers[entry[0]["id"]] = h
        if len(answers) > 1:
            fail(place(event.selected_head), "several decisions supply the borrowed word")
        if not answers:
            return event
        lyric_head, = answers.values()
        return event._replace(lyric_head=lyric_head)

    def printed(self, route, key):
        """For a layer, bind untexted attacks to their printed or corrected origin.

        A rest, missing time or jump ends the run. A written extension protects
        the attacks through its stop. A tie is handled by the singer separately.
        """
        part, staff, layer = key
        spans = self.spans[key]
        result, root, end, previous = {}, None, None, None
        extension = None
        for (m, turn), measure, start in zip(self.score["order"], self.score["measures"], self.score["starts"]):
            visit = measure["visit"]
            if previous is not None and m != previous + 1:
                root = extension = None
            previous = m
            slots = defaultdict(list)
            for h in self.score["places"][part, m, staff, layer]:
                if not h["grace"]:
                    slots[h["at"]].append(h)
            for at, heads in sorted(slots.items()):
                time = start + at
                if end != time:
                    root = extension = None
                end = time + max(h["ticks"] for h in heads)
                lenders = [h for h in heads if h["lyrics_by_number"]]
                selected = self.singing[route].get(time)
                chosen = selected if any(h is selected for h in heads) else None
                marked = lenders[0] if lenders else None
                # Every chord head shares the printed lyric. A decision on a
                # particular pitch belongs only to the selected head.
                relevant = [chosen or marked] if chosen or marked else heads
                if marked and marked is not chosen and chosen:
                    relevant.append(marked)
                edits = {}
                for h in relevant:
                    if entry := self.found.get((id(h), visit, "text", route)):
                        edits[entry[0]["id"]] = (h, entry)
                if lenders or edits:
                    h, text = next(iter(edits.values())) if edits else (marked, None)
                    word = word_for(marked, turn) if marked else None
                    root = dict(head=h, time=time, visit=visit, word=word, text=text,
                                ambiguous=len(lenders) > 1 or len(edits) > 1)
                    extension = None
                    if word and word["extension"]:
                        extension = dict(number=word["number"], closed=False)
                    continue
                covered = extension
                if extension:
                    marks = {kind for h in heads for number, kind in extensions(h, turn)
                             if number == extension["number"]}
                    if marks == {"stop"}:
                        extension["closed"] = True
                        extension = None
                index = bisect_right(spans, time, key=lambda pair: pair[0]) - 1
                if index >= 0 and time < spans[index][1]:
                    result[time] = root, covered, heads, visit
        return result

    def repeat(self, route, event, where):
        matches = []
        for key in dict.fromkeys(event.source_layers):
            if key not in self.spans:
                continue
            if (route, key) not in self.by_route:
                self.by_route[route, key] = self.printed(route, key)
            item = self.by_route[route, key].get(event.at)
            if not item:
                continue
            root, covered, heads, visit = item
            if key != event.source_layers[0]:
                tied = [self.ties.active(h, visit, "stop") for h in heads]
                if all(tied):
                    continue
                if any(tied):
                    raise Unresolved(f"{where}: ambiguous attack in the borrowed chord")
            if covered:
                if not covered["closed"]:
                    raise Unresolved(f"{where}: lyric extension has no explicit stop")
                continue
            if not root or root["ambiguous"]:
                raise Unresolved(f"{where}: no unique word to repeat after a rest or jump")
            matches.append(root)
        if not matches:
            return None
        if len(matches) > 1:
            raise Unresolved(f"{where}: two possible sources for the repeated word")
        root, = matches
        h, visit, word = root["head"], root["visit"], root["word"]
        result = dict(source=position(h, visit), time=root["time"])
        self.sung["layers"].add((h["part"], h["staff"], h["layer"]))
        if word:
            self.sung["words"].add(id(word))
            result.update(text=word["text"], lang=word["lang"])
        if not root["text"] and (not word or word["several"]):
            raise Unresolved(f"{where}: no unique word on that lyric pass")
        for about in ("text", "lang", "reading"):
            if decision := self.found.get((id(h), visit, about, route)):
                item, claim = decision
                if item["status"] == "open":
                    if about == "text":
                        raise Unresolved(f"{where}: open decision {item['id']} on the repeated word")
                    if about == "lang":
                        result["lang"] = "und"
                    self.applied.add(claim)
                    continue
                self.applied.add(claim)
                if "continues" in item:
                    result.update(continues=item["continues"], text=None, lang=None)
                else:
                    result[about] = item["value"]
        return result

    def begin(self, route, event, syllable, original, text, lang, repeated):
        """Record identity and time even if a different route is read later."""
        target = dict(original, route=route)
        mark = lyric_position_key(repeated["source"] if repeated else original)
        source = self.current.get(route)
        transfer = (repeated or text or {}).get("continues")
        # Retaining an original word across a change of printed layer
        # extends its original occurrence, without creating a lendable alias.
        same_origin = transfer and transfer["route"] == route
        if same_origin:
            mark = lyric_position_key(transfer)
        if not (repeated or same_origin) or not source or source["end"] != event.at or source["mark"] != mark:
            source = dict(mark=mark, start=event.at, end=event.at, word=syllable)
            self.current[route] = source
        if transfer:
            # Resolve this after all layers. A repeat of an entrance uses the
            # same boundary as the entrance, even after the lender has stopped.
            boundary = repeated["time"] if repeated else event.at
            self.links.append((transfer, boundary, target, syllable, bool(lang or (repeated or {}).get("lang")), bool(repeated)))
        elif not repeated and (event.chord_has_lyrics or (text and ("value" in text or "continues" in text))):
            self.anchors[route, mark] = source
        if not event.chord_has_lyrics and (event.lyric_head is not None and event.lyric_head is not event.selected_head or
                repeated and lyric_position_key(repeated["source"])[:3] != lyric_position_key(original)[:3]):
            origin = repeated["source"] if repeated else position(event.lyric_head, event.visit)
            self.sung["borrowed"].append({"route": route, "from": origin, "to": target})

    def extend(self, route, end):
        if route in self.current:
            self.current[route]["end"] = end

    def resolve(self):
        for ref, at, target, dest, lang, repeated in self.links:
            start = self.anchors.get((ref["route"], lyric_position_key(ref)))
            if not start or not start["start"] < at <= start["end"]:
                fail(place(target), f"no continuous word from {ref} through the entrance on {target['route']}")
            word = start["word"]
            dest["text"] = word["text"]
            if not lang:
                dest["lang"] = word["lang"]
            if not repeated:
                self.continued.append({"from": ref, "to": target, "text": dest["text"]})
        return sorted(self.continued, key=lambda link: report_position(link["to"]))


def read_decisions(expanded_score, score, visits, turns):
    """Index decisions by printed head, visit, subject and route. Never by array index.

    Each entry also names what the decision claims to cover, so that a decision nobody uses is caught.
    """
    claims = {}
    found, pending, ids = {}, [], set()
    for item in expanded_score.get("decisions", []):
        where = f"decision {item.get('id')}"
        if item["id"] in ids:
            fail(where, "repeated id")
        ids.add(item["id"])
        status = item["status"]
        if set(item.get("routes", ())) - expanded_score["routes"].keys():
            fail(where, "names an unknown route")
        for number, target in enumerate(item["where"]):
            at = target["at"]
            nearby = score["places"][target["part"], target["measure"], target["staff"], target["layer"]]
            heads = [h for h in nearby if h["at"] == at and not h["grace"] and target.get("pitch", h["pitch"]) == h["pitch"]]
            # Words belong to the whole chord. Only a join concerns a single head.
            if not heads or (len(heads) > 1 and item["about"] == "join"):
                fail(where, f"{len(heads)} notes match {target}")
            times = visits.get(target["measure"], [])
            chosen = times if target["visits"] == "all" else target["visits"]
            if not chosen or set(chosen) - set(times):
                fail(where, f"measure {target['measure']} is sung {len(times)} times")
            if item["about"] == "text":
                chord = [h for h in nearby if h["lyrics_by_number"] and h["at"] == at]
                for visit in chosen:
                    shown = [w["text"] for h in chord if (w := word_for(h, turns[target["measure"], visit]))]
                    if ([item["printed"]] if "printed" in item else []) != shown:
                        fail(where, f"the score prints {shown or 'nothing'} on visit {visit}")
            for visit in chosen:
                for route in item.get("routes", expanded_score["routes"]):
                    claim = (item["id"], number, "routes" in item and route,
                             target["visits"] != "all" and visit)
                    claims[claim] = f"{where}: nothing it could apply to at {target}" + (
                        f" for {route}" if "routes" in item else "")
                    for head in heads:
                        key = id(head), visit, item["about"], route
                        if key in found:
                            fail(where, f"conflicts with {found[key][0]['id']} for {route} at {target}")
                        found[key] = item, claim
        if status != "confirmed":
            pending.append(item)
    return found, pending, claims


def applies(only, turn):
    return str(turn) in only.replace(" ", "").split(",")


def extensions(head, turn):
    for number, (kind, only) in head["extends"].items():
        if not only or applies(only, turn):
            yield number, kind


def word_for(head, turn):
    """Pick a printed lyric line. Anything the score leaves open returns None."""
    words = head["lyrics_by_number"]
    if not words:
        return None
    timed = [w for w in words.values() if w["only"] and applies(w["only"], turn)]
    if timed:
        return timed[0] if len(timed) == 1 else None
    plain = {k: w for k, w in words.items() if not w["only"]}
    if set(plain) == {"1"}:
        return plain["1"]
    return plain.get(str(turn))


def word_starts(score, route, layer, decisions):
    """Printed words and supplied onsets both interrupt a silently extended loan.

    The target route and visit are part of the lookup: changing only the
    lender's own reading does not change another route that uses the score.
    """
    part, staff, ordinal = layer
    return sorted(start + h["at"]
                  for (index, _), measure, start in zip(score["order"], score["measures"], score["starts"])
                  for h in score["places"][part, index, staff, ordinal]
                  if h["lyrics_by_number"] or (id(h), measure["visit"], "text", route) in decisions)


def last_word(times, at):
    """When a layer last began a word, up to and including one performed tick."""
    found = bisect_right(times, at)
    return times[found - 1] if found else -1


def sing(route, events, found, applied, expanded_score, problems, assumed, ties, last, sung_words, words):
    notes, syllables, sources = [], [], []
    end = previous = None
    start_tie = False
    source, since, covered_until, missing_stop = None, 0, 0, False
    for e in events:
        head, visit = e.selected_head, e.visit
        e = words.corrected_loan(route, e)
        lyric_head = e.lyric_head or head
        where = f"{route}: {place(head)} visit {visit}"

        def decided(about, *heads):
            """Words may be borrowed, so a decision about them can sit on either layer."""
            hits = {}
            for h in heads:
                if entry := found.get((id(h), visit, about, route)):
                    item, claim = entry
                    hits[item["id"]] = item
                    applied.add(claim)
            if len(hits) > 1:
                fail(where, f"decisions {' and '.join(hits)} both settle the {about}")
            return next(iter(hits.values()), None)

        origin = position(head, visit)
        touching = previous is not None and end == e.at and notes[-1]["pitch"] == head["pitch"]
        join = decided("join", head)
        if join and join["status"] == "open":
            problems.append(f"{where}: open decision {join['id']}: {join['question']}")
        joined = bool(join and join.get("value"))
        stop_tie = ties.active(head, visit, "stop")
        tied = start_tie and stop_tie and touching
        printed = word = word_for(lyric_head, e.lyric_pass)
        text = None if tied or joined else decided("text", head, lyric_head)
        if tied:
            ties.hold(previous, origin_before["visit"], "start")
            ties.hold(head, visit, "stop")
        elif start_tie or stop_tie:
            ambiguous = touching and not (word or (text and "value" in text))
            if start_tie:
                ties.unmatched(previous, origin_before, "start", end,
                               f"{where}: the previous tie has no second note", ambiguous=ambiguous)
            if stop_tie:
                ties.unmatched(head, dict(route=route, **origin), "stop", e.at,
                               f"{where}: nothing to hold over from", ambiguous=ambiguous)
        if tied and joined:
            fail(where, f"decision {join['id']} joins notes that are already tied in print")
        if tied or joined:
            if not touching:
                fail(where, "nothing to hold over from")
            if e.chord_has_lyrics and word:
                fail(where, "a held note cannot start a new word")
            notes[-1]["heads"].append(printed_head(head))
            notes[-1]["joined"] = notes[-1]["joined"] or joined
            notes[-1]["fall"] = notes[-1]["fall"] or head["fall"]
            sources[-1].append(origin)
        else:
            rest = end != e.at
            notes.append(dict(at=e.at, pitch=head["pitch"], heads=[printed_head(head)],
                              joined=False, fall=head["fall"]))
            sources.append([origin])
            if word:
                sung_words.add(id(word))
            repeated = None
            if text and text["status"] == "open":
                problems.append(f"{where}: open decision {text['id']}: {text['question']}")
            elif text:
                word = dict(text=text.get("value"), lang=(word or {}).get("lang"))
            elif word is None and not lyric_head["lyrics_by_number"] and (repeated := words.repeat(route, e, where)):
                word = repeated
            elif word and word["several"]:
                problems.append(f"{where}: several syllables on one note cannot be written in lines")
            elif word is None and lyric_head["lyrics_by_number"]:
                problems.append(f"{where}: no printed lyric line belongs to lyric pass {e.lyric_pass}")
            elif word is None and rest:
                problems.append(f"{where}: no word after a rest")
            if word is None and not rest and syllables:
                if source not in e.source_layers:
                    problems.append(f"{where}: the new layer starts in the middle of a word")
                elif last(route, source, e.at) > since:
                    problems.append(f"{where}: a word of the layer above or below began in between")
                elif covered_until is not None and e.at >= covered_until:
                    item = dict(route=route, **origin)
                    if missing_stop:
                        item["reason"] = "missingExtensionStop"
                    assumed.append(item)
                syllables[-1]["notes"] += 1
            else:
                lang, reading = decided("lang", head, lyric_head), decided("reading", head, lyric_head)
                value = lang["value"] if lang and "value" in lang else "und" if lang else None
                syllable = dict(text=(word or {"text": "?"})["text"],
                                lang=value or (word or {}).get("lang") or expanded_score["language"])
                if reading and "value" in reading:
                    syllable["reading"] = reading["value"]
                elif repeated and repeated.get("reading") and not reading:
                    syllable["reading"] = repeated["reading"]
                syllable["notes"] = 1
                syllables.append(syllable)
                words.begin(route, e, syllable, origin, text, lang, repeated)
                lender = repeated["source"] if repeated else lyric_head
                source, since = (lender["part"], lender["staff"], lender["layer"]), e.at
                covered_until, missing_stop = words.extension_end(source, since, printed)
        end, previous = e.at + head["ticks"], head
        words.extend(route, end)
        start_tie = ties.active(head, visit, "start")
        origin_before = dict(route=route, **origin)
    if start_tie:
        ties.unmatched(previous, origin_before, "start", end, f"{route}: the last tie has no second note")
    return dict(notes=[finish(n) for n in notes], syllables=syllables), sources


def printed_head(head):
    return dict(ticks=head["ticks"]) | ({"marks": head["marks"]} if head["marks"] else {})


def finish(note):
    """A joined note states its length only: its printed heads are not tied."""
    heads = note.pop("heads")
    fall, joined = note.pop("fall"), note.pop("joined")
    marked = any("marks" in h for h in heads)
    if joined and marked:
        fail("join", "joined notes with articulation marks cannot be written in lines")
    if joined or (len(heads) == 1 and not marked):
        note["ticks"] = sum(h["ticks"] for h in heads)
    else:
        note["heads"] = heads
    return note | ({"fall": {}} if fall else {})

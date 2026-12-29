"""Fictional scores only. Each case checks a notation rule or a refusal to guess."""
import copy, hashlib, json, sys, unittest
from pathlib import Path
from score_expansion import Unresolved, derive, play_order

HERE = Path(__file__).resolve().parents[1]
XML = (HERE / "examples/authoring.musicxml").read_bytes()
EDITION = json.loads((HERE / "tests/expanded.json").read_bytes())
HEAD = dict(part="P1", measure=1, staff=1, layer=1, at=0, visits="all")


COORDINATES = ("part", "staff", "layer", "chord")


def parts(expanded_score):
    """One printed source per test part unless a case supplies its own schedule."""
    sources = {}
    for route, row in expanded_score["routes"].items():
        part = expanded_score["vocalParts"][row["vocalPart"]]
        source = dict(part["notesFrom"])
        if "wordsFrom" in part:
            source["wordsFrom"] = part["wordsFrom"]
        sources[route] = [source]
    return sources


def written(sources):
    def scope(s):
        return {"from": {"measure": 1}, "until": "end", "visits": "all", **s}

    def part(row):
        if isinstance(row, dict):
            item = dict(row)
            if "passages" in item:
                item["passages"] = [scope(s) for s in item["passages"]]
            return item
        spans = []
        for s in row:
            selector = {k: v for k, v in s.items() if k in COORDINATES}
            spans.append(scope({k: v for k, v in s.items() if k not in COORDINATES}) | dict(notesFrom=selector))
        return dict(passages=spans)

    return {k: dict(part(row), basis="score") for k, row in sources.items()}


class ScoreExpansion(unittest.TestCase):
    def setUp(self):
        self.e = copy.deepcopy(EDITION)
        self.parts = parts(self.e)
        self.routes = None

    def run_(self, xml=XML):
        self.e["scoreSha256"] = hashlib.sha256(xml).hexdigest()
        routes = self.routes if self.routes is not None else {
            name: dict(vocalPart=name, basis="directive") for name in self.parts}
        return derive(xml, dict(self.e, vocalParts=written(self.parts), routes=routes))

    def decide(self, **k):
        self.e["decisions"].append(dict(dict(id="x", status="confirmed", basis="editor", where=[HEAD]), **k))

    def edit(self, old, new):
        self.assertEqual(XML.count(old), 1, old)
        return XML.replace(old, new)

    def words(self, name="high"):
        return [s["text"] for s in self.run_()[0]["vocalLines"][name]["syllables"]]

    def test_second_ending_uses_second_lyric_line(self):
        self.assertEqual(self.words(), list("風來了雲去呀啊"))

    def test_correction_is_limited_to_line_and_visit(self):
        self.decide(about="text", printed="風", value="霜", routes=["high"], where=[dict(HEAD, visits=[1])])
        self.assertEqual(self.words(), list("霜來了雲去呀啊"))
        self.assertEqual(self.words("low")[0], "風")

    def test_source_map_covers_every_printed_head(self):
        lines, _, sources, _ = self.run_()
        for name, line in lines["vocalLines"].items():
            self.assertEqual(len(line["notes"]), len(sources[name]))
        self.assertEqual([len(s) for s in sources["high"]], [1, 1, 1, 2, 1, 1, 1, 2, 1])

    def test_joined_note_does_not_claim_a_tie(self):
        note = self.run_()[0]["vocalLines"]["high"]["notes"][7]
        self.assertEqual(note, dict(at=24, pitch=64, ticks=4))
        self.e["decisions"] = [d for d in self.e["decisions"] if d["id"] != "hold-ya"]
        high = self.run_()[0]["vocalLines"]["high"]
        self.assertEqual((len(high["notes"]), high["syllables"][5]["notes"]), (10, 2))

    def test_open_decisions_stop_or_stay_visible(self):
        self.decide(about="text", status="open", printed="風", question="哪個字？", where=[dict(HEAD, visits=[1])])
        with self.assertRaisesRegex(Unresolved, "哪個字"):
            self.run_()
        self.e["decisions"][-1].update(about="lang")
        del self.e["decisions"][-1]["printed"]
        lines, _, _, report = self.run_()
        self.assertEqual(lines["vocalLines"]["high"]["syllables"][0]["lang"], "und")
        self.assertIn("x", [p["id"] for p in report["pending"]])

    def test_bad_decisions(self):
        for change, message in (
                (dict(about="text", printed="雨", value="霜"), "prints"),
                (dict(about="reading", value="a", where=[dict(HEAD, at=1)]), "0 notes match"),
                (dict(about="reading", value="a", where=[dict(HEAD, visits=[3])]), "sung 2 times"),
                (dict(about="reading", value="a", basis="reference"), "reference"),
                (dict(about="reading", value="a", status="provisional"), "question"),
                (dict(about="reading", value="a", note="?"), "unexpected")):
            self.setUp()
            self.decide(**change)
            with self.subTest(change), self.assertRaisesRegex(ValueError, message):
                self.run_()

    def test_conflict(self):
        self.decide(about="reading", value="a")
        self.decide(id="y", about="reading", value="b", where=[dict(HEAD, visits=[2])])
        with self.assertRaisesRegex(ValueError, "conflicts"):
            self.run_()

    def test_another_score_is_refused(self):
        with self.assertRaisesRegex(ValueError, "another score"):
            derive(XML + b" ", EDITION)

    def test_chord_needs_a_choice(self):
        self.parts = {"low": [dict(part="P2", staff=1, layer=1)]}
        del self.e["instruments"]
        self.e["decisions"] = []
        with self.assertRaisesRegex(ValueError, "chord"):
            self.run_()

    def test_missing_words_are_not_invented(self):
        del self.parts["low"][0]["wordsFrom"]
        with self.assertRaisesRegex(Unresolved, "no word after a rest"):
            self.run_()

    def test_broken_tie(self):
        with self.assertRaisesRegex(ValueError, "tie"):
            self.run_(self.edit(b'<tie type="stop"/>', b''))

    def test_duplicate_measure_numbers_do_not_matter(self):
        self.assertEqual(self.run_(XML.replace(b'measure number="1"', b'measure number="2"'))[0], self.run_()[0])

    def test_result_does_not_depend_on_exported_divisions(self):
        import re
        xml = re.sub(rb"<(divisions|duration)>(\d+)<", lambda m: b"<%s>%d<" % (m[1], 3 * int(m[2])), XML)
        self.assertEqual(self.run_(xml)[:3], self.run_()[:3])
        self.e["ticksPerQuarter"] = 1
        with self.assertRaisesRegex(ValueError, "notes match|fit"):
            self.run_()

    def test_result_survives_voice_renumbering(self):
        xml = (HERE / "examples/authoring-divisi.musicxml").read_bytes()
        self.e = json.loads((HERE / "tests/expanded-divisi.json").read_bytes())
        self.parts = parts(self.e)
        before = derive(xml, self.e)
        changed = xml.replace(b"<voice>3<", b"<voice>5<")
        self.assertEqual(derive(changed, dict(self.e, scoreSha256=hashlib.sha256(changed).hexdigest()))[:3], before[:3])
        lines = before[0]["vocalLines"]
        self.assertEqual([m["visit"] for m in before[0]["measures"]], [1, 1, 1, 2, 2, 3, 3])
        self.assertEqual("".join(s["text"] for s in lines["route-a"]["syllables"]), "小河流啊一聲啊海天啊")
        self.assertEqual([s.get("reading") for s in lines["route-a"]["syllables"] if s["text"] == "海"], ["hǎi"])
        self.assertEqual(lines["route-c"]["syllables"], lines["route-d"]["syllables"])
        self.assertEqual([n["pitch"] for n in lines["route-c"]["notes"][:3]], [52, 43, 48])

    def test_layer_change_inside_a_measure(self):
        self.e["decisions"] = []
        solo, own = dict(part="P1", staff=1, layer=1), self.parts["low"][0]
        cut, back = dict(measure=1, at=4), dict(measure=2)
        self.parts = {"duty": [dict(own, until=cut, visits=[2]), dict(solo, **{"from": cut}, until=back, visits=[2]),
                                    dict(own, **{"from": back}), dict(own, until=back, visits=[1])]}
        line = self.run_()[0]["vocalLines"]["duty"]
        self.assertEqual([n["pitch"] for n in line["notes"]], [48, 48, 48, 55, 48, 48, 64, 48, 48])
        self.assertEqual(self.run_()[3]["unsungLayers"], [])
        cut["at"] = 2       # both layers share the upper words, so the word simply goes on
        self.assertEqual([n["pitch"] for n in self.run_()[0]["vocalLines"]["duty"]["notes"]][4:6], [48, 62])
        borrowed = own.pop("wordsFrom")
        for s in self.parts["duty"]:
            s.pop("wordsFrom", None)
        with self.assertRaisesRegex(Unresolved, "middle of a word"):
            self.run_()
        for s in self.parts["duty"]:
            if s["layer"] == 2:
                s["wordsFrom"] = borrowed
        cut["at"] = 3
        with self.assertRaisesRegex(ValueError, "middle of this note"):
            self.run_()
        cut["at"] = 8
        with self.assertRaisesRegex(ValueError, "no such place"):
            self.run_()

    def sketch(self, upper, lower=()):
        """One measure. Each note is (ticks, pitch letters, word or None, extended)."""
        def voice(number, notes):
            out = ""
            for ticks, letters, word, more in notes:
                for i, letter in enumerate(letters):
                    lyric = (f"<lyric><text>{word}</text>{'<extend/>' if more else ''}</lyric>"
                             if word and not i else "")
                    out += (f"<note>{'<chord/>' if i else ''}<pitch><step>{letter}</step><octave>4</octave></pitch>"
                            f"<duration>{ticks}</duration><voice>{number}</voice>{lyric}</note>")
            return out
        size = sum(n[0] for n in upper)
        back = f"<backup><duration>{size}</duration></backup>" if lower else ""
        xml = ("<score-partwise><part-list><score-part id='P1'><part-name>V</part-name></score-part></part-list>"
               "<part id='P1'><measure number='1'><attributes><divisions>1</divisions></attributes>"
               f"{voice(1, upper)}{back}{voice(2, lower)}</measure></part></score-partwise>").encode()
        self.e.update(ticksPerQuarter=1, decisions=[])
        for name in ("order", "instruments"):
            self.e.pop(name, None)
        return xml

    def test_annotations_in_lyric_rows_need_an_explicit_order(self):
        xml = self.sketch([(1, "D", "雨", False)], [(1, "C", None, False)])
        xml = xml.replace(b"</measure>", b'<barline location="right"><repeat direction="backward"/></barline></measure>')
        for rows, passes, words, skipped in (
                (["yǔ"], [1, 1], ["雨", "雨"], ["2"]),
                (["yǔ", "霧", "wù"], [1, 3], ["雨", "霧"], ["2", "4"])):
            extra = "".join(f'<lyric number="{i}"><text>{text}</text></lyric>' for i, text in enumerate(rows, 2))
            numbered = xml.replace(b"</lyric>", b"</lyric>" + extra.encode())
            self.e.pop("order", None)
            automatic, _, _, warnings = self.run_(numbered)
            self.assertEqual([s["text"] for s in automatic["vocalLines"]["low"]["syllables"]], ["雨", "yǔ"])
            self.assertNotIn("2", warnings["unsungLyrics"])
            self.e["order"] = [{"first": 1, "last": 1, "lyricPass": p} for p in passes]
            chosen, _, _, report = self.run_(numbered)
            self.assertEqual(report["unsungLyrics"], {number: [1] for number in skipped})
            for line in chosen["vocalLines"].values():
                self.assertEqual(line["syllables"], [dict(text=t, lang="cmn", notes=1) for t in words])

    def test_unconfirmed_reading_stays_out_of_the_sung_text(self):
        xml = self.sketch([(1, "D", "雨", False)], [(1, "C", None, False)])
        self.decide(about="reading", status="open", question="照拼音唱嗎？", routes=["low"])
        lines, _, _, report = self.run_(xml)
        self.assertEqual(report["pending"], self.e["decisions"])
        for line in lines["vocalLines"].values():
            self.assertEqual(line["syllables"], [dict(text="雨", lang="cmn", notes=1)])

    def test_lyric_numbers_must_be_unique_before_selecting_a_pass(self):
        xml = self.sketch([(1, "D", "a", False)], [(1, "C", None, False)])
        self.decide(about="text", printed="a", value="c")
        for attrs in (b"", b' number="1"', b' number="1" time-only="2"'):
            other = b"<lyric" + attrs + b"><text>b</text></lyric>"
            with self.assertRaisesRegex(ValueError, "two lyrics numbered 1"):
                self.run_(xml.replace(b"</lyric>", b"</lyric>" + other))
        no_text = xml.replace(b"</lyric>", b"</lyric><lyric><extend/></lyric>")
        self.assertEqual(self.run_(no_text)[0], self.run_(xml)[0])

    def test_explicit_pass_comes_before_lyric_number(self):
        xml = self.sketch([(1, "D", "a", False)])
        self.parts = {"x": [dict(part="P1", staff=1, layer=1)]}
        self.e["orderBasis"] = "editor"
        self.e["order"] = [{"first": 1, "last": 1, "lyricPass": n} for n in (2, 1, 3)]
        extra = b'<lyric number="2" time-only="1, 3"><text>b</text></lyric>'
        timed = xml.replace(b"</note>", extra + b"</note>")
        result = self.run_(timed)[0]["vocalLines"]["x"]["syllables"]
        self.assertEqual([s["text"] for s in result], ["a", "b", "b"])
        clash = b'<lyric number="3" time-only="3"><text>c</text></lyric>'
        with self.assertRaisesRegex(Unresolved, "pass 3"):
            self.run_(timed.replace(b"</note>", clash + b"</note>"))

    def test_missing_verse_is_not_an_invitation_to_borrow(self):
        xml = self.sketch([(1, "G", "a", False)], [(1, "C", "b", False)])
        missing = xml.replace(b"<lyric><text>b", b'<lyric number="2"><text>b')
        with self.assertRaisesRegex(Unresolved, "no printed lyric line belongs to lyric pass 1"):
            self.run_(missing)
        self.decide(about="text", value="c", where=[dict(HEAD, layer=2)])
        self.assertEqual(self.run_(missing)[0]["vocalLines"]["low"]["syllables"][0]["text"], "c")

    def test_chord_notes_count_from_the_top(self):
        xml = self.sketch([(1, "CEG", "a", False), (1, "CE", "b", False), (1, "D", "c", False)])
        one = dict(part="P1", staff=1, layer=1)
        self.parts = {"top": [dict(one, chord=1)], "mid": [dict(one, chord=2)], "low": [dict(one, chord="lowest")]}
        lines = self.run_(xml)[0]["vocalLines"]
        self.assertEqual({k: [n["pitch"] for n in v["notes"]] for k, v in lines.items()},
                         dict(top=[67, 64, 62], mid=[64, 60, 62], low=[60, 60, 62]))
        for bad in (3, 0, True, "middle"):
            self.parts = {"x": [dict(one, chord=bad)]}
            with self.assertRaises(ValueError):
                self.run_(xml)

    def test_a_borrowed_word_is_not_stretched_over_the_next(self):
        lower = [(2, "C", None, False), (1, "D", None, False)]
        row = dict(part="P1", staff=1, layer=2, wordsFrom=dict(part="P1", staff=1, layer=1))
        self.parts = {"x": [row]}
        xml = self.sketch([(1, "E", "a", True), (1, "F", None, False), (1, "G", None, False)], lower)
        self.assertEqual([s["notes"] for s in self.run_(xml)[0]["vocalLines"]["x"]["syllables"]], [2])
        xml = self.sketch([(1, "E", "a", True), (1, "F", "b", True), (1, "G", None, False)], lower)
        with self.assertRaisesRegex(Unresolved, "began in between"):
            self.run_(xml)

    def shared(self, first_tie=True):
        """Two voices merge on E: the lower one holds it, the upper one arrives from G."""
        self.sketch([(1, "G", None, False)])
        note = lambda step, voice, extra="": (f"<note><pitch><step>{step}</step><octave>4</octave></pitch><duration>1"
                                             f"</duration>{extra}<voice>{voice}</voice><lyric><text>a</text></lyric></note>")
        start = '<tie type="start"/>' if first_tie else ""
        last = note("E", 1, '<tie type="stop"/>').replace("<lyric><text>a</text></lyric>", "")
        one = lambda v, **k: dict(part="P1", staff=1, layer=v, **k)
        self.parts = {"up": [one(1)], "low": [one(2, until=dict(measure=1, at=1)),
                                                 one(1, **{"from": dict(measure=1, at=1)})]}
        return ("<score-partwise><part-list><score-part id='P1'><part-name>V</part-name></score-part></part-list>"
                "<part id='P1'><measure number='1'><attributes><divisions>1</divisions></attributes>"
                f"{note('G', 1)}<backup><duration>1</duration></backup>{note('E', 2, start)}{last}"
                "</measure></part></score-partwise>").encode()

    def test_one_singer_holds_while_another_arrives(self):
        xml = self.shared()
        for s in self.parts["low"]:
            s["wordsFrom"] = dict(part="P1", staff=1, layer=1)
        self.parts["low"][0].pop("wordsFrom")
        lines, _, _, report = self.run_(xml)
        self.assertEqual([len(lines["vocalLines"][k]["notes"]) for k in ("up", "low")], [2, 1])
        self.assertEqual([(t["end"], t["route"]) for t in report["tiesHeldByOthers"]], [("stop", "up")])

    def test_a_tie_nobody_holds_is_refused(self):
        xml = self.shared()
        del self.parts["low"]
        with self.assertRaisesRegex(ValueError, "nothing to hold over from"):
            self.run_(xml)
        xml = self.shared(first_tie=False)
        with self.assertRaisesRegex(ValueError, "nothing to hold over from"):
            self.run_(xml)

    def test_passages_replace_the_usual_layer(self):
        xml = self.sketch([(1, "G", "a", False), (1, "G", "b", False), (1, "G", "c", False), (1, "G", "d", False)],
                          [(1, "C", "w", False), (1, "C", "x", False), (1, "C", "y", False), (1, "C", "z", False)])
        up, low = dict(part="P1", staff=1, layer=1), dict(part="P1", staff=1, layer=2)
        point = lambda at: dict(measure=1, at=at)
        rest = {"from": point(3), "until": "end", "tacet": True, "visits": "all"}
        self.parts = {"base": dict(notesFrom=up, passages=[{"from": point(1), "until": point(2), "notesFrom": low}])}
        self.routes = {"x": dict(vocalPart="base", basis="score", passages=[rest])}
        self.assertEqual(self.run_(xml)[0]["vocalLines"]["x"]["notes"],
                         [dict(at=0, pitch=67, ticks=1), dict(at=1, pitch=60, ticks=1), dict(at=2, pitch=67, ticks=1)])
        for bad in (dict(rest, vocalPart="base"), {"from": point(3)}, dict(rest, tacet=False), dict(rest, visits=[1], sing=1)):
            self.routes["x"]["passages"] = [bad]
            with self.assertRaises(ValueError):
                self.run_(xml)

    def test_a_part_without_notes_is_not_an_instrument(self):
        xml = self.edit(b"</part-list>", b'<score-part id="P9"><part-name>Empty</part-name></score-part></part-list>')
        part = XML[XML.index(b'<part id="P1"'):XML.index(b"</part>") + 7]
        import re
        silent = re.sub(rb"<note>.*?</note>", lambda m: b"<forward>" + re.search(
            rb"<duration>\d+</duration>", m[0])[0] + b"</forward>" if b"<chord/>" not in m[0] else b"", part, flags=re.S)
        xml = xml.replace(b"</score-partwise>", silent.replace(b'id="P1"', b'id="P9"', 1) + b"</score-partwise>")
        _, instruments, _, report = self.run_(xml)
        self.assertNotIn("P9", instruments["parts"])
        self.assertEqual(report["emptyParts"], {"P9": "Empty"})

    def test_roles_are_written_not_guessed(self):
        self.assertEqual(list(self.run_()[1]["parts"]), ["P2"])
        del self.e["instruments"]
        _, instruments, _, report = self.run_()
        self.assertEqual((instruments["parts"], list(report["unassignedParts"])), ({}, ["P2"]))
        for part, message in (("P1", "is sung"), ("P8", "no part")):
            self.e["instruments"] = [part]
            with self.assertRaisesRegex(ValueError, message):
                self.run_()

    def borrowed(self, **row):
        """x and y both sing the word printed over the upper voice."""
        xml = self.sketch([(1, "G", "a", False), (1, "G", "b", False)], [(1, "C", None, False), (1, "C", None, False)])
        up = dict(part="P1", staff=1, layer=1)
        self.parts = {"x": [up], "y": [dict(part="P1", staff=1, layer=2, wordsFrom=up)]}
        self.decide(**dict(dict(about="text", printed="b", value="c", where=[dict(HEAD, at=1)]), **row))
        return xml

    def test_a_correction_follows_the_words_to_borrowers(self):
        texts = lambda xml: {k: [s["text"] for s in v["syllables"]] for k, v in self.run_(xml)[0]["vocalLines"].items()}
        self.assertEqual(texts(self.borrowed()), dict(x=["a", "c"], y=["a", "c"]))
        self.assertEqual(texts(self.borrowed(routes=["y"])), dict(x=["a", "b"], y=["a", "c"]))
        xml = self.borrowed()
        self.decide(id="z", about="text", value="d", routes=["y"], where=[dict(HEAD, layer=2, at=1)])
        with self.assertRaisesRegex(ValueError, "both settle"):
            self.run_(xml)

    def test_a_decision_nobody_uses_is_refused(self):
        xml = self.borrowed(routes=["x"], printed=None, where=[dict(HEAD, layer=2, at=1)])
        del self.e["decisions"][0]["printed"]
        with self.assertRaisesRegex(ValueError, "nothing it could apply to"):
            self.run_(xml)

    def test_the_printed_word_is_checked_on_each_pass(self):
        """The second lyric line does not make its word correct for the first pass."""
        self.decide(about="text", printed="去", value="回", where=[dict(HEAD, at=4, visits=[1])])
        with self.assertRaisesRegex(ValueError, "on visit 1"):
            self.run_()

    def test_slips_do_not_turn_into_silence(self):
        up = dict(part="P1", staff=1, layer=1)
        point = lambda measure, at=0: dict(measure=measure, at=at)
        low = {"notesFrom": dict(up, layer=2)}
        for line, message in (
                (dict(notesFrom=dict(up, layer=8)), "no notes in part"),
                (dict(notesFrom=up, wordsFrom=dict(up, part="P7")), "no notes in part"),
                (dict(notesFrom=up, passages=[low | {"from": point(9)}]), "no such place"),
                (dict(notesFrom=up, passages=[low | {"from": point(3), "until": point(2)}]), "empty passage"),
                (dict(notesFrom=up, passages=[low | {"from": point(3), "visits": [2]}]), "never sung on visit")):
            self.parts = {"x": line}
            with self.subTest(line), self.assertRaisesRegex(ValueError, message):
                self.run_()
        self.setUp()
        change = {"from": point(1), "until": "end", "visits": [1], "vocalPart": "high"}
        self.routes = {name: dict(vocalPart=name, basis="score") for name in self.parts}
        for at, visits, message in ((99, "all", "no such place"), (0, [5], "never sung on visit")):
            self.routes["low"]["passages"] = [dict(change, **{"from": point(1, at), "visits": visits})]
            with self.assertRaisesRegex(ValueError, message):
                self.run_()
        self.routes["low"]["passages"] = [change] * 2
        with self.assertRaisesRegex(ValueError, "assigned twice"):
            self.run_()

    def test_what_lines_cannot_hold_is_refused(self):
        self.parts = {"x": [dict(part="P1", staff=1, layer=1)]}
        xml = self.sketch([(1, "G", "a", False)])
        with self.assertRaisesRegex(ValueError, "between semitones"):
            self.run_(xml.replace(b"</step>", b"</step><alter>0.5</alter>"))
        two = xml.replace(b"<text>a</text>", b"<text>a</text><elision/><text>b</text>")
        with self.assertRaisesRegex(Unresolved, "several syllables"):
            self.run_(two)
        self.decide(about="text", printed="a\u203fb", value="ab")
        self.assertEqual(self.run_(two)[0]["vocalLines"]["x"]["syllables"][0]["text"], "ab")

    def test_a_line_named_like_a_group_stays_apart(self):
        voice = self.parts["high"][0]
        self.e["decisions"] = []
        self.parts = {name: [dict(voice)] for name in ("a+b", "other")}
        self.routes = {name: dict(vocalPart=group, basis="score") for name, group in
                       (("a", "a+b"), ("b", "a+b"), ("a+b", "other"))}
        names = [line["groups"][0]["group"] for line in self.run_()[0]["vocalLines"].values()]
        self.assertEqual(names[0], names[1])
        self.assertNotEqual(names[0], names[2])

    def test_a_corrected_word_keeps_its_printed_language(self):
        xml = self.borrowed().replace(b"<text>b</text>", b'<text xml:lang="it">b</text>')
        self.assertEqual([v["syllables"][1]["lang"] for v in self.run_(xml)[0]["vocalLines"].values()], ["it", "it"])
        self.decide(id="z", about="lang", value="la", routes=["y"], where=[dict(HEAD, at=1)])
        self.assertEqual([v["syllables"][1]["lang"] for v in self.run_(xml)[0]["vocalLines"].values()], ["it", "la"])

    def test_printed_ties_need_no_join(self):
        self.e["decisions"] = []
        self.run_()
        tied = [h for h in self.run_()[2]["high"] if len(h) > 1][0][1]
        self.decide(about="join", value=True, where=[{k: tied[k] for k in ("part", "measure", "staff", "layer", "at")}
                                                     | {"visits": [tied["visit"]]}])
        with self.assertRaisesRegex(ValueError, "already tied"):
            self.run_()

    def second_part(self, xml, change=lambda part: part):
        """Copy the only part as P9."""
        start, end = xml.index(b"<part id="), xml.index(b"</part>") + 7
        part = xml[start:end]
        copied = change(part.replace(part[:part.index(b">")], b'<part id="P9"', 1))
        return xml[:end] + copied + xml[end:]

    def test_parts_have_to_agree(self):
        self.parts = {"x": [dict(part="P1", staff=1, layer=1)]}
        again = b'<barline location="right"><repeat direction="backward" times="%d"/></barline></measure>'
        plain = self.sketch([(1, "G", "a", False)])
        twice = plain.replace(b"</measure>", again % 2)
        count = lambda xml: len(self.run_(xml)[0]["measures"])
        self.assertEqual(count(self.second_part(twice)), 2)
        self.assertEqual(count(self.second_part(twice, lambda p: p.replace(again % 2, b"</measure>"))), 2)
        odd = self.second_part(twice, lambda p: p.replace(again % 2, again % 3))
        with self.assertRaisesRegex(ValueError, "disagree on repeats"):
            self.run_(odd)
        self.e["order"] = [{"first": 1, "last": 1, "lyricPass": 1}]
        self.assertEqual(count(odd), 1)
        for change, message in (
                (lambda p: p.replace(b'"P9"', b'"P1"'), "two parts are called"),
                (lambda p: p.replace(b"</measure>", b'</measure><measure number="2"/>'), "has 1 measures, P9 has 2"),
                (lambda p: p.replace(b"</measure>", b"<forward><duration>1</duration></forward></measure>"),
                 "measure 1 has")):
            with self.assertRaisesRegex(ValueError, message):
                self.run_(self.second_part(plain, change))

    def test_signs_outside_directions_are_reported(self):
        self.parts = {"x": [dict(part="P1", staff=1, layer=1)]}
        xml = self.sketch([(1, "G", "a", False)])
        busy = (xml.replace(b"</attributes>", b'</attributes><sound tempo="90" dynamics="100"/>', 1)
                .replace(b"</measure>", b'<barline location="right"><fermata/></barline></measure>')
                .replace(b"<lyric", b"<notehead>x</notehead><lyric"))
        self.assertEqual(self.run_(busy)[3]["notCarriedOver"],
                         {"fermata": [1], "notehead": [1], "sound dynamics": [1], "sound tempo": [1]})
        with self.assertRaisesRegex(ValueError, "jumps"):
            self.run_(busy.replace(b"<fermata/>", b"<segno/>"))

    def test_tremolos_and_signs_on_rests_are_named(self):
        self.parts = {"x": [dict(part="P1", staff=1, layer=1)]}
        xml = self.sketch([(1, "G", "a", False), (1, "G", "b", False)])
        first, second = [b"<notations><ornaments><tremolo type=\"%s\">3</tremolo></ornaments></notations><lyric" % t
                         for t in (b"start", b"stop")]
        a, b, c = xml.split(b"<lyric")
        rest = (b"<note><rest/><duration>1</duration><voice>1</voice>"
                b"<notations><fermata/></notations></note></measure>")
        lines, _, _, report = self.run_((a + first + b + second + c).replace(b"</measure>", rest))
        self.assertEqual(report["notCarriedOver"], {"fermata": [1]})
        self.assertEqual([n["heads"][0]["marks"] for n in lines["vocalLines"]["x"]["notes"]],
                         [[{"other": "tremolo start 3"}], [{"other": "tremolo stop 3"}]])

    def test_articulations_reach_lines_but_not_instruments(self):
        xml = self.sketch([(1, "G", "a", False)])
        xml = xml.replace(b"<lyric", b"<notations><articulations><staccato/><accent/></articulations></notations><lyric")
        self.parts = {"x": [dict(part="P1", staff=1, layer=1)]}
        self.assertEqual(self.run_(xml)[3]["notCarriedOver"], {})
        self.e["instruments"] = ["P9"]
        self.assertEqual(self.run_(self.second_part(xml))[3]["notCarriedOver"], {"accent": [1], "staccato": [1]})

    def test_printed_caesura_belongs_to_one_part_even_across_visits(self):
        self.parts = {"x": [dict(part="P1", staff=1, layer=1)]}
        xml = self.sketch([(1, "C", "a", False), (2, "D", "b", False)])
        xml = self.second_part(xml.replace(b"</measure>", b'<barline location="right">'
                                                   b'<repeat direction="backward"/></barline></measure>'))
        self.e["instruments"] = ["P9"]
        plain = self.run_(xml)
        self.assertNotIn("pauseAndBreathMarks", plain[3])
        pause = b"<articulations><caesura>short</caesura></articulations>"
        for signs in (pause + b"<fermata/>", b"<fermata/>" + pause):
            with self.subTest(signs=signs):
                marked = xml.replace(b"<lyric", b"<notations>" + signs + b"</notations><lyric", 1)
                actual = self.run_(marked)
                expected = copy.deepcopy(plain[0])
                for j in (0, 2):
                    note = expected["vocalLines"]["x"]["notes"][j]
                    note["heads"] = [dict(ticks=note.pop("ticks"), marks=[{"other": "caesura"}])]
                self.assertEqual(actual[0], expected)
                self.assertEqual(actual[1:3], plain[1:3])
                self.assertEqual(actual[3]["notCarriedOver"], {"fermata": [1]})
                sources = actual[3]["sourceMarks"]
                self.assertEqual([(s["visit"], s["expandedAt"], s["other"]) for s in sources
                                  if s["category"] == "articulations"],
                                 [(1, 0, "caesura"), (2, 3, "caesura")])
                self.assertEqual(actual[3]["pauseAndBreathMarks"], [
                    dict(part="P1", measure=1, note=1, staff=1, layer=1, at=0, ticks=1,
                         kind="caesura", shape="short")])
                self.assertEqual([row[0]["visit"] for row in actual[2]["x"]], [1, 1, 2, 2])

    def test_pause_after_a_tied_head_does_not_break_the_tie(self):
        self.parts = {"x": [dict(part="P1", staff=1, layer=1)]}
        xml = self.sketch([(1, "F", "a", False), (2, "F", None, False), (1, "G", "b", False)])
        xml = xml.replace(b"<voice>1</voice><lyric", b'<tie type="start"/><voice>1</voice><lyric', 1)
        xml = xml.replace(b"<voice>1</voice></note>", b'<tie type="stop"/><voice>1</voice></note>', 1)
        plain = self.run_(xml)
        marks = b"<notations><articulations><caesura/></articulations></notations>"
        actual = self.run_(xml.replace(b"<voice>1</voice></note>", b"<voice>1</voice>" + marks + b"</note>"))
        expected = copy.deepcopy(plain[0])
        expected["vocalLines"]["x"]["notes"][0]["heads"][-1]["marks"] = [{"other": "caesura"}]
        self.assertEqual(actual[0], expected)
        self.assertEqual(actual[1:3], plain[1:3])
        self.assertEqual(len(actual[2]["x"][0]), 2)
        self.assertEqual(actual[3]["pauseAndBreathMarks"], [
            dict(part="P1", measure=1, note=2, staff=1, layer=1, at=1, ticks=2, kind="caesura")])

    def test_breath_is_not_a_pause_or_an_excuse_to_drop_an_unhandled_mark(self):
        self.parts = {"x": [dict(part="P1", staff=1, layer=1)]}
        xml = self.sketch([(1, "C", "a", False), (2, "D", "b", False)])
        kept = (b"<scoop/><accent/><staccato/><other-articulation>caesura</other-articulation><falloff/>")
        pattern = b"<notations><articulations>%s</articulations></notations><lyric"
        plain = self.run_(xml.replace(b"<lyric", pattern % kept, 1))
        both = b"<caesura/><breath-mark>tick</breath-mark>"
        actual = self.run_(xml.replace(b"<lyric", pattern % (both + kept), 1))
        expected = copy.deepcopy(plain[0])
        expected["vocalLines"]["x"]["notes"][0]["heads"][0]["marks"][:0] = [
            {"other": "caesura"}, {"other": "breath-mark"}]
        self.assertEqual(actual[0], expected)
        self.assertEqual(actual[1:3], plain[1:3])
        first = actual[0]["vocalLines"]["x"]["notes"][0]
        self.assertEqual(first["heads"][0]["marks"],
                         [{"other": "caesura"}, {"other": "breath-mark"}, "scoop",
                          {"other": "accent"}, "staccato", {"other": "other-articulation caesura"}])
        self.assertEqual(first["fall"], {})
        self.assertEqual(actual[3]["notCarriedOver"], {})
        loc = dict(part="P1", measure=1, note=1, staff=1, layer=1, at=0, ticks=1)
        self.assertEqual(actual[3]["pauseAndBreathMarks"],
                         [dict(loc, kind="caesura"), dict(loc, kind="breath-mark", shape="tick")])

    def test_each_printed_mark_has_a_location_including_instruments_and_rests(self):
        self.parts = {"x": [dict(part="P1", staff=1, layer=1)]}
        xml = self.sketch([(1, "A", "a", False), (1, "B", "b", False)])
        self.e["instruments"] = ["P9"]
        def marked(part):
            rest = (b"<note><rest/><duration>1</duration><voice>1</voice><staff>2</staff>"
                    b"<notations><articulations><breath-mark/></articulations></notations></note>")
            start = part.index(b"<note>", part.index(b"</note>"))
            end = part.index(b"</note>", start) + len(b"</note>")
            return ((part[:start] + rest + part[end:]).replace(b"<lyric", b"<notations><articulations><caesura/><caesura/>"
                             b"</articulations></notations><lyric", 1))
        result = self.run_(self.second_part(xml, marked))
        self.assertEqual(result[3]["notCarriedOver"], {"caesura": [1], "breath-mark": [1]})
        first = dict(part="P9", measure=1, note=1, staff=1, layer=1, at=0, ticks=1, kind="caesura")
        self.assertEqual(result[3]["pauseAndBreathMarks"], [
            first, first, dict(first, kind="breath-mark", note=2, at=1, crossStaff=2)])

    def test_other_articulation_keeps_literal_text_and_symbol_identity(self):
        self.parts = {"x": [dict(part="P1", staff=1, layer=1)]}
        plain = self.sketch([(1, "C", "a", False)])
        marks = """<notations><articulations>
          <other-articulation> e\u0301 &amp; 雨 </other-articulation>
          <other-articulation> e\u0301 &amp; 雨 </other-articulation>
          <other-articulation smufl="articStressAbove">停</other-articulation>
          <other-articulation smufl="articStressAbove"/>
          <other-articulation>staccato</other-articulation>
          <strong-accent type="up"/><strong-accent type="down"/>
          <staccato/>
        </articulations></notations>""".encode()
        xml = plain.replace(b"<lyric", marks + b"<lyric")
        self.e["instruments"] = ["P9"]
        result = self.run_(self.second_part(xml))
        actual = result[0]["vocalLines"]["x"]["notes"][0]["heads"][0]["marks"]
        self.assertEqual(actual, [
            {"other": "other-articulation  e\u0301 & 雨 "},
            {"other": "other-articulation  e\u0301 & 雨 "},
            {"other": "other-articulation[articStressAbove] 停"},
            {"other": "other-articulation[articStressAbove]"},
            {"other": "other-articulation staccato"},
            {"other": "strong-accent up"}, {"other": "strong-accent down"}, "staccato"])
        self.assertEqual(result[3]["notCarriedOver"], {
            "other-articulation": [1], "strong-accent": [1], "staccato": [1]})

    def test_nested_notation_cannot_pass_as_an_empty_pause(self):
        self.parts = {"x": [dict(part="P1", staff=1, layer=1)]}
        plain = self.sketch([(1, "C", "a", False)])
        for name in ("caesura", "breath-mark", "other-articulation"):
            marks = (f"<notations><articulations><{name}><accent/></{name}>"
                     "</articulations></notations>").encode()
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, name):
                self.run_(plain.replace(b"<lyric", marks + b"<lyric"))

    def test_transposing_applies_to_the_whole_part_or_is_refused(self):
        self.parts = {"x": [dict(part="P1", staff=1, layer=1)]}
        xml = self.sketch([(1, "G", "a", False)])
        pitch = lambda extra: self.run_(xml.replace(b"</attributes>", extra + b"</attributes>"))[0][
            "vocalLines"]["x"]["notes"][0]["pitch"]
        self.assertEqual(pitch(b"<transpose><chromatic>-2</chromatic></transpose>"), pitch(b"") - 2)
        for extra in (b'<transpose number="2"><chromatic>2</chromatic></transpose>',
                      b"<transpose><chromatic>0</chromatic><double/></transpose>",
                      b"<transpose><chromatic>0.5</chromatic></transpose>"):
            with self.subTest(extra), self.assertRaisesRegex(ValueError, "not supported"):
                pitch(extra)

    def test_played_settings_and_drawn_ties_are_named(self):
        self.parts = {"x": [dict(part="P1", staff=1, layer=1)]}
        xml = self.sketch([(1, "G", "a", False)])
        xml = xml.replace(b"<note>", b'<note dynamics="76" attack="1" pizzicato="yes" print-object="no" default-x="3">')
        report = lambda mark: set(self.run_(xml.replace(b"<lyric", mark + b"<lyric"))[3]["notCarriedOver"])
        plain = {"note dynamics", "note attack", "note pizzicato", "hidden note"}
        self.assertEqual(report(b""), plain)
        for kind in (b"let-ring", b"start"):
            self.assertEqual(report(b'<notations><tied type="%s"/></notations>' % kind),
                             plain | {"tied " + kind.decode()})

    def test_an_order_that_skips_something_is_not_guessed(self):
        def order(*rows):
            return [i for i, _ in play_order([dict(dict(forward=False, backward=0, ending=None, jump=False), **r)
                                              for r in rows], None)]
        start, first = dict(forward=True), dict(backward=2, ending=[1])
        self.assertEqual(order(start, first, dict(ending=[2]), {}), [1, 2, 1, 3, 4])
        for times in (2, 3):      # the ending numbers count the turns, times is optional there
            self.assertEqual(order(start, dict(backward=times, ending=[1, 2]), dict(ending=[3])), [1, 2, 1, 2, 1, 3])
        self.assertEqual(order(start, first, dict(backward=2, ending=[2]), dict(ending=[3])), [1, 2, 1, 3, 1, 4])
        for rows, message in (
                ((start, first, dict(ending=[0])), "endings do not match"),
                ((start, first, dict(ending=[3])), "endings do not match"),
                ((start, dict(ending=[1]), dict(ending=[2])), "endings do not match"),
                ((start, first, dict(ending=[2]), {}, dict(backward=2)), "measure 5: this repeat has no start"),
                ((start, first, dict(ending=[2]), {}, dict(backward=3)), "measure 5: this repeat has no start"),
                ((start, start, dict(backward=2), dict(backward=2)), "measure 1: nothing goes back"),
                (({}, start, {}), "measure 2: nothing goes back"),
                ((start, dict(backward=3, ending=[1]), dict(ending=[2])), "endings do not match"),
                ((start, first), "nothing follows"),
                (({}, dict(backward=99999)), "do not end"),
                ((start, first, dict(ending=[2, 3])), "endings do not match")):
            with self.subTest(rows), self.assertRaisesRegex(ValueError, message):
                order(*rows)

    def test_every_small_order_agrees_with_a_walk_through_the_signs(self):
        """Follow the signs one measure at a time, and require every sign to be used."""
        from itertools import product

        def turns(shape, i):
            """How often the stretch that ends at this repeat sign is sung."""
            if not shape[i - 1]["ending"]:
                return shape[i - 1]["backward"]
            low = high = i - 1
            while low and shape[low - 1]["ending"] and not shape[low]["forward"]:
                low -= 1
            while high + 1 < len(shape) and shape[high + 1]["ending"] and not shape[high + 1]["forward"]:
                high += 1
            return max(n for r in shape[low:high + 1] for n in r["ending"]) + bool(shape[high]["backward"])

        def walk(shape):
            order, start, turn, i = [], 1, 1, 1
            while i <= len(shape):
                row = shape[i - 1]
                if row["forward"] and i != start:
                    start, turn = i, 1
                if row["ending"] and turn not in row["ending"]:
                    i += 1
                    continue
                order.append((i, turn))
                if row["backward"] and turn < turns(shape, i):
                    i, turn = start, turn + 1
                    continue
                if row["backward"] and not (i < len(shape) and shape[i]["ending"]):
                    start, turn = i + 1, 1
                i += 1
            return order

        rows = [dict(forward=f, backward=b, ending=e, jump=False) for f in (False, True)
                for b in (0, 2, 3) for e in (None, [1], [2], [3], [1, 2], [2, 3])]
        accepted = 0
        for size in (1, 2, 3):
            for shape in product(rows, repeat=size):
                try:
                    order = play_order(shape, None)
                except ValueError:
                    continue
                accepted += 1
                self.assertEqual(order, walk(shape), shape)
                self.assertEqual({i for i, _ in order}, set(range(1, size + 1)), shape)
                for i, row in enumerate(shape, 1):
                    self.assertLessEqual({(i, n) for n in row["ending"] or ()}, set(order), shape)
        self.assertGreater(accepted, 100)

    def test_repeat_signs_belong_at_the_edges_of_a_measure(self):
        self.parts = {"x": [dict(part="P1", staff=1, layer=1)]}
        xml = self.sketch([(1, "G", "a", False), (1, "G", "b", False)])
        back = b'<barline%s><repeat direction="backward"/></barline>'
        ahead = b'<barline%s><repeat direction="forward"/></barline>'
        after, before = (lambda sign: xml.replace(b"</note>", b"</note>" + sign, 1),
                         lambda sign: xml.replace(b"</measure>", sign + b"</measure>"))
        self.assertEqual(len(self.run_(before(back % b""))[0]["measures"]), 2)
        for bad, message in ((after(back % b' location="middle"'), "split the measure"),
                             (after(back % b""), "split the measure"),
                             (after(ahead % b' location="left"'), "split the measure"),
                             (before(ahead % b""), "wrong side"),
                             (before(b'<barline><ending number="1" type="start"/></barline>'), "wrong side")):
            with self.subTest(bad), self.assertRaisesRegex(ValueError, message):
                self.run_(bad)

    def test_what_a_written_order_leaves_out_is_reported(self):
        self.assertEqual((self.run_()[3]["unsungMeasures"], self.run_()[3]["unsungLyrics"]), ([], {}))
        xml = self.sketch([(1, "G", "a", False)]).replace(
            b"</lyric>", b"</lyric><lyric number=\"2\"><text>b</text></lyric>")
        xml = xml.replace(b"</part>", b'<measure number="2"/></part>')
        self.parts = {"x": [dict(part="P1", staff=1, layer=1)]}
        self.e["orderBasis"] = "editor"
        self.e["order"] = [{"first": 1, "last": 1, "lyricPass": 1}]
        report = self.run_(xml)[3]
        self.assertEqual((report["unsungMeasures"], report["unsungLyrics"]), ([2], {"2": [1]}))

    def test_what_nobody_sings_is_reported(self):
        xml = self.sketch([(1, "G", "a", False)]).replace(
            b"</lyric>", b"</lyric><lyric number=\"2\"><text>b</text></lyric>").replace(
            b"</measure>", b'<barline><repeat direction="backward"/></barline></measure>')
        place = dict(part="P1", staff=1, layer=1)
        self.parts = {"x": [dict(place)]}
        report = self.run_(xml)[3]
        self.assertEqual((report["unsungLyrics"], report["unsungNotes"]), ({}, []))
        self.routes = {"x": dict(vocalPart="x", basis="score", passages=[
            {"from": dict(measure=1), "until": "end", "visits": [2], "tacet": True}])}
        report = self.run_(xml)[3]
        self.assertEqual((report["unsungLyrics"], report["unsungNotes"]),
                         ({"2": [1]}, [dict(place, measure=1, visit=2)]))

    def test_borrowed_words_count_as_sung(self):
        xml = self.borrowed()
        del self.parts["x"]
        self.assertEqual(self.run_(xml)[3]["unsungLyrics"], {})

    def test_unusable_numbers_are_refused_plainly(self):
        import re
        self.parts = {"x": [dict(part="P1", staff=1, layer=1)]}
        xml = self.sketch([(1, "G", "a", False)])
        for value, message in ((b"0", "must be positive"), (b"-1", "must be positive")):
            with self.assertRaisesRegex(ValueError, message):
                self.run_(re.sub(rb"<divisions>\d+<", b"<divisions>" + value + b"<", xml))
        with self.assertRaisesRegex(ValueError, "outside MIDI"):
            self.run_(re.sub(rb"<octave>\d<", b"<octave>12<", xml))

    def test_integers_may_be_spelled_with_a_point(self):
        expected = self.run_()
        point = lambda v: ({k: point(x) for k, x in v.items()} if isinstance(v, dict) else
                           [point(x) for x in v] if isinstance(v, list) else
                           float(v) if type(v) is int else v)
        self.e = point(self.e)
        self.assertEqual(json.dumps(self.run_()), json.dumps(expected))

    def test_pending_says_whom_to_ask_about_what(self):
        row, = [p for p in self.run_()[3]["pending"] if p["id"] == "cloud"]
        self.assertEqual((row["routes"], row["basis"], row["value"]), (["low"], "editor", "來"))

    def test_unmarked_melisma_is_reported(self):
        self.parts = {"x": [dict(part="P1", staff=1, layer=1)]}
        for extended in (True, False):
            xml = self.sketch([(1, "E", "a", extended), (1, "F", None, False)])
            entry, = self.run_(xml)[3]["assumedMelismas"]
            self.assertEqual(entry.get("reason"), "missingExtensionStop" if extended else None)

    def test_overlapping_assignments(self):
        self.parts["high"].append(dict(self.parts["high"][0], **{"from": dict(measure=3, at=6)}))
        with self.assertRaisesRegex(ValueError, "assigned twice"):
            self.run_()

    def test_switching_to_a_different_pitch_cannot_finish_a_tie(self):
        xml = (HERE / "examples/authoring-divisi.musicxml").read_bytes()
        self.e = json.loads((HERE / "tests/expanded-divisi.json").read_bytes())
        self.parts = parts(self.e)
        self.e["decisions"] = []
        self.parts = {"x": [dict(part="P1", staff=1, layer=1, until=dict(measure=3)),
                                 dict(part="P1", staff=1, layer=2, **{"from": dict(measure=3)})]}
        with self.assertRaisesRegex(ValueError, "tie"):
            self.run_(xml)

    def test_jumps_need_a_written_order(self):
        xml = self.edit(b"<words>rit.</words>", b"<coda/>")
        with self.assertRaisesRegex(ValueError, "jumps"):
            self.run_(xml)
        self.e["order"] = [dict(zip(("first", "last", "lyricPass"), row))
                           for row in ((1, 2, 1), (1, 1, 2), (3, 3, 2))]
        self.assertEqual(self.run_(xml)[0], self.run_()[0])

    def test_unread_signs_are_reported(self):
        self.assertEqual(self.run_()[3]["notCarriedOver"], {"words": [2]})

    def test_groups_change_within_a_visit(self):
        self.e["decisions"] = []
        self.routes = {name: dict(vocalPart=name, basis="score") for name in self.parts}
        self.routes["low"]["passages"] = [{"from": dict(measure=1, at=2), "until": dict(measure=2),
                                            "visits": [2], "vocalPart": "high"}]
        lines = self.run_()[0]["vocalLines"]
        self.assertEqual(lines["high"]["groups"], [dict(at=0, group="high")])
        self.assertEqual(lines["low"]["groups"],
                         [dict(at=0, group="low"), dict(at=18, group="high"), dict(at=24, group="low")])

    def test_singers_who_differ_cannot_be_grouped(self):
        self.e["decisions"] = []
        del self.parts["low"]
        self.routes = dict.fromkeys(("high", "low"), dict(vocalPart="high", basis="score"))
        self.decide(about="reading", routes=["low"], value="different")
        with self.assertRaisesRegex(ValueError, "disagree"):
            self.run_()

    def test_a_decision_cannot_name_an_unknown_line(self):
        self.decide(about="reading", value="a", routes=["hihg"])
        with self.assertRaisesRegex(ValueError, "unknown route"):
            self.run_()

    def test_plain_repeat_then_next_repeat(self):
        row = lambda **k: dict(dict(forward=False, backward=0, jump=False, ending=None), **k)
        self.assertEqual(play_order([row(backward=2), row(), row(forward=True), row(backward=3)], None),
                         [(1, 1), (1, 2), (2, 1), (3, 1), (4, 1), (3, 2), (4, 2), (3, 3), (4, 3)])


if __name__ == "__main__":
    unittest.main()

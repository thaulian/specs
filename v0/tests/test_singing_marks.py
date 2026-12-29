"""Tests use short invented voices. Editing, checking and performing have different prerequisites."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree as ET

from jsonschema import ValidationError
from directions import check_directions
from score_expansion import derive
from manuscript_fixture import manuscript
from package import pack, read_score, derive_package
from test_word_sources import change, figure
from validate import validate


def rules(**items):
    return dict(format="thaulian.directions/v0.4", **items)


def voice():
    line = dict(groups=[dict(group="chorus", at=0)],
                notes=[dict(at=0, pitch=61, ticks=2), dict(at=2, pitch=65, ticks=3),
                       dict(at=7, pitch=65, ticks=1)],
                syllables=[dict(text="bus", lang="en", notes=2),
                           dict(text="au", lang="fr", notes=1)])
    score = dict(format="thaulian.vocal-lines/v0.1", ticksPerQuarter=2, measures=[dict(source="1", visit=1, ticks=10)],
                 vocalLines=dict(a=line, b=deepcopy(line)))
    validate(score)
    return score


class FinalConsonant(unittest.TestCase):
    def setUp(self):
        self.score = voice()
        self.row = dict(routes=["a"], at=5, suffix="s", ipa="s", basis="practice")

    def test_after_the_final_note_no_added_pitch_or_change_to_another_route(self):
        before = deepcopy(self.score)
        check_directions(rules(endings=[self.row]), self.score)
        self.assertEqual(before, self.score)
        for line in self.score["vocalLines"].values():
            line["syllables"][0]["text"] = "ラス"
            line["notes"][1] = dict(at=2, pitch=65, heads=[dict(ticks=1), dict(ticks=2)])
        validate(self.score)
        check_directions(rules(endings=[dict(self.row, suffix="ス", routes=["a", "b"])]), self.score)

    def test_the_ending_belongs_to_this_syllable_at_this_time(self):
        for change_ in (dict(routes=["missing"]), dict(at=2), dict(at=4), dict(at=6), dict(at=8),
                        dict(suffix="b"), dict(suffix="S"), dict(suffix="bus")):
            with self.subTest(change_), self.assertRaisesRegex(ValueError, "^D8 "):
                check_directions(rules(endings=[dict(self.row, **change_)]), self.score)
        for row in (dict(self.row, suffix=""), dict(self.row, ipa=" "), dict(self.row, ticks=2),
                    dict(self.row, basis="unverified"), dict(self.row, routes=[])):
            with self.subTest(row), self.assertRaises(ValidationError):
                check_directions(rules(endings=[row]), self.score)
        for line in self.score["vocalLines"].values():
            line["notes"][-1]["at"] = 5
        validate(self.score)
        with self.assertRaisesRegex(ValueError, "^D8 "):
            check_directions(rules(endings=[self.row]), self.score)

    def test_no_duplicate_release_or_borrow(self):
        with self.assertRaisesRegex(ValueError, "^D8 "):
            check_directions(rules(endings=[self.row, dict(self.row, routes=["b", "a"])]), self.score)
        scope = dict(routes=["a"], at=2, basis="directive")
        with self.assertRaisesRegex(ValueError, "^D8 "):
            check_directions(rules(endings=[self.row], releases=[dict(scope, ticks=1)]), self.score)
        for line in self.score["vocalLines"].values():
            line["notes"][1]["fall"] = {}
        validate(self.score)
        with self.assertRaisesRegex(ValueError, "^D8 "):
            check_directions(rules(endings=[self.row], falls=[dict(scope, borrow=1)]), self.score)


    def test_a_rest_consonant_is_bound_to_the_route_and_the_verse(self):
        xml, book = figure("A-", "B-", twice=True)
        def add(notes):
            for i in (0, 2):
                notes[i].find("lyric/text").text = "bus"
            for turn, text in (("1", "z"), ("2", "s")):
                lyric = ET.SubElement(notes[1], "lyric", number=turn)
                ET.SubElement(lyric, "text").text = text
            ET.SubElement(ET.SubElement(notes[3], "lyric"), "text").text = "s"
        score, _, _, report = derive(change(xml, book, add), book)
        row = dict(routes=["a"], at=1, suffix="s", ipa="s", basis="practice")
        check_directions(rules(endings=[row]), score)
        with self.assertRaisesRegex(ValueError, "^D8 "):
            check_directions(rules(endings=[row]), score, report=report)
        check_directions(rules(endings=[dict(row, routes=["b"]), dict(row, at=3)]), score, report=report)
        self.assertEqual({(x["route"], x["visit"], x["text"]) for x in report["restLyrics"]},
                         {("a", 1, "z"), ("a", 2, "s"), ("b", 1, "s"), ("b", 2, "s")})

    def test_text_on_a_different_turn_does_not_control_this_release(self):
        xml, book = figure("A-", twice=True)
        def add(notes):
            notes[0].find("lyric/text").text = "bus"
            rest = ET.SubElement(notes[1], "lyric", {"time-only": "2"})
            ET.SubElement(rest, "text").text = "z"
        score, _, _, report = derive(change(xml, book, add), book)
        row = dict(routes=["a"], at=1, suffix="s", ipa="s", basis="directive")
        check_directions(rules(endings=[row]), score, report=report)
        with self.assertRaisesRegex(ValueError, "^D8 "):
            check_directions(rules(endings=[dict(row, at=3)]), score, report=report)
        self.assertEqual([r["visit"] for r in report["restLyrics"]], [2])

    def test_a_rest_at_the_next_bar_and_a_different_supplementary_tick_grid(self):
        xml, book = figure("A-")
        doc = ET.fromstring(xml)
        bar = doc.find("part/measure")
        note, rest = bar.findall("note")
        note.find("lyric/text").text = "bus"
        ET.SubElement(ET.SubElement(rest,"lyric"),"text").text = "s"
        bar.remove(rest)
        ET.SubElement(doc.find("part"), "measure", number="2").append(rest)
        xml = ET.tostring(doc)
        book["scoreSha256"] = sha256(xml).hexdigest()
        score, _, _, report = derive(xml, book)
        event, = report["restLyrics"]
        self.assertEqual((event["measure"], event["at"], event["expandedAt"]), (2, 0, 1))
        score["ticksPerQuarter"] *= 3
        for measure in score["measures"]:
            measure["ticks"] *= 3
        score["vocalLines"]["a"]["notes"][0]["ticks"] *= 3
        validate(score)
        row = dict(routes=["a"], at=3, suffix="s", ipa="s", basis="score")
        check_directions(rules(endings=[row]), score, report=report)


def written(group="ornaments", mark="inverted-mordent", *, twice=True, tied=True, extra=""):
    xml, book = figure("A.B-", twice=twice)
    def add(notes):
        if tied:
            notes[0].insert(2, ET.Element("tie", type="start"))
            notes[1].insert(2, ET.Element("tie", type="stop"))
        marks = ET.SubElement(notes[1], "notations")
        if extra:
            marks.append(ET.fromstring(extra))
        marks.append(ET.fromstring(f"<{group}><{mark}/></{group}>"))
    xml = change(xml, book, add)
    return xml, book, derive(xml, book)


def decision(at=1, routes=None, **changes):
    where = [dict(routes=routes or ["a"], at=at)]
    return dict(dict(where=where, basis="practice", mark="inverted-mordent",
                     effect="plain", question="How should this ornament sound?"), **changes)


class Boundaries(unittest.TestCase):
    def test_two_visits_after_a_tie_are_independent(self):
        for name in ("caesura", "breath-mark"):
            lines, _, _, report = written("articulations", name)[2]
            item = decision(mark=name)
            pending = check_directions(rules(marks=[item]), lines, report=report)
            self.assertEqual(pending["unresolvedMarks"], [dict(route="a", at=5, mark=name)])
            item["where"].append(dict(routes=["a"], at=5))
            result = check_directions(rules(marks=[item]), lines, report=report)
            self.assertFalse(result["unresolvedMarks"])
            self.assertFalse(result["unverifiedMarks"])
            self.assertEqual(len(result["pending"]), 1)
            self.assertEqual(len(check_directions(rules(marks=[item]), lines)["unverifiedMarks"]), 2)
            for at in (0, 2, 4, 6):
                with self.subTest(name=name, at=at), self.assertRaisesRegex(ValueError, "D9"):
                    check_directions(rules(marks=[decision(at=at, mark=name)]), lines, report=report)
            # The final head must have an unambiguous vocal part throughout.
            lines["vocalLines"]["a"]["groups"].append(dict(at=1, group="next"))
            with self.assertRaisesRegex(ValueError, "D9"):
                check_directions(rules(marks=[item]), lines, report=report)

    def test_no_partial_tie_or_relabelled_instruction(self):
        for name in ("breath-mark", "caesura"):
            with self.assertRaisesRegex(ValueError, "articulations"):
                written("ornaments", name, twice=False)
            lines, _, _, report = written("articulations", name, twice=False)[2]
            item = decision(mark=name)
            origin = report["sourceMarks"][0]
            alt = dict(report, sourceMarks=[dict(origin, category="technical")])
            with self.assertRaisesRegex(ValueError, "D9"):
                check_directions(rules(marks=[item]), lines, report=alt)
            with self.assertRaisesRegex(ValueError, "D9"):
                check_directions(rules(marks=[item]), lines, report=dict(report, sourceMarks=[origin, origin]))
            heads = lines["vocalLines"]["a"]["notes"][0]["heads"]
            heads[0]["marks"] = heads[1].pop("marks")
            earlier = dict(report, sourceMarks=[dict(origin, expandedAt=0)])
            with self.assertRaisesRegex(ValueError, "D9"):
                check_directions(rules(marks=[decision(at=0, mark=name)]), lines, report=earlier)


class PrintedSigns(unittest.TestCase):
    def test_same_tied_head_on_both_visits(self):
        result = written()[2]
        first, _, second, _ = result[0]["vocalLines"]["a"]["notes"]
        for note in (first, second):
            self.assertEqual(note["heads"], [dict(ticks=1), dict(ticks=1, marks=[{"other": "inverted-mordent"}])])
        report = result[3]
        self.assertEqual(report["notCarriedOver"], {})
        self.assertEqual([(m["route"], m["part"], m["measure"], m["visit"], m["note"], m["at"],
                           m["expandedAt"], m["category"], m["mark"], m["path"])
                          for m in report["sourceMarks"]],
                         [("a", "P1", 1, visit, 2, 1, at, "ornaments", "inverted-mordent", [1, 1, 1])
                          for visit, at in ((1, 1), (2, 5))])

    def test_accidentals_stay_with_their_ornament_even_across_groups(self):
        other = ('<ornaments><turn/><accidental-mark placement="above">sharp</accidental-mark>'
                 '<accidental-mark placement="below">flat</accidental-mark>'
                 '<other-ornament smufl="ornamentShake3">shake</other-ornament></ornaments>')
        data = written(mark="trill-mark", extra=other, twice=False)[2]
        head = data[0]["vocalLines"]["a"]["notes"][0]["heads"][1]
        self.assertEqual([m["other"] for m in head["marks"]],
                         ["turn accidental-mark above sharp accidental-mark below flat",
                          "other-ornament[ornamentShake3] shake", "trill-mark"])
        self.assertEqual([item["path"] for item in data[3]["sourceMarks"]],
                         [[1, 1, 1], [1, 1, 4], [1, 2, 1]])
        with self.assertRaisesRegex(ValueError, "accidental-mark"):
            written(extra="<ornaments><accidental-mark>sharp</accidental-mark></ornaments>")

    def test_technical_and_interval_spelling(self):
        data = written(group="technical", mark="open-string", twice=False,
                       extra='<slide type="start"/>')[2]
        self.assertEqual(data[0]["vocalLines"]["a"]["notes"][0]["heads"][1]["marks"],
                         [{"other": "slide start"}, {"other": "technical/open-string"}])
        self.assertEqual(data[3]["notCarriedOver"], {"slide": [1]})
        self.assertEqual([k["path"] for k in data[3]["sourceMarks"]], [[1, 1], [1, 2, 1]])

    def test_an_instrument_mark_is_not_a_sung_ornament(self):
        xml, book = figure("A-", "B-")
        doc = ET.fromstring(xml)
        part = ET.SubElement(doc, "part", id="K")
        inst = ET.fromstring('<measure number="1"><attributes><divisions>1</divisions></attributes>'
                             '<note><pitch><step>F</step><octave>3</octave></pitch><duration>2</duration>'
                             '<notations><ornaments><turn/></ornaments></notations></note></measure>')
        part.append(inst)
        xml = ET.tostring(doc)
        book.update(instruments=["K"], scoreSha256=sha256(xml).hexdigest())
        data = derive(xml, book)
        self.assertNotIn("sourceMarks", data[3])
        self.assertEqual(data[3]["notCarriedOver"], {"turn":[1]})

    def test_slide_endpoints_identify_the_original_interval(self):
        for tag in ("slide", "glissando"):
            xml, book = figure("A.B", twice=True)
            def draw(notes):
                for i, end in ((0, "start"), (1, "stop")):
                    marks = ET.SubElement(notes[i], "notations")
                    ET.SubElement(marks, tag, type=end, number="2")
            data = derive(change(xml, book, draw), book)
            first, second = data[0]["vocalLines"]["a"]["notes"][:2]
            self.assertEqual(first["heads"][0]["marks"], [{"other": tag + " start"}])
            self.assertNotIn("heads", second)
            self.assertEqual([(p["visit"], p["endpoint"], p["number"]) for p in data[3]["sourceMarks"]],
                             [(visit, end, "2") for visit in (1, 2) for end in ("start", "stop")])

class Interpretation(unittest.TestCase):
    def test_an_interval_needs_both_endpoints_in_the_sung_order(self):
        for tag in ("slide", "glissando"):
            xml, book = figure("AB-", twice=True)
            def start(notes):
                ET.SubElement(ET.SubElement(notes[0], "notations"), tag, type="start")
            def both(notes):
                start(notes)
                ET.SubElement(ET.SubElement(notes[1], "notations"), tag, type="stop")
            data = rules(marks=[decision(at=0, mark=tag + " start"), decision(at=3, mark=tag + " start")])
            orphan = derive(change(xml, book, start), book)
            with self.assertRaisesRegex(ValueError, "^D9 "):
                check_directions(data, orphan[0], report=orphan[3])
            printed = derive(change(xml, book, both), book)
            found = check_directions(data, printed[0], report=printed[3])
            self.assertEqual(found["unresolvedMarks"], [])
            self.assertEqual([x["until"] for x in printed[3]["sourceMarks"] if x["endpoint"] == "start"], [1, 4])

    def test_only_one_visit_is_settled_and_the_other_requires_notice(self):
        from directions import require_resolved_marks
        score, _, _, report = written()[2]
        choice = dict(where=[dict(routes=["a"], at=1)], basis="directive", mark="inverted-mordent", effect="plain")
        before = deepcopy(score)
        data = rules(marks=[choice])
        result = check_directions(data, score, report=report)
        self.assertEqual(result["unresolvedMarks"], [dict(route="a", at=5, mark="inverted-mordent")])
        with self.assertRaisesRegex(ValueError, "unresolvedMarks"):
            require_resolved_marks(result, include_notices=True)
        data["marks"].append(decision(at=5))
        result = check_directions(data, score, report=report)
        with self.assertRaisesRegex(ValueError, "notices"):
            require_resolved_marks(result)
        self.assertEqual(require_resolved_marks(result, include_notices=True),
                         [dict(direction="marks", **decision(at=5))])
        self.assertEqual(before, score)
        self.assertEqual(report["pending"], [])

    def test_omitted_source_or_unsupported_mark_never_authorizes_singing(self):
        from directions import require_resolved_marks
        score, _, _, report = written(twice=False)[2]
        row = decision()
        data = rules(marks=[row])
        review = check_directions(data, score)
        self.assertEqual(review["unverifiedMarks"], [dict(route="a", at=1, mark=row["mark"])])
        with self.assertRaisesRegex(ValueError, "unverifiedMarks"):
            require_resolved_marks(review, include_notices=True)
        with self.assertRaisesRegex(ValueError, "D9"):
            check_directions(data, score, report={})
        mislabeled = written(group="articulations", twice=False)[2]
        self.assertEqual(mislabeled[0], score)
        with self.assertRaisesRegex(ValueError, "D9"):
            check_directions(data, mislabeled[0], report=mislabeled[3])
        duplicate = written(twice=False, extra="<ornaments><inverted-mordent/></ornaments>")[2]
        with self.assertRaisesRegex(ValueError, "D9"):
            check_directions(data, duplicate[0], report=duplicate[3])
        text = written(mark='other-ornament smufl="inverted-mordent"', twice=False)[2]
        with self.assertRaisesRegex(ValueError, "D9"):
            check_directions(data, text[0], report=text[3])

    def test_a_name_must_pick_out_one_sign_before_matching_its_source(self):
        from directions import review_marks
        for name in ("scoop", "staccato"):
            for marks in ([name, dict(other=name)], [dict(other=name), name]):
                score, _, _, report = written("articulations", name, twice=False, tied=False)[2]
                score["vocalLines"]["a"]["notes"][1]["heads"][0]["marks"] = marks
                validate(score)
                with self.subTest(marks=marks):
                    data = rules(marks=[dict(where=[dict(at=1, routes=["a"])], mark=name,
                                             basis="directive", effect="plain")])
                    for evidence in (None, report):
                        with self.assertRaisesRegex(ValueError, "^D9 "):
                            check_directions(data, score, report=evidence)
                        review = review_marks([], score, evidence)
                        self.assertEqual(review["unresolvedMarks"], [dict(route="a", at=1, mark=name, occurrence=n) for n in (1, 2)])

    def test_one_assignment_per_exact_route_attack_and_element(self):
        score, _, _, report = written(twice=False)[2]
        row = decision()
        for changes in (dict(at=0), dict(at=2), dict(routes=["b"]), dict(mark="mordent")):
            with self.subTest(changes), self.assertRaisesRegex(ValueError, "D9"):
                check_directions(rules(marks=[decision(**changes)]), score, report=report)
        with self.assertRaisesRegex(ValueError, "D9"):
            check_directions(rules(marks=[row, row]), score, report=report)
        for broken in (dict(basis="score"), dict(question=" "), dict(effect="fullValue"),
                       dict(effect="ignore"), dict(mark=" ")):
            with self.subTest(broken), self.assertRaises(ValidationError):
                check_directions(rules(marks=[dict(row, **broken)]), score, report=report)
        row.pop("question")
        with self.assertRaises(ValidationError):
            check_directions(rules(marks=[row]), score, report=report)

    def test_full_value_has_no_early_release_or_staccato(self):
        from directions import require_resolved_marks
        score, _, _, report = written("articulations", "tenuto", twice=False)[2]
        row = dict(where=[dict(routes=["a"], at=1)], basis="score", mark="tenuto", effect="fullValue")
        self.assertEqual(require_resolved_marks(check_directions(rules(marks=[row]), score, report=report)), [])
        cut = dict(routes=["a"], at=0, ticks=1, basis="directive")
        with self.assertRaisesRegex(ValueError, "D9"):
            check_directions(rules(marks=[row], releases=[cut]), score, report=report)
        score, _, _, report = written("articulations", "tenuto", twice=False,
                                      extra="<articulations><staccato/></articulations>")[2]
        with self.assertRaisesRegex(ValueError, "D9"):
            check_directions(rules(marks=[row]), score, report=report)

    def test_other_marks_are_not_cleared_on_the_same_head(self):
        from directions import require_resolved_marks
        score, _, _, report = written(twice=False, extra="<ornaments><turn/></ornaments>")[2]
        result = check_directions(rules(marks=[decision()]), score, report=report)
        with self.assertRaisesRegex(ValueError, "turn"):
            require_resolved_marks(result, include_notices=True)

    def test_an_accent_or_unfamiliar_sign_requires_its_own_printed_witness(self):
        from directions import require_resolved_marks, review_marks
        for group, tag, label in (("articulations", "accent", "accent"),
                                  ("ornaments", "trill-mark", "trill-mark"),
                                  ("ornaments", "turn", "turn"),
                                  ("technical", "stopped", "technical/stopped"),
                                  ("articulations", 'other-articulation smufl="articStressAbove"',
                                   "other-articulation[articStressAbove]")):
            with self.subTest(label):
                score, _, _, report = written(group, tag, twice=False)[2]
                with self.assertRaisesRegex(ValueError, "unresolvedMarks"):
                    require_resolved_marks(review_marks([],score), include_notices=True)
                row = decision(mark=label, question="Should this sign be sung?")
                check = check_directions(rules(marks=[row]), score, report=report)
                self.assertEqual(require_resolved_marks(check, include_notices=True),
                                 [dict(direction="marks", **row)])
                with self.assertRaises(ValidationError):
                    check_directions(rules(marks=[dict(row, basis="score")]), score, report=report)
                del row["question"]
                with self.assertRaises(ValidationError):
                    check_directions(rules(marks=[row]), score, report=report)
                result = check_directions(rules(marks=[dict(row, basis="directive")]), score, report=report)
                self.assertEqual(require_resolved_marks(result), [])

    def test_scoop_and_staccato_can_be_sung_plain_but_a_fall_uses_falls(self):
        from directions import require_resolved_marks, review_marks
        for name in ("scoop", "staccato"):
            score, _, _, report = written("articulations", name, twice=False)[2]
            with self.assertRaisesRegex(ValueError, "unresolvedMarks"):
                require_resolved_marks(review_marks([], score, report), include_notices=True)
            with self.assertRaisesRegex(ValueError, "unresolvedMarks"):
                require_resolved_marks(review_marks([], score), include_notices=True)
            row = decision(mark=name)
            result = check_directions(rules(marks=[row]), score, report=report)
            self.assertEqual(require_resolved_marks(result, include_notices=True),
                             [dict(direction="marks", **row)])
            with self.assertRaisesRegex(ValueError, "unverifiedMarks"):
                require_resolved_marks(check_directions(rules(marks=[row]), score), include_notices=True)
        score, _, _, report = written("articulations", "falloff", twice=False)[2]
        with self.assertRaisesRegex(ValueError, "^D9 "):
            check_directions(rules(marks=[decision(mark="falloff")]), score, report=report)

    def test_the_complete_name_is_required_even_when_only_one_ornament_is_printed(self):
        for mark, label in (('<mordent long="yes"/>', "mordent long"),
                            ('<mordent/><accidental-mark>sharp</accidental-mark>',
                             "mordent accidental-mark sharp")):
            xml, book = figure("AB-")
            def add(notes):
                ET.SubElement(notes[1], "notations").append(ET.fromstring(f"<ornaments>{mark}</ornaments>"))
            score, _, _, report = derive(change(xml, book, add), book)
            with self.assertRaisesRegex(ValueError, "^D9 "):
                check_directions(rules(marks=[decision(mark="mordent")]), score, report=report)
            result = check_directions(rules(marks=[decision(mark=label)]), score, report=report)
            self.assertEqual(result["unresolvedMarks"], [])
            self.assertEqual(report["sourceMarks"][0]["other"], label)

    def test_one_question_can_cover_several_attacks_but_every_location_must_match(self):
        score, _, _, report = written()[2]
        row = decision(where=[dict(routes=["a"], at=1), dict(routes=["a"], at=5)])
        result = check_directions(rules(marks=[row]), score, report=report)
        self.assertEqual(result["pending"], [dict(direction="marks", **row)])
        self.assertEqual(result["unresolvedMarks"], [])
        for at in (1, 4):
            row["where"][1]["at"] = at
            with self.assertRaisesRegex(ValueError, "^D9 "):
                check_directions(rules(marks=[row]), score, report=report)
        for malformed in (dict(row, where=[]), dict(row, at=1), dict(row, routes=["a"])):
            with self.assertRaises(ValidationError):
                check_directions(rules(marks=[malformed]), score, report=report)

    def test_several_routes_at_one_time_are_checked_independently(self):
        xml, book = figure("A-", "B-")
        def add(notes):
            for i in (0, 2):
                marks = ET.SubElement(notes[i], "notations")
                marks.append(ET.fromstring("<articulations><accent/></articulations>"))
        score, _, _, report = derive(change(xml, book, add), book)
        row = decision(at=0, routes=["a", "b"], mark="accent")
        review = check_directions(rules(marks=[row]), score, report=report)
        self.assertEqual(review["unresolvedMarks"], [])
        other = decision(at=0, routes=["b"], mark="accent")
        with self.assertRaisesRegex(ValueError, "^D9 "):
            check_directions(rules(marks=[row, other]), score, report=report)
        row["where"].extend(other["where"])
        with self.assertRaisesRegex(ValueError, "^D9 "):
            check_directions(rules(marks=[row]), score, report=report)

    def test_an_orphan_stop_survives_review_even_after_a_complete_interval(self):
        from directions import require_resolved_marks, review_marks
        for tag in ("glissando", "slide"):
            for pair in (True, False):
                xml, book = figure("ABC-")
                def draw(notes):
                    if pair:
                        ET.SubElement(ET.SubElement(notes[0], "notations"), tag, type="start")
                        ET.SubElement(ET.SubElement(notes[1], "notations"), tag, type="stop")
                    ET.SubElement(ET.SubElement(notes[2], "notations"), tag, type="stop")
                xml = change(xml, book, draw)
                score, _, _, report = derive(xml, book)
                rows = [decision(at=0, mark=tag + " start")] if pair else []
                review = review_marks(rows, score, report)
                self.assertEqual(review["unresolvedMarks"], [dict(route="a", at=2, mark=tag + " stop")])
                with self.assertRaisesRegex(ValueError, "unresolvedMarks"):
                    require_resolved_marks(review, include_notices=True)
                if not pair:
                    with TemporaryDirectory() as tmp:
                        base = Path(tmp)
                        (base/"xml").write_bytes(xml)
                        draft = manuscript(book, len(score["vocalLines"]["a"]["syllables"]))
                        (base/"edit").write_text(json.dumps(draft))
                        pack(None, base/"pkg", "1bf5ea08-16a0-4bd0-aa97-b47055d8b7ca", "Study", [],
                             musicxml=base/"xml", authoring=base/"edit")
                        with self.assertRaisesRegex(ValueError, "unresolvedMarks"):
                            read_score(base/"pkg").require_resolved_marks()

class Handover(unittest.TestCase):
    def trial(self, folder, factor=1, *, source=True, directions=True, at=None, plan=None):
        xml, data, (score, _, _, _) = written(twice=False)
        score["ticksPerQuarter"] *= factor
        for m in score["measures"]:
            m["ticks"] *= factor
        for line in score["vocalLines"].values():
            for note in line["notes"]:
                note["at"] *= factor
                for head in note.get("heads", (note,)):
                    head["ticks"] *= factor
        validate(score)
        row = decision(at=at if at is not None else factor)
        (folder/"vocalLines").write_text(json.dumps(score))
        inputs = {}
        if plan:
            (folder/"plan").write_text(json.dumps(plan))
            inputs["practiceGuide"] = folder/"plan"
        if directions:
            (folder/"sing").write_text(json.dumps(rules(marks=[row])))
            inputs["directions"] = folder/"sing"
        archive = folder/"song"
        if source:
            draft = manuscript(data, 2)
            draft["singing"]["score"]["ticksPerQuarter"] *= factor
            draft["singing"]["routes"]["a"]["name"] = {"label": "A"}
            if directions:
                draft["singing"]["directions"] = dict(marks=[dict(row, where=[dict(routes=["a"], at=["1", 2])])])
            if plan:
                draft["practiceGuide"] = dict(order=["a"], wordUnit="syllable", referenceBars="printed",
                    pulse="quarterWithDownbeat", sections=[dict(name="A", cycle=1, rows=[
                        dict(start=["1",1], id="p", entries=[{"for":["a"]}], singingGroups=[["a"]])])])
            (folder/"xml").write_bytes(xml)
            (folder/"book").write_text(json.dumps(draft))
            inputs = dict(musicxml=folder/"xml", authoring=folder/"book")
        pack(None if source else folder/"vocalLines", archive, "1bf5ea08-16a0-4bd0-aa97-b47055d8b7ca", "Study", [], **inputs)
        return archive, row

    def test_checked_package_locates_a_notice_on_a_continuation_in_the_supplied_grid(self):
        from project import project_package
        plan = dict(format="thaulian.practice-guide/v0.3",
                    locations=[dict(at="1-1-v1", tick=0, id="p", measure=1, cycle=1, section="A")],
                    routes=[dict(id="a", label="A", phrases=[
                        dict(id="p", tick=0, words=[dict(vocalise=True, syllables=2)])])])
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive, row = self.trial(root, factor=3, plan=plan)
            view, _ = project_package(read_score(archive), rates=[1], clock={"1":{0:0,3:0.5,6:1,9:1.5}}, locations={"1-1-v1": {"1": 0}},
                        notes={"a": {0: {"1": [0, 1]}, 6: {"1": [1, 2]}}},
                        phrases={"a": {"p": {"1": [0, 2]}}}, interludes={}, counts={}, prompts={})
            word = view["routes"][0]["phrases"][0]["words"][0]
            self.assertEqual(word["markNotices"], [dict(at=3, mark=row["mark"], effect="plain")])
            self.assertNotIn(row["question"], json.dumps(view))

    def test_report_keeps_direction_questions_at_the_supplied_resolution(self):
        for factor in (1, 3):
            with self.subTest(factor), TemporaryDirectory() as tmp:
                root = Path(tmp)
                archive, row = self.trial(root, factor)
                item = read_score(archive)
                expected = [dict(direction="marks", **row)]
                self.assertEqual(item.derived["report"]["pending"], expected)
                with self.assertRaisesRegex(ValueError, "notices"):
                    item.require_resolved_marks()
                self.assertEqual(item.require_resolved_marks(include_notices=True), expected)
                summary = derive_package(archive, root/"checked")
                self.assertEqual(summary["pendingDirections"], expected)
                self.assertEqual(summary["pendingCount"], 1)

    def test_text_alone_cannot_approve_an_ornament(self):
        with TemporaryDirectory() as tmp:
            archive, _ = self.trial(Path(tmp), source=False)
            item = read_score(archive)
            self.assertIsNone(item.derived)
            self.assertEqual(len(item.mark_review["unverifiedMarks"]), 1)
            item.mark_review["unverifiedMarks"].clear()
            with self.assertRaisesRegex(ValueError, "unverifiedMarks"):
                item.require_resolved_marks(include_notices=True)

    def test_a_transfer_without_decisions_must_identify_what_is_still_missing(self):
        with TemporaryDirectory() as tmp:
            archive, _ = self.trial(Path(tmp), directions=False)
            item = read_score(archive)
            self.assertEqual(item.derived["report"]["unresolvedMarks"],
                             [dict(route="a", at=1, mark="inverted-mordent")])
            with self.assertRaisesRegex(ValueError, "unresolvedMarks"):
                item.require_resolved_marks(include_notices=True)

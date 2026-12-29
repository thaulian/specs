"""Boundaries between score coordinates, part assignments, personal routes and rendered lines."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import re
import unittest

from authoring_score import Bars
from score_expansion import derive, read_assignments, validator
from test_assignments import across, point, written


def source(n):
    return dict(part="P1", staff=1, layer=n)


def example():
    xml = written([[9, 12, 35]], repeat=False, no_words={(1, 12), (1, 35)})
    # IDs deliberately resemble field names. They are opaque and may repeat across namespaces.
    data = dict(scoreSha256=sha256(xml).hexdigest(),
                language="cmn", ticksPerQuarter=1,
                vocalParts={"group": dict(notesFrom=source(2), wordsFrom=source(1), basis="score")},
                routes={"voice": dict(vocalPart="group", basis="directive")})
    return xml, data


def inside(**kwargs):
    return across(point(1, 1), point(1, 3), "all", **kwargs)


class ScoreNames(unittest.TestCase):
    def test_an_override_replaces_both_sources_then_restores_both(self):
        xml, data = example()
        change = inside(notesFrom=source(3))
        data["vocalParts"]["group"]["passages"] = [change]
        before = deepcopy(data)
        selected = read_assignments(xml, data).events["voice"]
        self.assertEqual([h.vocal_part_id for h in selected], ["group"] * 4)
        self.assertEqual([h.selected_head["xmlVoice"] for h in selected], ["12", "35", "35", "12"])
        self.assertEqual([h.selected_head["layer"] for h in selected], [2, 3, 3, 2])
        self.assertEqual([h.lyric_head and h.lyric_head["layer"] for h in selected], [1, None, None, 1])
        self.assertEqual([len(h.source_layers) for h in selected], [2, 1, 1, 2])
        self.assertEqual(data, before)
        change["wordsFrom"] = source(1)
        lines, _, _, report = derive(xml, data)
        self.assertEqual(lines["vocalLines"]["voice"]["groups"], [dict(at=0, group="group")])
        self.assertEqual(len(lines["vocalLines"]["voice"]["syllables"]), 4)
        self.assertIn("unsungLayers", report)
        self.assertNotIn("unsungVoices", report)

    def test_no_detached_lyric_source_even_if_an_assignment_has_a_question(self):
        xml, data = example()
        for scope in ("default", "passage", "rest", "unknown", "nested"):
            edit = deepcopy(data)
            part = edit["vocalParts"]["group"]
            if scope == "default":
                del part["notesFrom"]
                part["passages"] = [across(point(1), "end", "all", notesFrom=source(3))]
            elif scope == "nested":
                part["notesFrom"]["wordsFrom"] = part.pop("wordsFrom")
            else:
                alternative = {"passage": {}, "rest": dict(rest=True), "unknown": dict(question="Check?")}[scope]
                part["passages"] = [inside(wordsFrom=source(1), **alternative)]
            with self.subTest(scope):
                self.assertFalse(validator.is_valid(edit))
                with self.assertRaises(ValueError):
                    read_assignments(xml, edit)

    def test_a_part_rest_keeps_membership_and_a_route_tacet_changes_it(self):
        xml, data = example()
        part = data["vocalParts"]["group"]
        part["passages"] = [inside(rest=True, question="All?")]
        data["routes"]["also"] = dict(vocalPart="group", basis="editor",
                                     passages=[inside(tacet=True, question="This singer?")])
        lines, _, _, report = derive(xml, data)
        one, two = [lines["vocalLines"][r] for r in ("voice", "also")]
        self.assertEqual(one["notes"], two["notes"])
        self.assertEqual(one["groups"], [dict(at=0, group="group")])
        self.assertEqual([x["group"] for x in two["groups"]], ["group", "tacet:also", "group"])
        self.assertCountEqual([x["assignment"] for x in report["pending"]],
                              [dict(vocalPart="group"), dict(route="also")])
        for row, wrong in ((part, "tacet"), (data["routes"]["also"], "rest")):
            saved = row.pop("passages")
            row["passages"] = [inside(**{wrong: True})]
            self.assertFalse(validator.is_valid(data))
            row["passages"] = saved

    def test_lyric_pass_and_visit_can_disagree_even_with_the_same_part(self):
        xml, data = example()
        data["orderBasis"] = "editor"
        data["order"] = [dict(first=1, last=1, lyricPass=p) for p in (2, 2, 1)]
        data["routes"]["voice"]["passages"] = [inside(tacet=True)]
        data["routes"]["voice"]["passages"][0]["visits"] = [2]
        take = read_assignments(xml, data)
        self.assertEqual([(h.visit, h.lyric_pass) for h in take.events["voice"]],
                         [(1, 2)] * 4 + [(2, 2)] * 2 + [(3, 1)] * 4)

    def test_wrong_snapshot_or_wrong_identifier_is_not_silently_reinterpreted(self):
        xml, data = example()
        self.assertTrue(validator.is_valid(data))
        for key in ("groups", "score", "together", "vocalLines"):
            mixed = dict(data, **{key: {}})
            with self.subTest(key), self.assertRaisesRegex(ValueError, "改版前的編訂檔"):
                read_assignments(xml, mixed)
        with self.assertRaisesRegex(ValueError, "改版前的編訂檔"):
            read_assignments(xml, dict(score=data["scoreSha256"], vocalLines={}))
        with self.assertRaisesRegex(ValueError, "format"):
            read_assignments(xml, dict(data, format="unexpected"))

    def test_silent_choice_remembers_who_was_assigned_underneath(self):
        xml, data = example()
        data["routes"]["voice"]["passages"] = [inside(tacet=True)]
        data["choices"] = {"vocalLines": across(point(1), "end", "all", basis="directive", default="rest",
                                           options={"rest": dict(label="Wait", routes={"voice": dict(tacet=True)}),
                                                    "sing": dict(label="Sing", routes={"voice": dict(vocalPart="group")})})}
        for option in ("rest", "sing"):
            result = read_assignments(xml, data, picks={"vocalLines": option})
            self.assertEqual(len(result.events["voice"]), 0 if option == "rest" else 4)
            self.assertEqual(result.picks["vocalLines"]["under"], [
                dict(route="voice", measure=1, visit=1, at=0, ticks=1, vocalPart="group"),
                dict(route="voice", measure=1, visit=1, at=1, ticks=2, tacet=True),
                dict(route="voice", measure=1, visit=1, at=3, ticks=1, vocalPart="group")])
        # The unused alternative must also use a route assignment.
        data["choices"]["vocalLines"]["options"]["sing"]["routes"]["voice"] = dict(rest=True)
        with self.assertRaises(ValueError):
            read_assignments(xml, data)

    def test_documented_assignments_and_choices_are_valid_together(self):
        article = (Path(__file__).resolve().parents[1] / "docs/authoring.md").read_text()
        examples = re.findall(r"```text\n(\"(?:vocalParts|choices)\":.*?)\n```", article, re.S)
        self.assertEqual(len(examples), 2)
        xml = written([[1, 2]] * 9)
        data = dict(scoreSha256=sha256(xml).hexdigest(),
                    ticksPerQuarter=2, language="cmn")
        for fragment in examples:
            data.update(json.loads("{" + fragment + "}"))
        Bars.read(xml, data).transform(data, data["routes"])
        validator.validate(data)
        for key, choice in data["choices"].items():
            for option in choice["options"]:
                with self.subTest(option):
                    derive(xml, data, picks={key: option})

    def test_silent_pickup_in_the_example_keeps_the_part_even_for_a_second_singer(self):
        path = Path(__file__).resolve().parents[1] / "tests/expanded-divisi.json"
        data = json.loads(path.read_bytes())
        xml = (path.parents[1] / "examples/authoring-divisi.musicxml").read_bytes()
        data["routes"]["other"] = dict(vocalPart="tenor-b", basis="directive")
        lines = derive(xml, data)[0]
        for key in ("route-b", "other"):
            line = lines["vocalLines"][key]
            self.assertEqual(line["groups"], [dict(at=0, group="tenor-b")])
            self.assertGreaterEqual(line["notes"][0]["at"], lines["measures"][0]["ticks"])

    def test_equivalent_lines_cannot_prove_which_layer_was_used(self):
        from vocal_lines_match import check_vocal_lines
        from test_assignments import book

        xml = written([[9, 12]], repeat=False)
        data = book(xml, ("one", "two"), {"singer": "one"})
        options = {n: dict(label=n, routes={"singer": dict(vocalPart=n)}) for n in ("one", "two")}
        data["choices"] = dict(place=across(point(1), "end", "all", basis="editor",
                                            default="one", options=options))
        other, _, other_sources, _ = derive(xml, data, picks={"place": "two"})
        default, _, sources, report = derive(xml, data)
        check_vocal_lines(default, other)
        self.assertEqual(report["picks"]["place"]["option"], "one")
        self.assertEqual(sources["singer"][0][0]["layer"], 1)
        self.assertEqual(other_sources["singer"][0][0]["layer"], 2)
        self.assertNotEqual(default["vocalLines"]["singer"]["groups"], other["vocalLines"]["singer"]["groups"])

    def test_reports_distinguish_a_word_source_from_the_final_text(self):
        from test_word_sources import decide, figure, repeat
        xml, data = figure("A...", "....")
        data["vocalParts"]["Y"]["wordsFrom"] = source(1)
        decide(data, 1, 0, printed="A", value="B")
        repeat(data)
        lines, _, _, report = derive(xml, data)
        self.assertEqual(report["unsungLyrics"], {})
        self.assertEqual([s["text"] for s in lines["vocalLines"]["b"]["syllables"]], ["B"] * 4)
        self.assertEqual([(x["from"]["at"], x["to"]["at"]) for x in report["borrowedLyrics"]],
                         [(0, i) for i in range(4)])
        xml, data = figure(".", ".")
        data["vocalParts"]["Y"]["wordsFrom"] = source(1)
        decide(data, 1, 0, value="C")
        report = derive(xml, data)[3]
        self.assertEqual(report["borrowedLyrics"][0]["from"]["layer"], 1)

    def test_unused_part_in_the_score_does_not_imply_a_missing_assignment(self):
        xml, data = example()
        data["vocalParts"]["group"]["passages"] = [inside(rest=True)]
        self.assertEqual(derive(xml, data)[3]["unsungNotes"], [dict(source(2), measure=1, visit=1)])
        data["vocalParts"]["group"]["passages"] = [across(point(1), "end", "all", rest=True)]
        lines, _, _, report = derive(xml, data)
        self.assertIn("P1", report["unassignedParts"])
        self.assertEqual(lines["vocalLines"]["voice"]["groups"], [dict(at=0, group="group")])

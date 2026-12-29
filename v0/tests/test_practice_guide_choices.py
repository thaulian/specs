"""A shared plan and two independently switchable, repeated passages."""
from copy import deepcopy
from hashlib import sha256
from itertools import product
import json
import subprocess
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from jsonschema import ValidationError
import check_choices
from score_expansion import derive
from practice_guide import check_practice_guide
from practice_guide_choices import PracticeGuideChoices, audit_practice_guide
from test_assignments import across, book, point, written
from test_choices import options


def example():
    xml = written([[1, 2]])
    data = book(xml, "AB", {"path": "A"})
    data["choices"] = {
        name: across(point(1), "end", [i], default="A", basis="directive", options=options("path", "AB"))
        for i, name in enumerate(["first", "again"], 1)}
    plan = dict(format="thaulian.practice-guide/v0.3",
                choices={"first": {"text": "開頭"}, "again": {"text": "第二遍"}},
                locations=[dict(at=f"{i}-1-v1", cycle=i, section=None, measure=1, tick=(i-1)*4, id=key)
                           for i, key in enumerate(["a", "b"], 1)],
                routes=[dict(id="path", label="one", phrases=[
                    dict(id=key, tick=i*4, meaning="原義", words=[dict(syllables=4, vocalise=False)])
                    for i, key in enumerate(["a", "b"])])])
    return xml, data, plan


class Alternatives(unittest.TestCase):
    def setUp(self):
        self.xml, self.book, self.plan = example()
        self.prompt = self.plan["choices"]["again"]
        self.change = dict(route="path", id="b", meaning="另一義")
        self.prompt["options"] = {"B": dict(label="別名", phrases=[self.change])}

    def audit(self, **kwargs):
        return audit_practice_guide(self.xml, self.book, self.plan, **kwargs)

    def test_defaults_and_display_names_are_not_new_assignments(self):
        before = deepcopy((self.book, self.plan))
        shared = PracticeGuideChoices(self.plan, self.book)
        self.assertEqual(shared.menu["again"], dict(text="第二遍", options={"A": "A", "B": "別名"}))
        for first, again in product("AB", repeat=2):
            picks = dict(first=first, again=again)
            fixed = shared.select(picks)
            self.assertNotIn("choices", fixed)
            check_practice_guide(fixed, derive(self.xml, self.book, picks=picks)[0])
            row, other = fixed["routes"][0]["phrases"]
            self.assertEqual((row["meaning"], other["meaning"]), ("原義", "另一義" if again == "B" else "原義"))
        self.assertEqual(shared.select({}), shared.select(dict(first="A", again="A")))
        self.assertEqual((self.book, self.plan), before)
        with self.assertRaises(ValueError):
            shared.select({"again": "C"})

    def test_check_only_once_per_selection_and_keep_default(self):
        with patch.object(check_choices, "render_selection", wraps=check_choices.render_selection) as count:
            summary, default = self.audit()
        self.assertEqual((summary["status"], summary["checked"], count.call_count), ("passed", 4, 4))
        self.assertEqual(default, derive(self.xml, self.book, locate_instruments=True))
        summary, default = self.audit(limit=3)
        self.assertEqual(summary["status"], "notChecked")
        self.assertIsNone(default)

    def test_change_only_word_boundaries_without_repeating_translation(self):
        self.change.pop("meaning")
        self.change["words"] = [dict(syllables=1, vocalise=False), dict(syllables=3, vocalise=False)]
        summary, _ = self.audit()
        self.assertEqual(summary["status"], "passed")
        shared = PracticeGuideChoices(self.plan, self.book)
        other = shared.select({"again": "B"})["routes"][0]["phrases"][1]
        self.assertEqual(len(other["words"]), 2)
        self.assertEqual(other["meaning"], self.plan["routes"][0]["phrases"][1]["meaning"])

    def test_two_nonoverlapping_sections_cannot_both_edit_one_field(self):
        self.book["choices"]["again"]["until"] = point(1, 2)
        self.book["choices"]["tail"] = across(point(1, 2), "end", [2], default="A", basis="score",
                                                options=options("path", "AB"))
        self.plan["choices"]["tail"] = dict(text="句尾", options=dict(B=dict(phrases=[self.change])))
        summary, default = self.audit()
        self.assertIsNone(default)
        self.assertEqual(len(summary["failures"]), 2)
        for row in summary["failures"]:
            self.assertEqual((row["picks"]["again"], row["picks"]["tail"]), ("B", "B"))
            self.assertIn("H12", row["message"])

    def test_nondefault_choices_are_checked(self):
        from practice_guide_choices import audit_practice_guide
        for phrase, status in (("b", "passed"), ("a", "failed")):
            self.change["id"] = phrase
            result, _ = audit_practice_guide(self.xml, self.book, self.plan)
            self.assertEqual(result["status"], status)
            self.assertEqual(result["checked"], 4)

    def test_fixed_readers_must_not_drop_unresolved_choices(self):
        with self.assertRaisesRegex(ValueError, "H11"):
            check_practice_guide(self.plan, derive(self.xml, self.book)[0])

    def test_declarations_reject_implicit_prompts_and_unknown_or_empty_fields(self):
        for change in (lambda d: d.pop("choices"), lambda d: d["choices"].pop("again"),
                       lambda d: d["choices"].update(bad=dict(text="?")),
                       lambda d: d["choices"]["again"].update(text=" "),
                       lambda d: d["choices"]["again"].update(default="B"),
                       lambda d: d["choices"]["again"].update(options=dict(C=dict(label="new"))),
                       lambda d: d["choices"]["again"].update(options=dict(B=dict(label=" "))),
                       lambda d: d["choices"]["again"].update(options={"A": dict(label="B")}),
                       lambda d: d.update(format="thaulian.practice-guide/v0.2")):
            plan = deepcopy(self.plan)
            change(plan)
            with self.subTest(mutation=change), self.assertRaises((ValueError, ValidationError)):
                PracticeGuideChoices(plan, self.book)
        del self.book["choices"]["first"]["options"]["A"]["label"]
        with self.assertRaises((ValueError, ValidationError)):
            PracticeGuideChoices(self.plan, self.book)

    def test_invalid_route_or_phrase_cannot_be_a_spare_note(self):
        for changes in (dict(route="B"), dict(id="absent")):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, "H12"):
                self.change.update(changes)
                PracticeGuideChoices(self.plan, self.book)
            self.change.update(route="path", id="b")
        self.prompt["options"]["B"]["phrases"].append(self.change)
        with self.assertRaisesRegex(ValueError, "H12"):
            PracticeGuideChoices(self.plan, self.book)

    def test_a_change_on_the_wrong_visit_or_with_bad_words_fails_only_when_selected(self):
        for change, code in ((dict(id="a"), "H12"), (dict(words=[dict(syllables=2, vocalise=False)]), "H4"),
                             (dict(joinAfter=1), "H12")):
            self.change.update(id="b")
            self.change.update(change)
            summary, default = self.audit()
            self.assertIsNone(default)
            self.assertEqual(summary["status"], "failed")
            self.assertEqual([row["picks"]["again"] for row in summary["failures"]], ["B", "B"])
            self.assertTrue(all(code in row["message"] for row in summary["failures"]))
            for k in change:
                self.change.pop(k)

    def test_same_number_of_syllables_does_not_authorize_transferring_translation(self):
        tree = ET.fromstring(self.xml)
        tree.findall("part/measure/note")[4].find("lyric/text").text = "移"
        self.xml = ET.tostring(tree)
        self.book["scoreSha256"] = sha256(self.xml).hexdigest()
        # Change just the second visit. The other one always sings from A.
        del self.book["choices"]["first"], self.plan["choices"]["first"]
        self.assertEqual(self.audit()[0]["status"], "passed")
        self.change["meaning"] = None
        self.assertEqual(self.audit()[0]["status"], "passed")
        del self.prompt["options"]["B"]["phrases"]
        summary, default = self.audit()
        self.assertIsNone(default)
        self.assertIn("H12", summary["failures"][0]["message"])

    def test_variant_that_turns_into_silence_is_not_a_fixed_phrase(self):
        self.book["choices"]["again"]["options"]["B"]["routes"]["path"] = dict(tacet=True)
        del self.prompt["options"]
        summary, _ = self.audit()
        self.assertEqual(summary["status"], "failed")
        self.assertTrue(all("H3" in k["message"] for k in summary["failures"]))

    def test_a_mark_found_on_another_option_is_reported_without_authorizing_its_sound(self):
        tree = ET.fromstring(self.xml)
        head = tree.findall("part/measure/note")[4]
        marks = ET.SubElement(ET.SubElement(head, "notations"), "articulations")
        ET.SubElement(marks, "staccato")
        self.xml = ET.tostring(tree)
        self.book["scoreSha256"] = sha256(self.xml).hexdigest()
        summary, default = self.audit()
        self.assertEqual(summary["status"], "passed")
        self.assertIsNotNone(default)
        self.assertEqual([row["count"] for row in summary["unresolvedMarks"]], [1, 1, 2])

    def test_only_the_alternative_conflicts_with_a_direction(self):
        tree = ET.fromstring(self.xml)
        tree.findall("part/measure/note")[4].find("pitch/step").text = "C"
        self.xml = ET.tostring(tree)
        self.book["scoreSha256"] = sha256(self.xml).hexdigest()
        directions = dict(format="thaulian.directions/v0.4", connections=[
            dict(at=5, routes=["path"], basis="practice", kind="sustain")])
        summary, _ = self.audit(directions=directions)
        self.assertEqual(summary["status"], "failed")
        self.assertEqual([k["picks"]["again"] for k in summary["failures"]], ["B", "B"])
        self.assertTrue(all("D7" in k["message"] for k in summary["failures"]))

    def test_all_options_are_checked_even_when_lines_use_another_clock(self):
        ticks = 3 * self.book["ticksPerQuarter"]
        self.plan["locations"][1]["tick"] *= 3
        self.plan["routes"][0]["phrases"][1]["tick"] *= 3
        summary, default = self.audit(ticks_per_quarter=ticks)
        self.assertEqual(summary["status"], "passed")
        self.assertIsNotNone(default)
        self.change["id"] = "a"
        summary, _ = self.audit(ticks_per_quarter=ticks)
        self.assertEqual(summary["status"], "failed")
        self.assertIn("H12", summary["failures"][0]["message"])
        self.plan.pop("choices")
        with self.assertRaisesRegex(ValueError, "H11"):
            self.audit(ticks_per_quarter=ticks)

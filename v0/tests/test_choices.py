"""Choices are atomic over the affected routes. A rendered version covers one selection."""
from copy import deepcopy
from itertools import product
import unittest
import xml.etree.ElementTree as ET

from score_expansion import Unresolved, derive
from test_assignments import across, book, every_tick, first, point, layer, written


def ending():
    raw = written([[1, 2], [3], [1, 2]], repeat=False)
    edit = book(raw, "LRM", dict(p="L", q="L", r="R"))
    for row in edit["routes"].values():
        row["passages"] = [across(point(2), point(3), "all", vocalPart="M")]
    options = {name: dict(label=name, routes={r: dict(vocalPart="R" if r == name else "L") for r in "pq"})
               for name in "pq"}
    edit["choices"] = dict(exit=across(point(3), "end", "all", basis="directive", default="q", options=options))
    return raw, edit


def options(route, names):
    return {name: dict(label=name, routes={route: dict(vocalPart=name)}) for name in names}


class Choices(unittest.TestCase):
    def test_complete_schedules_not_their_cross_product(self):
        raw, data = ending()
        before = deepcopy(data)
        baseline = derive(raw, data)
        for pick in "pq":
            result, _, _, report = derive(raw, data, picks={"exit": pick})
            self.assertEqual(report["picks"]["exit"]["option"], pick)
            for r in "pqr":
                self.assertEqual(every_tick(result, r)[::4],
                                 ["R" if r == "r" else "L", "M", "R" if r in (pick, "r") else "L"])
            self.assertEqual({x["route"] for x in report["picks"]["exit"]["under"]}, {"p", "q"})
        self.assertEqual(baseline, derive(raw, data, picks={"exit": "q"}))
        self.assertEqual(before, data)

    def test_invalid_choice_even_if_the_notes_would_match(self):
        raw, data = ending()
        for picks in ({"p": "L", "q": "L"}, {"exit": "unknown"}, {"exit": ["q"]}):
            with self.subTest(picks), self.assertRaises(ValueError):
                derive(raw, data, picks=picks)
        for mutation in ("different members", "unknown route", "unknown part", "no default",
                         "unknown default", "reference only", "gap", "overlap", "bad visit"):
            edit = deepcopy(data)
            choice = edit["choices"]["exit"]
            inactive = choice["options"]["p"]["routes"]
            if mutation == "different members":
                del inactive["p"]
            elif mutation == "unknown route":
                for row in choice["options"].values():
                    row["routes"]["s"] = dict(vocalPart="L")
            elif mutation == "unknown part":
                inactive["p"]["vocalPart"] = "extra"
            elif mutation == "no default":
                del choice["default"]
            elif mutation == "unknown default":
                choice["default"] = "absent"
            elif mutation == "reference only":
                choice["basis"] = "reference"
            elif mutation == "gap":
                del edit["routes"]["p"]["vocalPart"]
                edit["routes"]["p"]["passages"].append(across(point(1), point(2), "all", vocalPart="L"))
            elif mutation == "overlap":
                edit["choices"]["both"] = dict(choice)
            else:
                choice["visits"] = [1, 3]
            with self.subTest(mutation), self.assertRaises(ValueError):
                derive(raw, edit)

    def test_unrelated_choices_can_coincide(self):
        raw, data = ending()
        data["choices"]["third"] = across(point(3), "end", "all", basis="editor",
                                           default="R", options=options("r", "LR"))
        for pick, other in product("pq", "LR"):
            result = derive(raw, data, picks={"exit": pick, "third": other})[0]
            self.assertEqual([every_tick(result, n)[-1] for n in "pqr"],
                             ["R" if n == pick else "L" for n in "pq"] + [other])

    def test_inside_a_temporary_role_only_the_choice_interval_changes(self):
        raw, data = first()
        data["choices"] = dict(local=across(point(2, 1), point(2, 3), [2], basis="directive",
                                            default="V", options=options("b", "UV")))
        regular = derive(raw, data)[0]
        alternate, _, _, report = derive(raw, data, picks={"local": "U"})
        for name in "acd":
            self.assertEqual(regular["vocalLines"][name], alternate["vocalLines"][name])
        self.assertEqual(every_tick(alternate, "b")[16:21], list("VUUVY"))
        self.assertEqual(report["picks"]["local"]["under"],
                         [dict(route="b", measure=2, visit=2, at=1, ticks=2, vocalPart="V")])

    def test_choose_a_head_in_the_middle_of_a_syllable(self):
        # The existing word started before the selected chord. The new one starts later.
        doc = ET.fromstring(written([[1], [1]], repeat=False))
        bar = doc.findall("part/measure")[1]
        first_note = bar.find("note")
        first_note.remove(first_note.find("lyric"))
        other = deepcopy(first_note)
        other.find("pitch/step").text = "F"
        other.insert(0, ET.Element("chord"))
        bar.insert(1, other)
        raw = ET.tostring(doc)
        data = book(raw, "A", dict(a="A"))
        data["vocalParts"]["B"] = deepcopy(data["vocalParts"]["A"])
        for g, rank in zip("AB", ("highest", "lowest")):
            data["vocalParts"][g]["notesFrom"]["chord"] = rank
        data["choices"] = dict(one=across(point(2), point(2, 1), [1], basis="editor",
                                          default="A", options=options("a", "AB")))
        a, b = (derive(raw, data, picks={"one": g})[0]["vocalLines"]["a"] for g in "AB")
        self.assertEqual(a["syllables"], b["syllables"])
        self.assertEqual(a["syllables"][3]["notes"], 2)
        self.assertNotEqual(a["notes"][4]["pitch"], b["notes"][4]["pitch"])
        self.assertEqual(a["notes"][:4] + a["notes"][5:], b["notes"][:4] + b["notes"][5:])

    def test_changing_to_a_layer_without_a_word_is_not_a_melisma(self):
        raw = written([[1, 2]], repeat=False, no_words={(1, 2)})
        edit = book(raw, "AB", dict(a="A"))
        edit["choices"] = dict(one=across(point(1, 1), point(1, 2), "all", basis="editor",
                                          default="A", options=options("a", "AB")))
        derive(raw, edit)
        with self.assertRaisesRegex(Unresolved, "middle of a word"):
            derive(raw, edit, picks={"one": "B"})

    def test_undefined_unused_and_alternative_parts_are_distinct(self):
        raw, data = ending()
        data["vocalParts"]["extra"] = dict(notesFrom=layer(1), basis="editor")
        with self.assertRaisesRegex(ValueError, "unused.*extra"):
            derive(raw, data)
        data["choices"]["exit"]["options"]["p"]["routes"]["p"]["vocalPart"] = "extra"
        derive(raw, data)
        data["vocalParts"]["extra"]["passages"] = [across(point(3), "end", "all", notesFrom=layer(1))] * 2
        with self.assertRaisesRegex(ValueError, "assigned twice"):
            derive(raw, data)

    def test_a_choice_does_not_mask_a_hole_in_the_baseline(self):
        raw, data = first()
        data["choices"] = dict(local=across(point(2), point(3), [2], basis="directive", default="V",
                                             options=options("b", "UV")))
        del data["routes"]["b"]["passages"][1]
        with self.assertRaisesRegex(ValueError, "route b.*measure 2.*visit 2"):
            derive(raw, data)

    def test_pitch_only_score_can_be_assigned_without_making_up_syllables(self):
        from score_expansion import read_assignments
        raw = written([[1, 2], [3], [1, 2]], repeat=False, no_words={(1, 1), (1, 2), (2, 3), (3, 1), (3, 2)})
        _, data = ending()
        from hashlib import sha256
        data.update(scoreSha256=sha256(raw).hexdigest(), language="zxx")
        selected = read_assignments(raw, data, picks={"exit": "p"})
        self.assertEqual([e.layer_ordinal for e in selected.events["q"]][::4], [1, 3, 1])
        self.assertTrue(all(e.lyric_head is None for r in selected.events.values() for e in r))
        with self.assertRaises(Unresolved):
            derive(raw, data)

    def test_a_choice_inside_a_borrowed_word_must_retain_its_source(self):
        # The word starts one measure before the chord and lives on layer 1.
        doc = ET.fromstring(written([[1, 2], [1, 2]], repeat=False, no_words={(1, 2), (2, 2)}))
        bar = doc.findall("part/measure")[1]
        notes = bar.findall("note")
        notes[0].remove(notes[0].find("lyric"))
        extra = deepcopy(notes[4])
        extra.find("pitch/step").text = "F"
        extra.insert(0, ET.Element("chord"))
        bar.insert(list(bar).index(notes[4]) + 1, extra)
        raw = ET.tostring(doc)
        data = book(raw, ["source"], dict(x="source", y="lower"))
        for g, rank in zip(("lower", "upper"), ("lowest", "highest")):
            data["vocalParts"][g] = dict(notesFrom=dict(layer(2), chord=rank), wordsFrom=layer(1), basis="score")
        data["choices"] = dict(pitch=across(point(2), point(2, 1), "all", basis="directive",
                                            default="lower", options=options("y", ("lower", "upper"))))
        a, b = (derive(raw, data, picks={"pitch": g}) for g in ("lower", "upper"))
        self.assertNotEqual(a[0]["vocalLines"]["y"]["notes"][4]["pitch"], b[0]["vocalLines"]["y"]["notes"][4]["pitch"])
        self.assertEqual(a[0]["vocalLines"]["y"]["syllables"], b[0]["vocalLines"]["y"]["syllables"])
        self.assertEqual(b[0]["vocalLines"]["y"]["syllables"][3]["notes"], 2)
        del data["vocalParts"]["upper"]["wordsFrom"]
        self.assertEqual(derive(raw, data), a)
        with self.assertRaisesRegex(Unresolved, "middle of a word"):
            derive(raw, data, picks={"pitch": "upper"})

    def test_a_single_option_is_an_assignment(self):
        raw, edit = ending()
        del edit["choices"]["exit"]["options"]["p"]
        with self.assertRaises(ValueError):
            derive(raw, edit)

    def test_a_selection_cannot_hide_a_change_inside_a_sustained_note(self):
        raw = written([[1, 2]], repeat=False)
        doc = ET.fromstring(raw)
        m = doc.find("part/measure")
        m.find("note/duration").text = "4"
        for n in m.findall("note")[1:4]:
            m.remove(n)
        raw = ET.tostring(doc)
        data = book(raw, "AB", dict(x="A"))
        data["routes"]["x"]["passages"] = [across(point(1, 2), "end", "all", vocalPart="B")]
        data["choices"] = dict(which=across(point(1), "end", "all", basis="score", default="B",
                                            options=options("x", "AB")))
        with self.assertRaisesRegex(ValueError, "middle of this note"):
            derive(raw, data)

    def test_a_decision_can_belong_only_to_another_valid_selection(self):
        raw = written([[1, 2]], repeat=False)
        data = book(raw, "AB", dict(x="A"))
        data["choices"] = dict(which=across(point(1, 1), point(1, 2), "all", basis="score", default="A",
                                            options=options("x", "AB")))
        edit = dict(id="conditional", about="text", status="confirmed", basis="editor", routes=["x"],
                    where=[dict(layer(2), measure=1, at=1, visits=[1])], printed="行", value="停")
        data["decisions"] = [edit]
        alternate = derive(raw, data, picks={"which": "B"})
        self.assertEqual(alternate[0]["vocalLines"]["x"]["syllables"][1]["text"], "停")
        original = derive(raw, data)
        self.assertEqual(original[0]["vocalLines"]["x"]["syllables"][1]["text"], "行")
        self.assertEqual(original[3]["otherChoices"][0]["decision"], "conditional")
        edit["where"][0]["at"] = 3
        with self.assertRaisesRegex(ValueError, "nothing it could apply"):
            derive(raw, data)

    def test_explicit_joint_selection_is_recorded(self):
        raw, data = ending()
        self.assertEqual(derive(raw, data, picks={"exit": "p"})[3]["picks"]["exit"]["option"], "p")

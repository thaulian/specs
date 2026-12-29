"""Directions are editable before recording and cannot overwrite printed facts."""
import json
from pathlib import Path
import tempfile
import unittest

from jsonschema import ValidationError
from directions import check_directions
from package import pack, check, pack_performances
from validate import load, validate

EX = Path(__file__).resolve().parents[1] / "examples"
ID = "34ed6081-9e3b-4b30-a508-2191a38c24f1"


def direction(at=0, **fields):
    return dict(at=at, basis="directive", **fields)


class Directions(unittest.TestCase):
    def setUp(self):
        self.score = load(EX / "branches.json")
        self.target = dict(at=12, routes=["lower"], basis="practice")
        self.note = self.score["vocalLines"]["lower"]["notes"][-1]
        self.note["fall"] = {}
        validate(self.score)

    def verify(self, **fields):
        check_directions(dict(format="thaulian.directions/v0.4", **fields), self.score)

    def reject(self, rule, **fields):
        with self.assertRaisesRegex(ValueError, "^" + rule + " "):
            self.verify(**fields)

    def test_shape(self):
        for fields in ({}, dict(tempos=[]), dict(falls=[self.target]),
                       dict(falls=[dict(self.target, cents=1, basis="guess")]),
                       dict(releases=[dict(self.target, ticks=0)]),
                       dict(dynamics=[dict(self.target, level="p", until=16)]),
                       dict(dynamics=[dict(self.target, level="p", gain=1)])):
            with self.subTest(fields=fields), self.assertRaises(ValidationError):
                self.verify(**fields)

    def test_clock(self):
        first = direction(quartersPerMinute=75)
        later = direction(8, quartersPerMinute=90)
        stretch = direction(4, kind="ritardando", spans=[[2, 2], [2, 3]])
        self.verify(tempos=[first, later], stretches=[stretch, dict(stretch, at=8, kind="fermata")])
        for tempos in ([later], [first, first], [first, dict(later, at=7)],
                       [first, dict(later, at=16)], [dict(first, quartersPerMinute=float("inf"))]):
            self.reject("D2", tempos=tempos, stretches=[stretch])
        for kind in ("ritardando", "fermata", "accelerando"):
            for width in (2, 4, 6):
                item = dict(stretch, kind=kind, spans=[[4, width]])
                if (width < 4 if kind == "accelerando" else width > 4):
                    self.verify(stretches=[item])
                else:
                    self.reject("D2", stretches=[item])
        self.reject("D2", stretches=[stretch, dict(stretch, at=7)])
        self.reject("D2", stretches=[dict(stretch, at=13)])

    def test_half_step_without_tempo(self):
        depth = dict(self.target, cents=100, basis="directive")
        length = dict(self.target, ticks=2)
        self.verify(falls=[depth])
        self.verify(falls=[depth, length])
        self.reject("D5", falls=[depth, depth])
        self.reject("D5", falls=[dict(depth, cents=6400)])
        self.reject("D5", falls=[dict(depth, routes=["upper"])])
        self.reject("D3", falls=[dict(depth, routes=["unknown"])])
        self.reject("D3", falls=[dict(depth, at=13)])
        self.note["fall"]["ticks"] = 2
        self.verify(falls=[depth])
        self.reject("D5", falls=[length])
        self.reject("D5", releases=[dict(self.target, ticks=2)])

    def test_override_keeps_printed_value(self):
        self.note["fall"] = dict(cents=200, ticks=2)
        validate(self.score)
        half = dict(self.target, cents=100, basis="directive")
        self.verify(falls=[half])
        self.verify(falls=[dict(half, ticks=1)], releases=[dict(self.target, ticks=2)])
        self.assertEqual(self.note["fall"], dict(cents=200, ticks=2))
        for basis in ("score", "practice"):
            self.reject("D5", falls=[dict(half, basis=basis)])
        self.reject("D5", falls=[half, half])
        self.reject("D5", falls=[dict(half, ticks=4)])

    def group_score(self, *schedule, scale=1):
        """Four routes with identical notes. Only their declared memberships vary."""
        groups = [(0, "xxyy"), *schedule]
        lines = {}
        for i, route in enumerate("abcd"):
            lines[route] = dict(groups=[dict(at=t * scale, group=labels[i]) for t, labels in groups],
                                notes=[dict(at=0, ticks=4 * scale, pitch=62, fall={}),
                                       dict(at=7 * scale, ticks=scale, pitch=65, fall={})],
                                syllables=[dict(text="la", lang="zxx", notes=1),
                                           dict(text="li", lang="zxx", notes=1)])
        self.score = dict(format="thaulian.vocal-lines/v0.1", ticksPerQuarter=scale,
                          measures=[dict(source="one", ticks=12 * scale, visit=1)], vocalLines=lines)
        validate(self.score)
        return direction(0, routes=["a"], ticks=scale, cents=100, borrow=3 * scale)

    def test_borrow_is_unchanged_by_renaming_or_unrelated_members(self):
        from copy import deepcopy

        for schedule in ([(4, "zzyy")], [(4, "yyxx")], [(4, "zzxx"), (5, "wwyy")],
                         [(4, "xxyy")], [(5, "xxyz")], [(4, "zzyx"), (6, "zzxx")]):
            with self.subTest(schedule=schedule):
                tail = self.group_score(*schedule)
                original = deepcopy(self.score)
                self.verify(falls=[tail])
                self.score["vocalLines"] = dict(reversed(self.score["vocalLines"].items()))
                self.verify(falls=[tail])
                self.assertEqual(self.score, original)

    def test_borrow_cannot_add_lose_or_exchange_members_even_briefly(self):
        for schedule in ([(4, "xyyy")], [(6, "xxxy")], [(4, "xxxx")], [(5, "xyxy")],
                         [(4, "yyxx"), (6, "yyxy")], [(4, "zzyy"), (5, "zxyy")],
                         [(5, "xyxy"), (6, "xxyy")]):
            with self.subTest(schedule=schedule):
                tail = self.group_score(*schedule)
                self.reject("D5", falls=[tail])
                self.verify(falls=[{k: v for k, v in tail.items() if k != "borrow"}])

    def test_borrow_uses_the_members_just_before_the_end_and_excludes_its_last_boundary(self):
        # C joins before the original note ends. All three stay together during the extension.
        tail = self.group_score((3, "xxxy"), (4, "zzzy"), (7, "xxyy"))
        self.verify(falls=[tail])
        self.reject("D5", falls=[dict(tail, borrow=4)])  # next note
        for scale in (1, 2**55 + 1):
            tail = self.group_score((4, "yyxx"), (7, "yxxx"), scale=scale)
            self.verify(falls=[tail])
            for row in self.score["vocalLines"].values():
                row["groups"][-1]["at"] -= 1
            validate(self.score)
            self.reject("D5", falls=[tail])

    def test_borrow_checks_each_route_and_each_interval(self):
        tail = self.group_score((5, "xxyz"), (9, "wxyz"))
        self.verify(falls=[tail])
        self.reject("D5", falls=[dict(tail, routes=["a", "c"])])
        second = direction(7, routes=["a"], ticks=1, borrow=1)
        self.verify(falls=[second, tail])
        self.reject("D5", falls=[tail, dict(second, borrow=2)])

    def test_groups_for_borrow_and_source_comparison_come_from_the_same_memberships(self):
        from copy import deepcopy
        from vocal_lines_match import check_vocal_lines

        self.group_score()
        reference = deepcopy(self.score)
        tail = self.group_score((4, "yyxx"), (5, "zzww"), (6, "wwzz"))
        self.verify(falls=[tail])
        check_vocal_lines(reference, self.score)
        # A remains its group's alphabetically first member even when B is replaced by C.
        tail = self.group_score((4, "yyxx"), (5, "yxyx"), (6, "yyxx"))
        self.reject("D5", falls=[tail])
        with self.assertRaisesRegex(ValueError, "vocal-lines.json/groups"):
            check_vocal_lines(reference, self.score)

    def test_borrow_accepts_the_same_members_under_another_name(self):
        from copy import deepcopy

        self.score = load(EX / "round.json")
        line = self.score["vocalLines"]["solo"]
        line["notes"][0].update(ticks=1, fall={})
        line["syllables"][0]["notes"] = 1
        line["syllables"].insert(1, dict(lang="cmn", text="風", notes=1))
        self.score["vocalLines"]["second"] = deepcopy(line)
        tail = direction(0, routes=["solo"], ticks=1, borrow=1)
        for copy in self.score["vocalLines"].values():
            copy["groups"].append(dict(at=1, group="renamed"))
        validate(self.score)
        self.verify(falls=[tail])
        for copy in self.score["vocalLines"].values():
            copy["groups"][1]["at"] = 2
        validate(self.score)
        self.verify(falls=[tail])

    def test_borrow_until_attack(self):
        self.note["ticks"] = 2
        validate(self.score)
        tail = dict(self.target, borrow=2, ticks=2)
        self.verify(falls=[tail])
        self.reject("D5", falls=[dict(tail, borrow=3)])
        self.reject("D5", falls=[dict(tail, ticks=4)])
        cut = dict(self.target, ticks=1)
        self.reject("D4", falls=[tail], releases=[cut])
        self.reject("D4", releases=[cut, cut])
        self.reject("D4", releases=[dict(cut, ticks=2)])
        line = self.score["vocalLines"]["lower"]
        line["notes"].append(dict(at=15, ticks=1, pitch=63))
        line["syllables"].append(dict(text="Lu", lang="it", notes=1))
        validate(self.score)
        self.reject("D5", falls=[tail])
        self.verify(falls=[dict(tail, borrow=1)])
        line["groups"].append(dict(at=14, group="new"))
        validate(self.score)
        self.verify(falls=[dict(tail, borrow=1)])

    def test_score_group_can_have_different_endings(self):
        from copy import deepcopy

        self.score = load(EX / "round.json")
        line = self.score["vocalLines"]["solo"]
        line["notes"][-1].update(ticks=1, fall={})
        self.score["vocalLines"]["other"] = deepcopy(line)
        validate(self.score)
        self.verify(releases=[direction(0, routes=["solo"], ticks=1)])
        self.verify(falls=[direction(6, routes=["other"], ticks=1, borrow=1, cents=100)])
        self.assertEqual(line, self.score["vocalLines"]["other"])

    def test_connections(self):
        self.score = load(EX / "round.json")
        line = self.score["vocalLines"]["solo"]
        first, second, third, last = line["notes"]
        row = direction(2, routes=["solo"], kind="sustain")
        self.reject("D7", connections=[row])
        second["pitch"] = first["pitch"]
        validate(self.score)
        self.verify(connections=[row])
        self.reject("D7", connections=[row], releases=[direction(routes=["solo"], ticks=1)])
        with self.assertRaises(ValidationError):
            self.verify(connections=[dict(row, kind="unknown")])
        for at in (0, 1, 6, 8):
            self.reject("D7", connections=[dict(row, at=at)])
        self.reject("D7", connections=[row, row])
        self.reject("D7", connections=[dict(row, routes=["solo","other"])])
        line["syllables"].pop(1)
        line["syllables"][0]["notes"] = 3
        validate(self.score)
        self.verify(connections=[row, dict(row, at=4)])
        first["fall"] = {}
        validate(self.score)
        self.reject("D7", connections=[row])
        del first["fall"]
        for note in (first, second):
            del note["ticks"]
            note["heads"] = [dict(ticks=2, marks=["staccato"])]
            validate(self.score)
            self.reject("D7", connections=[row])
            note["ticks"] = note.pop("heads")[0]["ticks"]

    def test_independent_dynamic_targets(self):
        level = dict(self.target, level="mp")
        ramp = dict(self.target, change="louder", until=16)
        self.verify(dynamics=[ramp, level, dict(level, routes=["upper"], level="p")])
        self.reject("D6", dynamics=[level, level])
        self.reject("D6", dynamics=[ramp, dict(level, at=13)])
        self.reject("D6", dynamics=[ramp, dict(ramp, at=14)])
        for end in (12, 17):
            self.reject("D6", dynamics=[dict(ramp, until=end)])

    def test_recording_survives_revision(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            first, revised = root / "first", root / "revised"
            pack(EX / "round.json", first, ID, "Test", [])
            pack(EX / "round.json", revised, ID, "Test", [], directions=EX / "directions.json")
            self.assertIn("directions.json", check(revised)["files"])
            timing = load(EX / "performances.json")
            files = {track["file"] for v in timing["versions"].values()
                     for mix in v["mixes"].values() for track in mix["tracks"].values()}
            for name in files:
                (root / name).write_bytes(b"opaque")
            pack_performances(first, EX / "performances.json", root / "take",
                              "74ed6081-9e3b-4b30-a508-2191a38c24f1", "Take", [root / f for f in files])
            check(root / "take", score=revised)
            with self.assertRaisesRegex(ValueError, "D3"):
                pack(EX / "branches.json", root / "bad", ID, "Test", [], directions=EX / "directions.json")
            self.assertFalse((root / "bad").exists())

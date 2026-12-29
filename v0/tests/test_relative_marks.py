"""Check the sounding extent, pitched part and tie boundary independently of a voice engine."""

from copy import deepcopy
import unittest
from jsonschema import ValidationError
from directions import check_directions, require_resolved_marks
from validate import validate

OLD = "thaulian.directions/v0.2"
CURRENT = "thaulian.directions/v0.4"


def source(heads=None):
    heads = heads or [dict(ticks=8, marks=["scoop", "staccato"])]
    note = dict(at=0, pitch=62, heads=heads)
    line = dict(
        groups=[dict(at=0, group="a")],
        notes=[note, dict(at=8, pitch=62, ticks=8)],
        syllables=[dict(lang="cmn", text=t, notes=1) for t in "水聲"],
    )
    score = dict(
        format="thaulian.vocal-lines/v0.1",
        ticksPerQuarter=4,
        measures=[dict(source="1", visit=1, ticks=16)],
        vocalLines=dict(a=line),
    )
    validate(score)
    return score


def sign(effect, at=0, mark="scoop", **kw):
    return dict(basis="directive", effect=effect, mark=mark, where=[dict(routes=["a"], at=at)], **kw)


def proof(score):
    marks = []
    for n in score["vocalLines"]["a"]["notes"]:
        at = n["at"]
        for head in n.get("heads", ()):
            for mark in head.get("marks", ()):
                marks.append(dict(route="a", category="articulations", mark=mark, expandedAt=at))
            at += head["ticks"]
    return dict(sourceTicksPerQuarter=score["ticksPerQuarter"], sourceMarks=marks)


class RelativeMarks(unittest.TestCase):
    def setUp(self):
        self.score = source()
        self.note = self.score["vocalLines"]["a"]["notes"][0]
        self.scoop = sign("scoop", cents=100)
        self.short = sign("durationRatio", mark="staccato", sounding="1/2")
        self.target = dict(routes=["a"], at=0, basis="directive")

    def apply(self, *rows, **other):
        return check_directions(
            dict(format=CURRENT, marks=list(rows), **other), self.score, report=proof(self.score)
        )

    def test_legacy_grammars_reject_new_features(self):
        self.scoop["where"][0]["occurrence"] = 1
        with self.assertRaises(ValidationError):
            check_directions(dict(format="thaulian.directions/v0.3", marks=[self.scoop]), self.score)
        self.note["heads"][0]["marks"].append("scoop")
        with self.assertRaises(ValidationError):
            validate(dict(self.score, format="thaulian.vocal-lines/v0"))

    def test_occurrence_counts_same_names_before_any_resolution(self):
        self.note["heads"][0]["marks"].append("scoop")
        second = self.scoop["where"][0]
        first = sign("plain")
        first["where"][0]["occurrence"] = 1
        for number in (None, 3):
            if number:
                second["occurrence"] = number
            with self.assertRaisesRegex(ValueError, "D9"):
                self.apply(first, self.scoop)
        second["occurrence"] = 2
        review = self.apply(self.scoop, self.short)
        self.assertEqual(review["unresolvedMarks"], [dict(route="a", at=0, mark="scoop", occurrence=1)])
        self.assertEqual(review["effects"][1]["occurrence"], 2)
        self.assertFalse(self.apply(self.scoop, self.short, first)["unresolvedMarks"])
        with self.assertRaisesRegex(ValueError, "D9"):
            self.apply(first, first)
        for spelling in ("2.0", "2e0"):
            second["occurrence"] = float(spelling)
            self.assertEqual(self.apply(self.scoop, self.short), review)
        for number in (0, -1, True, 1.5):
            second["occurrence"] = number
            with self.assertRaises(ValidationError):
                self.apply(self.scoop)

    def test_structured_source_and_effect_must_agree_at_the_named_occurrence(self):
        tag = dict(category="articulations", mark="tenuto")
        mark = dict(other="tenuto", notation=tag)
        self.note["heads"][0]["marks"] = [dict(other="tenuto"), mark]
        rows = [sign("plain", mark="tenuto"), sign("fullValue", mark="tenuto")]
        for i, row in enumerate(rows, 1):
            row["where"][0]["occurrence"] = i
        data = dict(format=CURRENT, marks=rows)
        source = dict(route="a", expandedAt=0, other="tenuto", **tag)
        report = dict(sourceTicksPerQuarter=4, sourceMarks=[source, dict(source)])
        require_resolved_marks(check_directions(data, self.score, report=report))
        tag["category"] = "technical"
        with self.assertRaisesRegex(ValueError, "D9"):
            check_directions(data, self.score)
        rows[1]["effect"] = "plain"
        with self.assertRaisesRegex(ValueError, "D9"):
            check_directions(data, self.score, report=report)
        self.note["heads"][0]["marks"] = [dict(other="scoop")]
        with self.assertRaisesRegex(ValueError, "D9"):
            check_directions(dict(format=CURRENT, marks=[self.scoop]), self.score)

    def test_shorter_sound_still_starts_on_the_beat_and_leaves_a_pitched_window(self):
        before = deepcopy(self.score)
        review = self.apply(self.scoop, self.short)
        self.assertEqual(self.score, before)
        short, scoop = review["effects"]
        self.assertEqual((short["until"], scoop["at"], scoop["before"]), (4, 0, 4))
        self.assertEqual(self.score["vocalLines"]["a"]["notes"][1]["at"], 8)
        with self.assertRaisesRegex(ValueError, "unsupported effect"):
            require_resolved_marks(review)
        self.assertEqual(require_resolved_marks(review, supported_effects={"scoop", "durationRatio"}), [])

    def test_shortening_is_an_explicit_ratio_for_a_mark_not_an_implicit_reading_rule(self):
        self.note["heads"][0]["marks"] = [{"other": "accent"}]
        item = sign("durationRatio", mark="accent", sounding="3/4")
        report = check_directions(dict(format=CURRENT, marks=[item]), self.score)
        self.assertEqual(report["effects"][0]["until"], 6)
        with self.assertRaisesRegex(ValueError, "unverifiedMarks"):
            require_resolved_marks(report, supported_effects={"durationRatio"})

    def test_a_fall_cannot_consume_the_scoop_or_borrow_after_a_cut(self):
        self.note["fall"] = {}
        review = self.apply(self.scoop, self.short, falls=[dict(self.target, ticks=2)])
        self.assertEqual(review["effects"][1]["before"], 2)
        self.assertTrue(self.apply(self.scoop, self.short)["effects"][1]["needsFallTiming"])
        for extras in (dict(ticks=4), dict(ticks=5), dict(borrow=1)):
            with self.subTest(extras=extras), self.assertRaises(ValueError):
                self.apply(self.scoop, self.short, falls=[dict(self.target, **extras)])

    def test_the_continuation_dips_and_the_first_head_scoops(self):
        self.score = source([dict(ticks=4, marks=["scoop"]), dict(ticks=4, marks=["scoop"])])
        dip = sign("dip", at=4, cents=80)
        got = self.apply(dip, self.scoop)["effects"]
        self.assertEqual(
            [(r["effect"], r["at"], r["before"]) for r in got], [("scoop", 0, 4), ("dip", 4, 8)]
        )
        for wrong in (sign("dip", at=0, cents=80), sign("scoop", at=4, cents=80)):
            with self.assertRaisesRegex(ValueError, "D9"):
                self.apply(wrong)
        self.score["vocalLines"]["a"]["notes"][0]["fall"] = dict(ticks=4, cents=110)
        with self.assertRaisesRegex(ValueError, "D9"):
            self.apply(dip, self.scoop)

    def test_cannot_shorten_a_tie_or_apply_a_second_release(self):
        with self.assertRaisesRegex(ValueError, "D9"):
            self.apply(self.short, releases=[dict(self.target, ticks=1)])
        self.score = source([dict(ticks=4, marks=["staccato"]), dict(ticks=4)])
        with self.assertRaisesRegex(ValueError, "D9"):
            self.apply(self.short)

    def test_exact_units_and_closed_effect_shapes(self):
        for row in (
            dict(self.scoop, cents=0),
            dict(self.scoop, cents=6300),
            dict(self.scoop, cents=True),
            dict(self.scoop, mark="staccato"),
            dict(self.short, cents=1),
            dict(self.short, sounding="2/4"),
            dict(self.short, sounding="3/2"),
            dict(self.short, sounding="1/3"),
            dict(self.short, sounding=0.5),
            dict(self.short, sounding="1/2\n"),
            sign("plain", cents=50),
            sign("scoop"),
            sign("dip"),
            sign("durationRatio"),
            dict(self.short, basis="practice"),
        ):
            with self.subTest(row=row), self.assertRaises((ValidationError, ValueError)):
                self.apply(row)
        temp = dict(self.short, basis="practice", question="要縮短多少？")
        self.assertEqual(len(self.apply(temp)["pending"]), 1)

    def test_old_versions_cannot_grow_new_effects(self):
        for sign in (self.scoop, self.short):
            with self.assertRaises(ValidationError):
                check_directions(dict(format=OLD, marks=[sign]), self.score)

    def test_interior_printed_level_does_not_truncate_a_printed_span(self):
        span = dict(self.target, basis="score", change="louder", until=12)
        level = dict(self.target, basis="score", at=6, level="mf")
        check_directions(dict(format=CURRENT, dynamics=[level, span]), self.score)
        for rows in ([level], [level, span]):
            with self.assertRaises(ValidationError):
                check_directions(dict(format=OLD, dynamics=rows), self.score)
        for tag, rows in (
            (CURRENT, [dict(level, basis="practice"), span]),
            (CURRENT, [level, dict(span, basis="practice")]),
            (CURRENT, [level, span, level]),
            (CURRENT, [span, dict(span, at=6, until=16)]),
        ):
            with self.subTest(tag=tag, rows=rows), self.assertRaisesRegex(ValueError, "D6"):
                check_directions(dict(format=tag, dynamics=rows), self.score)

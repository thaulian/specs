"""An explicit connection changes an attack, not the syllable or note boundaries."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from jsonschema import ValidationError
from directions import check_directions
from package import pack, read_score
from validate import validate


def study():
    line = dict(groups=[dict(at=0, group="together")],
                notes=[dict(at=0, ticks=2, pitch=60), dict(at=2, ticks=2, pitch=60)],
                syllables=[dict(text="la", lang="it", notes=1), dict(text="a", lang="it", notes=1)])
    return dict(format="thaulian.vocal-lines/v0.1", ticksPerQuarter=2,
                measures=[dict(source="a", visit=1, ticks=4)], vocalLines={"singer": line})


def hold(at=2, routes=("singer",)):
    return dict(kind="sustain", at=at, basis="practice", routes=list(routes))


def instructions(*rows, **extra):
    return dict(format="thaulian.directions/v0.4", connections=list(rows), **extra)
from vocal_digest import canonical as jcs


class Connections(unittest.TestCase):
    def test_for_one_singer_only_keep_both_syllables_and_notes(self):
        score = study()
        score["vocalLines"]["peer"] = deepcopy(score["vocalLines"]["singer"])
        validate(score)
        before = deepcopy(score)
        data = instructions(hold())
        check_directions(data, score)
        self.assertEqual(score, before)
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            lines, directions, archive = root / "source", root / "rules", root / "song"
            lines.write_text(json.dumps(before))
            directions.write_text(json.dumps(data))
            pack(lines, archive, "1bf5ea08-16a0-4bd0-aa97-b47055d8b7ca", "Study", [], directions=directions)
            result = read_score(archive)
            self.assertEqual(result.manifest["format"], "thaulian.package/v0.8")
            self.assertEqual(result.files["vocal-lines.json"], jcs(lines.read_bytes()))
            self.assertEqual(result.files["directions.json"], jcs(directions.read_bytes()))

    def test_each_visit_and_each_join_has_an_independent_address(self):
        score = study()
        score["measures"].append(dict(source="a", visit=2, ticks=4))
        line = score["vocalLines"]["singer"]
        line["notes"].extend([dict(at=4, ticks=2, pitch=60), dict(at=6, ticks=2, pitch=60)])
        line["syllables"].extend(deepcopy(line["syllables"]))
        validate(score)
        check_directions(instructions(hold(6)), score)
        check_directions(instructions(hold(2), hold(6)), score)
        # The middle syllable can itself have two notes.
        line["syllables"] = [line["syllables"][0], dict(text="a", lang="it", notes=2), line["syllables"][-1]]
        validate(score)
        check_directions(instructions(hold(2), hold(4), hold(6)), score)

    def test_a_tie_has_no_new_attack_at_an_internal_head(self):
        score = study()
        first = score["vocalLines"]["singer"]["notes"][0]
        del first["ticks"]
        first["heads"] = [dict(ticks=1), dict(ticks=1)]
        validate(score)
        check_directions(instructions(hold()), score)
        with self.assertRaisesRegex(ValueError, "^D7 "):
            check_directions(instructions(hold(1)), score)

    def test_same_constraints_on_both_sides_of_a_syllable_boundary(self):
        for problem in ("gap", "pitch", "release", "fall", "first mark", "second mark",
                        "duplicate", "unknown route", "no predecessor", "between notes"):
            with self.subTest(problem):
                score = study()
                first, second = score["vocalLines"]["singer"]["notes"]
                data = instructions(hold())
                if problem == "gap":
                    first["ticks"] = 1
                elif problem == "pitch":
                    second["pitch"] += 1
                elif problem == "release":
                    data["releases"] = [dict(at=0, basis="practice", routes=["singer"], ticks=1)]
                elif problem == "fall":
                    first["fall"] = {}
                elif problem.endswith("mark"):
                    note = first if problem == "first mark" else second
                    del note["ticks"]
                    note["heads"] = [dict(ticks=2, marks=["staccato"])]
                elif problem == "duplicate":
                    data["connections"].append(dict(hold(), basis="directive"))
                elif problem == "unknown route":
                    data = instructions(hold(routes=("singer", "absent")))
                elif problem == "no predecessor":
                    data = instructions(hold(0))
                else:
                    data = instructions(hold(3))
                validate(score)
                with self.assertRaisesRegex(ValueError, "^D7 "):
                    check_directions(data, score)

    def test_validation_does_not_judge_pronunciation_or_rewrite_a_consonant(self):
        score = study()
        right = score["vocalLines"]["singer"]["syllables"][1]
        right.update(text="ta", reading="ta")
        validate(score)
        before = deepcopy(score)
        # The author must reject this reading for a continuous vowel. Checking
        # note boundaries cannot establish that the sung onset has no consonant.
        check_directions(instructions(hold()), score)
        self.assertEqual(score, before)

    def test_old_and_unknown_identifiers_are_not_admitted_under_the_new_rule(self):
        score = study()
        check_directions(dict(instructions(hold()), format="thaulian.directions/v0.4"), score)
        for tag in ("v0", "v0.1", "v0.02", "v0.6"):
            with self.subTest(tag), self.assertRaises(ValidationError) as problem:
                check_directions(dict(instructions(hold()), format="thaulian.directions/" + tag), score)
            self.assertEqual(list(problem.exception.path), ["format"])

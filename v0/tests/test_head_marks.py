"""Written marks belong to noteheads even when a tie suppresses the attack."""
import json
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from jsonschema import Draft202012Validator, ValidationError

from ensemble import build, synthesis, write_plan
from package import pack
from performances import check_performances
from routes import check, compile_lines, dag
from validate import load, validate, validator


def marked(*marks):
    return dict(heads=[dict(ticks=8, marks=list(marks))])


def tied(*marks):
    continuation = dict(ticks=5)
    if marks:
        continuation["marks"] = list(marks)
    return dict(heads=[dict(ticks=3), continuation])


def voice(fields, groups=((0, "g"),)):
    return dict(groups=[dict(at=t, group=g) for t, g in groups],
                notes=[dict(at=0, pitch=65, **fields)],
                syllables=[dict(text="lu", lang="xx", notes=1)])


def score(**parts):
    return dict(format="thaulian.vocal-lines/v0.1", ticksPerQuarter=4,
                measures=[dict(source="m", visit=1, ticks=8)], vocalLines=parts)


class WrittenMarks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        schema = load(Path(__file__).resolve().parents[1] / "schemas" / "practice.schema.json")
        Draft202012Validator.check_schema(schema)
        cls.practice = Draft202012Validator(schema).evolve(schema=schema["$defs"]["word"])

    def shapes(self, fields, valid):
        beat = dict(at=0, **fields)
        word = dict(text="lu", lang="xx", vocalise=False, syllables=[dict(text="lu", notes=1)], notes=[{"1": [0, 1]}], pitches=[65],
                    rhythm=dict(ticksPerQuarter=4, notes=[beat]))
        with self.subTest(fields=fields):
            self.assertEqual(self.practice.is_valid(word), valid)
            self.assertEqual(validator.is_valid(score(a=voice(fields))), valid)

    def test_both_schemas(self):
        other = {"other": "記號原文"}
        for fields in (dict(ticks=8), marked("scoop", "scoop"), marked(other, dict(other)), marked("scoop"), marked("staccato"), marked(other),
                       tied(), tied("scoop"), tied("scoop", "staccato", other),
                       dict(heads=[dict(ticks=4, marks=["scoop"]), dict(ticks=4)]),
                       dict(heads=[dict(ticks=4, marks=["scoop"]), dict(ticks=4, marks=["scoop"])]),
                       *(dict(ticks=8, fall=f) for f in ({}, dict(ticks=2), dict(cents=125))),
                       dict(tied("staccato"), fall=dict(ticks=2, cents=125))):
            self.shapes(fields, True)
            validate(score(a=voice(fields)))
        legacy = dict(kind="scoop", offset=0)
        for fields in ({}, dict(tied(), ticks=8), dict(heads=[]), dict(heads=[dict(ticks=8)]),
                       dict(heads=[dict(marks=["scoop"])]), dict(heads=[dict(ticks=8), {}]),
                       dict(heads=[dict(ticks=8, pitch=65, marks=["scoop"])]),
                       dict(ticks=8, marks=[legacy]), dict(ticks=8, tieOffsets=[3]),
                       dict(ticks=8, fallTicks=1, fallCents=200),
                       marked(),
                       marked({}), marked(legacy), marked({"other": ""}),
                       marked({"other": 1}), marked(dict(other, cents=100)),
                       marked("fall"), marked("slide"), dict(ticks=8, fall=None),
                       dict(ticks=8, fall=dict(depth=125))):
            self.shapes(fields, False)
        for bad in (False, 0, -1, 0.5):
            self.shapes(dict(ticks=bad), False)
            self.shapes(dict(heads=[dict(ticks=3), dict(ticks=bad)]), False)
            for key in ("ticks", "cents"):
                self.shapes(dict(ticks=8, fall={key: bad}), False)

    def test_duration_sums_every_head(self):
        fields = dict(heads=[dict(ticks=1), dict(ticks=2), dict(ticks=5)])
        data = score(a=voice(fields))
        plan = build(data)
        self.assertEqual(plan["tracks"][0]["phrases"][0]["end"], 8)
        self.assertEqual(plan["nodes"][0]["heads"], fields["heads"])
        synthesis(plan)
        for f in (dict(heads=fields["heads"] + [dict(ticks=1)]),
                  dict(fields, fall=dict(ticks=8)), dict(fields, fall=dict(cents=6501))):
            with self.subTest(fields=f), self.assertRaises((ValueError, ValidationError)):
                validate(score(a=voice(f)))

    def test_membership_changes_take_effect_before_marks(self):
        a = voice(tied("scoop"))
        plain = dict(ticks=8)
        validate(score(a=a, b=voice(plain, [(0, "b"), (4, "g")])))
        validate(score(a=a, b=voice(plain, [(0, "g"), (3, "b")])))
        pair = tied("scoop", "staccato")
        for b in (voice(plain, [(0, "b"), (3, "g")]), voice(plain, [(0, "g"), (4, "b")]),
                  voice(tied("staccato")), voice(pair), voice(tied())):
            with self.subTest(b=b), self.assertRaisesRegex(ValueError, "disagree at 3"):
                validate(score(a=a, b=b))
        validate(score(a=voice(pair), b=voice(pair)))
        fall = dict(pair, fall=dict(ticks=5, cents=125))
        validate(score(a=voice(fall), b=voice(fall)))

    def test_graph_keeps_the_evidence_but_no_extra_attack(self):
        a = voice(tied("scoop"))
        b = voice(dict(heads=[dict(ticks=1), dict(ticks=2), dict(ticks=5, marks=["scoop"])]))
        data = score(a=a, b=b, c=a)
        original = json.dumps(data)
        graph = dag(data)
        self.assertEqual(graph["paths"], {"a": [0], "b": [0], "c": [0]})
        self.assertTrue(graph["nodes"][0]["attack"])
        self.assertEqual(len(build(data)["tracks"]), 1)
        self.assertEqual(json.dumps(data), original)

    def test_plain_and_tied_share_a_performance(self):
        data = score(a=voice(dict(ticks=8)), b=voice(tied()))
        self.assertEqual(len(dag(data)["nodes"]), 1)
        self.assertEqual(len(build(data)["tracks"]), 1)

    def test_unmeasured_falls_at_release(self):
        for fall in ({}, {"cents": 200}):
            a = voice(dict(ticks=8, fall=fall))
            validate(score(a=a, b=voice(dict(tied(), fall=fall))))
            with self.assertRaisesRegex(ValueError, "disagree at 8"):
                validate(score(a=a, b=voice(dict(ticks=8))))
            # Only the group immediately before release shares the ending.
            validate(score(a=a, b=voice(dict(ticks=8), [(0, "g"), (7, "b")])))
        with self.assertRaisesRegex(ValueError, "disagree at 8"):
            validate(score(a=a, b=voice(dict(ticks=8, fall={}))))

    def test_independent_schema_copies_match(self):
        practice = self.practice.schema["properties"]["rhythm"]["properties"]["notes"]["items"]
        root = load(Path(__file__).resolve().parents[1] / "schemas" / "practice.schema.json")
        for key in ("head", "otherMark", "fall"):
            self.assertEqual(root["$defs"][key], validator.schema["$defs"][key])
        note = validator.schema["$defs"]["note"]
        self.assertEqual(practice["oneOf"], note["oneOf"])
        for key in ("heads", "ticks", "fall"):
            self.assertEqual(practice["properties"][key], note["properties"][key])

    def test_mark_order_does_not_split_shared_notes_or_tracks(self):
        marks = ["scoop", "staccato", {"other": "記號原文"}]
        data = score(a=voice(tied(*marks)), b=voice(tied(*reversed(marks))))
        self.assertEqual(dag(data)["paths"], {"a": [0], "b": [0]})
        self.assertEqual(len(build(data)["tracks"]), 1)
        data["vocalLines"]["b"] = voice(tied("scoop", "staccato", {"other": "不同記號"}))
        with self.assertRaisesRegex(ValueError, "disagree at 3"):
            validate(data)

    def test_other_marks_compare_exact_text_in_any_order(self):
        marks = [{"other": "é"}, {"other": "e\u0301"}]
        notes = score(a=voice(tied(*marks)), b=voice(tied(*reversed(marks))))
        self.assertEqual(len(dag(notes)["nodes"]), 1)
        self.shapes(tied(marks[0], marks[0]), True)
        with self.assertRaisesRegex(ValueError, "disagree at 3"):
            validate(score(a=voice(tied(*marks)), b=voice(tied(*marks, marks[0]))))
        with self.assertRaisesRegex(ValueError, "disagree at 3"):
            validate(score(a=voice(tied(marks[0])), b=voice(tied(marks[1]))))

    def test_alternative_is_checked_even_if_not_selected(self):
        a, b = voice(tied("scoop")), voice(dict(ticks=8))
        option = dict(ticks=8, id="entry", default="one", options={
            "one": dict(label="A", line=a), "two": dict(label="B", line=b)})
        data = score()
        del data["vocalLines"]
        data.update(format="thaulian.routes/v0.1", routes={"a": [option]})
        self.assertEqual(check(data), score(a=a))
        self.assertEqual(compile_lines(data, {"entry": "two"}), score(a=b))
        self.assertEqual(synthesis(build(data, picks={"entry": "two"}))["vocalLines"]["unit-0"]["notes"],
                         b["notes"])
        data["routes"]["b"] = [dict(ticks=8, line=a)]
        with self.assertRaisesRegex(ValueError, "disagree at 3"):
            check(data)

    def test_plan_is_readable_but_no_synthesis_without_interpretation(self):
        for fields in (marked("scoop", "scoop"), marked("scoop"), tied("staccato"), tied({"other": "記號原文"}),
                       dict(tied("scoop"), fall=dict(ticks=1, cents=125)),
                       dict(ticks=8, fall={}), dict(ticks=8, fall=dict(ticks=2)),
                       dict(tied(), fall=dict(cents=125))):
            with self.subTest(fields=fields), tempfile.TemporaryDirectory() as tmp:
                data = score(a=voice(fields))
                plan = build(data)
                for key, value in fields.items():
                    self.assertEqual(plan["nodes"][0][key], value)
                with self.assertRaisesRegex(ValueError, "unresolved"):
                    synthesis(plan)
                folder = Path(tmp) / "out"
                with self.assertRaisesRegex(ValueError, "unresolved"):
                    write_plan(folder, plan)
                self.assertFalse(folder.exists())

    def test_unknown_sign_names_the_actual_head(self):
        fields = dict(heads=[dict(ticks=2), dict(ticks=3, marks=[{"other": "新記號"}]),
                             dict(ticks=3)])
        with self.assertRaisesRegex(ValueError, "at 2: unresolved.*新記號"):
            synthesis(build(score(a=voice(fields))))

    def test_fully_specified_fall_allows_synthesis(self):
        fields = dict(tied(), fall=dict(ticks=2, cents=125))
        output = synthesis(build(score(a=voice(fields))))
        self.assertEqual(output["vocalLines"]["unit-0"]["notes"][0]["fall"], fields["fall"])

    def test_exchange_and_independent_recording(self):
        fields = dict(heads=[dict(ticks=4, marks=["scoop", "staccato", {"other": "記號原文"}]),
                             dict(ticks=4)], fall={})
        data = score(a=voice(fields))
        track = dict(label="聲部", file="voice.wav", role="vocals", origin="recorded", routes=["a"])
        mix = dict(label="實錄", tracks={"v": track})
        version = dict(label="練習", duration=2, spans=[[[0, 0], [8, 2]]], mixes={"m": mix})
        recording = dict(format="thaulian.performances/v0", versions={"take": version})
        check_performances(recording, data, {"voice.wav"})
        with tempfile.TemporaryDirectory() as tmp:
            src, dst = Path(tmp)/"in.json", Path(tmp)/"out.thaulian"
            src.write_text(json.dumps(data), encoding="utf-8")
            pack(src, dst, "2f96c867-93e8-4d9f-b346-5b8c92de98b6", "Fiction", [])
            with ZipFile(dst) as package:
                self.assertEqual(json.loads(package.read("vocal-lines.json")), data)


if __name__ == "__main__":
    unittest.main()

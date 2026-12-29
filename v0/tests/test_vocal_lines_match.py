"""Compare independent lines with the resolved score before publication."""
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from jsonschema import ValidationError

from score_expansion import derive
from vocal_lines_match import check_vocal_lines
import package
from validate import load, parse, validate

V0 = Path(__file__).resolve().parents[1]
EX = V0 / "examples"
ID = "98e17cc4-71ed-46a7-aae6-afe37bc85cb0"


def encode(data):
    return (json.dumps(data, sort_keys=True, indent=3) + "\r\n").encode()


class VocalLinesComparison(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.xml = EX / "authoring.musicxml"
        self.edit = EX.parent / "tests/expanded.json"
        self.input = self.root / "my-lines"
        self.song = self.root / "song"
        self.out = self.root / "work"
        self.lines, _, _, _ = derive(self.xml.read_bytes(), load(self.edit))
        self.input.write_bytes(encode(self.lines))

    def trial(self, **overrides):
        self.raw = overrides.get("score.musicxml", self.xml.read_bytes())
        self.book = parse(overrides.get("expanded.json", self.edit.read_bytes()))
        self.supplied = parse(overrides.get("vocal-lines.json", self.input.read_bytes()))

    def compare(self):
        lines, instruments, _, report = derive(self.raw, self.book, locate_instruments=True)
        validate(self.supplied)
        check_vocal_lines(lines, self.supplied)
        return instruments, report

    def test_printed_breath_on_a_sung_note_requires_matching_paired_lines(self):
        raw = self.xml.read_bytes().replace(
            b"<lyric", b"<notations><articulations><breath-mark>comma</breath-mark>"
            b"</articulations></notations><lyric", 1)
        edit = dict(load(self.edit), scoreSha256=sha256(raw).hexdigest())
        files = {"score.musicxml": raw, "expanded.json": encode(edit)}
        paired = derive(raw, edit)[0]
        self.assertTrue(any({"other": "breath-mark"} in head.get("marks", ())
                            for line in paired["vocalLines"].values() for note in line["notes"]
                            for head in note.get("heads", ())))
        self.trial(**files, **{"vocal-lines.json": encode(paired)})
        _, summary = self.compare()
        self.assertNotIn("breath-mark", summary["notCarriedOver"])
        self.assertEqual(len(summary["pauseAndBreathMarks"]), 1)
        self.assertEqual(summary["pauseAndBreathMarks"][0]["shape"], "comma")

        # A stale voice file is not repaired by updating only the version or manifest.
        stale = load(self.input)
        validate(stale)
        self.trial(**files, **{"vocal-lines.json": encode(stale)})
        with self.assertRaisesRegex(ValueError, "vocal-lines.json"):
            self.compare()

    def test_edited_lines_disagree_with_the_source(self):
        for field in ("text", "reading", "lang", "source", "pitch", "ticks"):
            with self.subTest(field=field):
                lines = load(self.input)
                line = lines["vocalLines"]["high"]
                if field == "pitch":
                    line["notes"][0][field] += 1
                elif field == "ticks":
                    lines["measures"][-1][field] += 1
                elif field == "source":
                    lines["measures"][-1][field] = "other"
                else:
                    line["syllables"][0][field] = "x"
                validate(lines)
                self.trial(**{"vocal-lines.json": encode(lines)})
                with self.assertRaisesRegex(ValueError, "vocal-lines.json.*" + field):
                    self.compare()

    def test_practice_is_validated_separately(self):
        self.lines["practice"] = [dict(at="1-1-v1", id="start", section="", cycle=1, start=0,
                                      parts={k: [0, len(v["notes"])] for k, v in self.lines["vocalLines"].items()},
                                      times={"1": [0, 5]})]
        self.trial(**{"vocal-lines.json": encode(self.lines)})
        self.compare()
        self.lines["practice"][0]["times"]["1"] = [1, 0]
        self.trial(**{"vocal-lines.json": encode(self.lines)})
        with self.assertRaises((ValidationError, ValueError)):
            self.compare()

    def score_trial(self, xml, edit=None):
        book = load(self.edit) if edit is None else edit
        book["scoreSha256"] = sha256(xml).hexdigest()
        self.trial(**{"score.musicxml": xml, "expanded.json": encode(book)})

    def test_same_instrument_name_repeat_transposition_and_grace_at_barline(self):
        # The extra part shares its name with P2. The last grace and the next bar start at the same tick.
        xml = self.xml.read_bytes().replace(
            b"</part-list>", b'<score-part id="P3"><part-name>Piano</part-name></score-part></part-list>')
        closing = b"""<note><pitch><step>D</step><octave>4</octave></pitch><duration>8</duration>
                      <tie type="stop"/><staff>2</staff></note>"""
        part = b"""<part id="P3"><measure number="1">
            <attributes><divisions>2</divisions><staves>2</staves><transpose><chromatic>-2</chromatic></transpose></attributes>
            <direction><direction-type><dynamics><p/></dynamics></direction-type><sound tempo="70"/></direction>
            <direction><direction-type><pedal type="start"/></direction-type></direction>
            <note><rest/><duration>2</duration></note>
            <note><pitch><step>D</step><octave>4</octave></pitch><duration>6</duration><tie type="start"/>
                  <staff>1</staff><notations><arpeggiate/></notations></note>
            <note><grace/><pitch><step>B</step><octave>3</octave></pitch><staff>2</staff></note>
          </measure><measure number="2">""" + closing + b"""</measure><measure number="2">""" + (
            closing.replace(b"</note>", b'<notations><ornaments><tremolo type="single">1</tremolo></ornaments></notations></note>')
        ) + b"</measure></part>"
        xml = xml.replace(b"</score-partwise>", part + b"</score-partwise>")
        edit = load(self.edit)
        edit["instruments"].append("P3")
        self.score_trial(xml, edit)
        instruments, info = self.compare()
        parts = instruments["parts"]
        self.assertEqual(parts["P2"]["name"], parts["P3"]["name"])
        notes = parts["P3"]["notes"]
        self.assertEqual([(n["at"], n["pitch"], n["ticks"]) for n in notes],
                         [(2, 60, 6), (8, 57, 0), (8, 60, 8), (18, 60, 6), (24, 57, 0), (24, 60, 8)])
        self.assertEqual([n["source"] for n in notes],
                         [dict(measure=m, visit=v, note=i) for m, v, i in
                          [(1, 1, 2), (1, 1, 3), (2, 1, 1), (1, 2, 2), (1, 2, 3), (3, 1, 1)]])
        self.assertTrue(notes[0]["tieStart"] and notes[1]["grace"] and notes[2]["tie"])
        self.assertEqual((notes[1]["staff"], notes[1]["crossStaff"], notes[1]["layer"]), (1, 2, 1))
        for mark in ("pedal", "sound tempo", "arpeggiate", "dynamics"):
            self.assertEqual(info["notCarriedOver"][mark], [1])
        self.assertEqual(info["notCarriedOver"]["tremolo single"], [3])

    def test_unreadable_score_has_no_outputs(self):
        xml = self.xml.read_bytes()
        for bad in (xml[:-31], xml.replace(b"<step>C", b"<step>X"), xml.replace(b"<divisions>2", b"<divisions>0"),
                    xml.replace(b"<attributes>", b'<attributes><transpose number="2"><chromatic>2</chromatic></transpose>')):
            self.score_trial(bad)
            with self.assertRaises(ValueError):
                self.compare()
            self.assertFalse(self.out.exists())

    def test_bad_staff_points_to_the_printed_note(self):
        for number in (b"?", b"0", b"-2", b""):
            self.score_trial(self.xml.read_bytes().replace(b"</note>", b"<staff>" + number + b"</staff></note>", 1))
            with self.assertRaisesRegex(ValueError, "P1 measure 1 note 1.*staff"):
                self.compare()

    def test_doctype_declaration_and_resource_limits(self):
        xml = self.xml.read_bytes().split(b"\n", 1)[1]
        self.score_trial(b'<!DOCTYPE score-partwise SYSTEM "not-a-file.dtd">' + xml)
        self.compare()
        for encoding in ("utf-8", "utf-16"):
            internal = '<!DOCTYPE score-partwise [<!ENTITY x "unused">]>'
            self.score_trial((internal + xml.decode()).encode(encoding))
            with self.assertRaisesRegex(ValueError, "entity"):
                self.compare()
        self.trial()
        with patch("score_expansion.NOTE_LIMIT", 1), self.assertRaisesRegex(ValueError, "note limit"):
            self.compare()
        with patch("package.XML_LIMIT", 1), self.assertRaisesRegex(ValueError, "too large|exceed"):
            package.pack_authoring(EX / "authoring.json", self.xml, self.song, ID)
        edit = load(self.edit)
        edit["order"] = [{"first": 1, "last": 3, "lyricPass": 1}] * 2
        self.score_trial(xml, edit)
        with patch("score_traversal.MEASURE_LIMIT", 5), self.assertRaisesRegex(ValueError, "too many measures"):
            self.compare()

    def test_late_error_does_not_export_a_partial_package(self):
        bad = self.root / "bad"
        bad.write_bytes(b"{}")
        with self.assertRaises(ValidationError):
            package.pack_authoring(EX / "authoring.json", self.xml, self.song, ID, performances=bad)
        self.assertFalse(self.song.exists())

    def test_group_names_do_not_depend_on_object_key_order(self):
        book = load(self.edit)
        book["routes"]["a"] = book["routes"]["high"]
        xml = self.xml.read_bytes()
        before = derive(xml, book)[0]
        self.assertEqual(before, derive(xml, parse(encode(book)))[0])
        self.input.write_bytes(encode(before))
        self.score_trial(xml, book)  # encode() sorts the route keys
        self.compare()

    def test_renaming_a_group_cannot_hide_a_membership_change(self):
        book = load(self.edit)
        book["routes"]["echo"] = book["routes"]["high"]
        xml = self.xml.read_bytes()
        lines = derive(xml, book)[0]
        for route in ("high", "echo"):
            lines["vocalLines"][route]["groups"] = [dict(at=0, group="one"), dict(at=3, group="next")]
        self.input.write_bytes(encode(lines))
        self.score_trial(xml, book)
        self.compare()
        lines["vocalLines"]["echo"]["groups"][1]["at"] += 1
        validate(lines)  # The notes still agree. Only one tick of the grouping changed.
        self.input.write_bytes(encode(lines))
        self.score_trial(xml, book)
        with self.assertRaisesRegex(ValueError, "groups"):
            self.compare()

    def test_exact_rescaling_and_unmarked_tie_without_heads(self):
        scale = 2**54 + 1
        lines = self.lines
        lines["ticksPerQuarter"] *= scale
        for m in lines["measures"]:
            m["ticks"] *= scale
        for line in lines["vocalLines"].values():
            for n in line["notes"]:
                n["at"] *= scale
                if "heads" in n:
                    n["ticks"] = sum(h["ticks"] for h in n.pop("heads"))
                n["ticks"] *= scale
        raw = encode(lines)
        self.trial(**{"vocal-lines.json": raw})
        instruments, _ = self.compare()
        self.assertEqual(instruments["ticksPerQuarter"], load(self.edit)["ticksPerQuarter"])
        lines["vocalLines"]["high"]["notes"][-1]["ticks"] -= 1
        validate(lines)
        self.trial(**{"vocal-lines.json": encode(lines)})
        with self.assertRaisesRegex(ValueError, "ticks"):
            self.compare()

    def test_explicit_heads_are_claims_about_the_score(self):
        notes = self.lines["vocalLines"]["high"]["notes"]
        note = next(n for n in notes if "heads" in n)
        left, right = note["heads"]
        left["ticks"] -= 1
        right["ticks"] += 1
        validate(self.lines)
        self.trial(**{"vocal-lines.json": encode(self.lines)})
        with self.assertRaisesRegex(ValueError, "heads"):
            self.compare()
        lines = load(self.input)
        note = lines["vocalLines"]["high"]["notes"][0]
        note.pop("ticks")
        note["heads"] = [{"ticks": 1}, {"ticks": 1}]
        self.trial(**{"vocal-lines.json": encode(lines)})
        with self.assertRaisesRegex(ValueError, "heads"):
            self.compare()

    def test_head_marks_are_sets_but_cannot_be_dropped(self):
        xml = self.xml.read_bytes().replace(b"</note>", b"""<notations><articulations>
            <scoop/><staccato/><accent/><falloff/></articulations></notations></note>""", 1)
        book = load(self.edit)
        book["scoreSha256"] = sha256(xml).hexdigest()
        lines = derive(xml, book)[0]
        first = lines["vocalLines"]["high"]["notes"][0]
        first["heads"][0]["marks"].reverse()
        self.input.write_bytes(encode(lines))
        self.score_trial(xml, book)
        self.compare()
        first.pop("fall")
        self.input.write_bytes(encode(lines))
        self.score_trial(xml, book)
        with self.assertRaisesRegex(ValueError, "fall"):
            self.compare()
        first["fall"] = {}
        first["ticks"] = first.pop("heads")[0]["ticks"]
        self.input.write_bytes(encode(lines))
        self.score_trial(xml, book)
        with self.assertRaisesRegex(ValueError, "heads|marks"):
            self.compare()

    def test_xml_numbers_have_bounded_decimal_syntax(self):
        xml = self.xml.read_bytes()
        for old, new in ((b"<divisions>2", b"<divisions>1e999999999"),
                         (b"<duration>2", b"<duration>1e-999999999"),
                         (b"</step>", b"</step><alter>1/2</alter>"),
                         (b"</attributes>", b"<transpose><chromatic>" + b"1" * 65 +
                          b"</chromatic></transpose></attributes>")):
            self.score_trial(xml.replace(old, new, 1))
            with self.assertRaisesRegex(ValueError, "decimal"):
                self.compare()

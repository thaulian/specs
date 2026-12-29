"""Interoperability vectors are test data, never extra members of a score package."""
from hashlib import sha256
from pathlib import Path
import unittest

import authoring
from validate import encoded_result, load, validate
from vocal_digest import canonical, digest


VECTORS = Path(__file__).with_name("vectors")


class ExpansionVectors(unittest.TestCase):
    def setUp(self):
        self.xml = (VECTORS / "heads.musicxml").read_bytes()
        self.doc = load(VECTORS / "heads.json")
        self.cases = load(VECTORS / "heads.expected.json")

    def test_full_documents_and_digests(self):
        default = authoring.read(self.xml, self.doc)
        self.assertEqual(default.picks, self.cases[0]["picks"])
        self.assertEqual(default.vocal_lines, self.cases[0]["expected"])
        accents = [m["path"] for m in default.report["sourceMarks"] if m["mark"] == "accent"]
        self.assertCountEqual(accents, [[1, 1, 2], [2, 1, 2]])
        for case in self.cases:
            with self.subTest(picks=case["picks"]):
                actual = authoring.read(self.xml, self.doc, picks=case["picks"]).vocal_lines
                self.assertEqual(canonical(encoded_result(actual)), canonical(encoded_result(case["expected"])))
                self.assertEqual(digest(encoded_result(actual)), case["vocalLinesSha256"])

    def test_structured_export_preserves_witness_order_and_default_binding(self):
        from jsonschema import ValidationError
        reading = authoring.read(self.xml, self.doc)
        lines = reading.structured_lines()
        marks = [mark for note in lines["vocalLines"]["path"]["notes"]
                 for h in note.get("heads", ()) for mark in h.get("marks", ()) if isinstance(mark, dict)]
        self.assertEqual([m["notation"] for m in marks if m["other"] == "accent"],
                         [{"category":"articulations","mark":"accent"}] * 2)
        self.assertEqual(digest(encoded_result(reading.vocal_lines)), self.cases[0]["vocalLinesSha256"])
        self.assertNotEqual(digest(encoded_result(lines)), self.cases[0]["vocalLinesSha256"])
        with self.assertRaises(ValidationError):
            validate(dict(lines, format="thaulian.vocal-lines/v0"))
        marks[0]["notation"]["category"] = "guess"
        with self.assertRaises(ValidationError):
            validate(lines)
        reading.report["sourceMarks"] = []
        with self.assertRaisesRegex(ValueError, "source mark"):
            reading.structured_lines()

    def test_valid_standalone_variants_are_distinct_bindings(self):
        for field in ("tie", "marks", "source"):
            with self.subTest(field=field):
                case = load(VECTORS / "heads.expected.json")[0]
                score = case["expected"]
                notes = score["vocalLines"]["path"]["notes"]
                if field == "tie":
                    notes[0]["ticks"] = sum(h["ticks"] for h in notes[0].pop("heads"))
                elif field == "marks":
                    notes[-1]["heads"][0]["marks"].reverse()
                else:
                    score["measures"][0]["source"] = "0"
                validate(score)
                self.assertNotEqual(digest(encoded_result(score)), case["vocalLinesSha256"])

    def test_pre_occurrence_bindings_do_not_change(self):
        # Published v0.5 vectors predate ordinal references. Do not regenerate
        # these digests from the new score reader.
        previous = {
            "upper": "ba2230dfc53696354c27ef438b27f4ea6bedc39abb17972c48441da071951d2c",
            "lower": "d15c8d9901554082e84db0542b47c55854a35af9724bfc764655bd87b73fa66e",
        }
        for tag in (authoring.PREVIOUS, authoring.V5):
            doc = dict(self.doc, format=tag)
            for option, expected in previous.items():
                lines = authoring.read(self.xml, doc, picks={"endnote": option}).vocal_lines
                self.assertEqual(lines["format"], "thaulian.vocal-lines/v0")
                self.assertEqual(digest(encoded_result(lines)), expected)
            xml = self.xml.replace(b"<scoop/>", b"<scoop/><scoop/>")
            doc["singing"]["score"]["scoreSha256"] = sha256(xml).hexdigest()
            with self.assertRaises(ValueError):
                authoring.read(xml, doc)
            doc["singing"]["score"]["scoreSha256"] = sha256(self.xml).hexdigest()

    def test_intermediate_score_requires_explicit_legacy_mode(self):
        from check_choices import audit_with_default
        from score_expansion import derive
        book = authoring.source.expand_score(self.xml, self.doc["singing"], {})[0]
        for legacy, tag in ((False, "v0.1"), (True, "v0")):
            result = derive(self.xml, book, legacy_marks=legacy)
            summary, default = audit_with_default(self.xml, book, legacy_marks=legacy)
            self.assertEqual(summary["status"], "passed")
            self.assertEqual(result[0], default[0])
            self.assertEqual(result[0]["format"], "thaulian.vocal-lines/" + tag)

    def test_legacy_render_preserves_prepared_marks_for_current_render(self):
        from score_expansion import read_assignments, render
        book = authoring.source.expand_score(self.xml, self.doc["singing"], {})[0]
        prepared = read_assignments(self.xml, book)
        old = render(prepared, False, legacy_marks=True)[0][0]
        current = render(prepared, False)[0][0]
        self.assertEqual(current, self.cases[0]["expected"])
        self.assertEqual(digest(encoded_result(old)),
                         "ba2230dfc53696354c27ef438b27f4ea6bedc39abb17972c48441da071951d2c")

    def test_duplicate_signs_survive_expansion(self):
        xml = self.xml.replace(b"<scoop/>", b"<scoop/><staccato/><scoop/>")
        self.doc["singing"]["score"]["scoreSha256"] = sha256(xml).hexdigest()
        result = authoring.read(xml, self.doc)
        head = result.vocal_lines["vocalLines"]["path"]["notes"][-1]["heads"][0]
        self.assertEqual(head["marks"], ["staccato", {"other":"accent"}, "scoop",
                                         "staccato", "scoop", {"other":"accent"}])

    def test_unrepresentable_marks(self):
        for token, replacement, message in (
            (b"<falloff/>", b"<accent/>", "joined notes"),
        ):
            with self.subTest(replacement=replacement):
                xml = self.xml.replace(token, replacement)
                self.doc["singing"]["score"]["scoreSha256"] = sha256(xml).hexdigest()
                with self.assertRaisesRegex(ValueError, message):
                    authoring.read(xml, self.doc)

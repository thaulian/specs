"""The field tables in the documents are those of the schemas, and every field says what it means."""
import json
from pathlib import Path
import tempfile
import unittest

import reference

HERE = Path(__file__).resolve().parents[1]


class Reference(unittest.TestCase):
    def test_every_field_is_described(self):
        for path in sorted((HERE / "schemas").glob("*.schema.json")):
            with self.subTest(schema=path.name):
                schema = reference.Schema(path)
                schema.tables()
                self.assertEqual(schema.missing, [])

    def test_documents_agree(self):
        shown = set()
        for path in sorted((HERE / "docs").glob("*.md")):
            with self.subTest(document=path.name):
                old, new = reference.rendered(path)
                self.assertEqual(old, new, "run reference.py write")
                shown |= {Path(name).name for _, name, _ in reference.BLOCK.findall(old)}
        self.assertEqual(shown, {path.name for path in (HERE / "schemas").glob("*.schema.json")})

    def test_change_is_noticed(self):
        with tempfile.TemporaryDirectory() as folder:
            schema, document = Path(folder, "a.schema.json"), Path(folder, "a.md")
            field = {"type": "string", "description": "One."}
            top = {"title": "Top", "type": "object", "properties": {"x": field}}
            schema.write_text(json.dumps(top))
            document.write_text("<!-- fields: a.schema.json -->\n<!-- /fields -->\n")
            document.write_text(reference.rendered(document)[1])
            old, new = reference.rendered(document)
            self.assertEqual(old, new)
            self.assertIn("| `x` | 字串 | 否 | One. |", old)
            field["description"] = "Two."
            schema.write_text(json.dumps(top))
            old, new = reference.rendered(document)
            self.assertNotEqual(old, new)

    def test_references_and_forms(self):
        with tempfile.TemporaryDirectory() as folder:
            other, schema = Path(folder, "b.schema.json"), Path(folder, "a.schema.json")
            other.write_text(json.dumps({"$defs": {
                "n": {"type": "integer"},
                "o": {"title": "O", "type": "object", "properties": {"n": {"$ref": "#/$defs/n", "description": "N."}}}}}))
            schema.write_text(json.dumps({"title": "Top", "type": "object", "properties": {"x": {
                "description": "X.", "type": "object", "required": ["k"],
                "properties": {"k": {"type": "string", "description": "K."}},
                "oneOf": [{"title": "P", "properties": {"o": {"$ref": "b.schema.json#/$defs/o", "description": "O."}}},
                          {"title": "Q", "required": ["q"], "properties": {"q": {"type": "null", "description": "Q."}}}]}}}))
            text = reference.Schema(schema).tables()
            for row in ("| `x` | [P](#p) 或 [Q](#q) | 否 | X. |", "| `o` | [O](#o) | 否 | O. |",
                        "| `n` | 整數 | 否 | N. |", "| `q` | null | 是 | Q. |"):
                self.assertIn(row, text)
            self.assertEqual(text.count("| `k` | 字串 | 是 | K. |"), 2)

    def test_unnamed_object(self):
        with tempfile.TemporaryDirectory() as folder:
            schema = Path(folder, "a.schema.json")
            schema.write_text(json.dumps({"type": "object", "properties": {
                "x": {"type": "object", "properties": {"y": {"type": "null"}}}}}))
            with self.assertRaises(ValueError):
                reference.Schema(schema).tables()


if __name__ == "__main__":
    unittest.main()

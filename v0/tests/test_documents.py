"""Check the standalone documentation tree and every embedded JSON example."""
from pathlib import Path
import re
import unittest
from urllib.parse import unquote

from jsonschema import Draft202012Validator

from check_authoring import check
from check_practice import SCHEMA, SONG
from validate import load, parse

HERE = Path(__file__).resolve().parents[1]
ROOT = HERE.parent


def anchor(heading):
    return re.sub(r"[^\w -]", "", heading.lower()).replace(" ", "-")


def resolve(document, link):
    path, _, fragment = unquote(link).partition("#")
    target = (document.parent / path).resolve() if path else document
    if not target.is_relative_to(ROOT) or not target.exists():
        raise ValueError(f"missing or external target {link}")
    if not fragment:
        return
    if target.suffix == ".json":
        obj = load(target)
        for key in fragment.removeprefix("/").split("/"):
            obj = obj[key]
    else:
        headings = re.findall(r"^#+ (.+)$", target.read_text(), re.M)
        if fragment not in map(anchor, headings):
            raise ValueError(f"unknown heading {link}")


class Documents(unittest.TestCase):
    def test_links_and_examples(self):
        word = SONG.evolve(schema=SCHEMA["$defs"]["word"])
        for doc in [ROOT / "README.md", HERE / "README.md", *(HERE / "docs").glob("*.md")]:
            source = doc.read_text()
            for link in re.findall(r"\]\(([^)]+)\)", source):
                with self.subTest(document=doc.name, link=link):
                    resolve(doc, link)
            for block in re.findall(r"```json\n(.*?)```", source, re.S):
                with self.subTest(document=doc.name, block=block):
                    example = parse(block.encode())
                    if isinstance(example, list):
                        for item in example:
                            word.validate(item)
                    elif "format" in example:
                        check(example)
                    else:
                        schema = load(HERE / "schemas" / "vocal-lines.schema.json")
                        Draft202012Validator(schema).evolve(schema=schema["$defs"]["note"]).validate(example)

    def test_editing_walkthrough(self):
        from authoring import expand_with_default

        page = (HERE / "docs" / "authoring.md").read_text().split("## 分工與取音規則")[0]
        readings, span = [parse(s.encode()) for s in re.findall(r"```text\n(.*?)```", page, re.S)]
        doc = load(HERE / "examples" / "authoring.json")
        xml = (HERE / "examples" / "authoring.musicxml").read_bytes()
        singing = doc["singing"]
        singing["score"]["instructions"][-1:] = readings
        singing["routes"]["high"]["passages"] = span
        _, _, result = expand_with_default(xml, doc)
        high, low = (result[0]["vocalLines"][k] for k in ("high", "low"))
        for line, expected in ((high, "le"), (low, "liǎo")):
            self.assertEqual([w["reading"] for w in line["syllables"] if "reading" in w], [expected])
        self.assertEqual([(r["at"], r["group"]) for r in high["groups"]],
                         [(0, "vocal-a"), (16, "vocal-b"), (20, "vocal-a")])
        span[0]["until"] = {"number": "2", "index": 2}
        with self.assertRaisesRegex(ValueError, "disagree"):
            expand_with_default(xml, doc)

    def test_bad_links(self):
        for link in ("../../outside", "practice.md#absent", "absent.md"):
            with self.assertRaises(ValueError):
                resolve(HERE / "README.md", link)

    def test_diagnostic_table(self):
        from rule_coverage import codes

        table = (HERE / "docs" / "checks.md").read_text()
        rules = re.findall(r"^\| (P\d+[a-z]?) \|", table, re.M)
        self.assertEqual(len(rules), len(set(rules)))
        expected = {"P0", *rules}
        self.assertEqual(codes("check_practice.py") | codes("practice_relations.py"), expected)

    def test_conformance_rules(self):
        tables = {"thaulian.vocal-lines/v0.1": "vocal-lines.md", "thaulian.practice/v0.2": "checks.md"}
        cases = load(HERE / "tests" / "conformance.json")
        for kind, doc in tables.items():
            rules = set(re.findall(r"^\| ([LP]\d+[a-z]?) \|", (HERE / "docs" / doc).read_text(), re.M))
            if kind == "thaulian.practice/v0.2":
                rules.add("P0")
            group = [case for case in cases if case["format"] == kind]
            self.assertEqual({case["accept"] for case in group}, {True, False})
            for case in group:
                self.assertIn(case["rule"], rules, case["id"])

    def test_two_package_examples_match_their_sources(self):
        from package import read_score
        examples = HERE / "examples"
        fixed = read_score(examples / "round.thaulian")
        manuscript = read_score(examples / "authoring.thaulian")
        self.assertEqual(set(fixed.manifest["files"]), {"vocal-lines.json"})
        self.assertEqual(set(manuscript.manifest["files"]), {"authoring.json", "score.musicxml"})
        for member, source in [("authoring.json", "authoring.json"), ("score.musicxml", "authoring.musicxml")]:
            from vocal_digest import canonical
            raw = (examples / source).read_bytes()
            self.assertEqual(manuscript.files[member], canonical(raw) if member.endswith(".json") else raw)
        self.assertIn("vocal-lines.json", manuscript.expanded_files)

    def test_every_example(self):
        from check_practice import check as practice
        import authoring
        from package import check as package
        from practice_guide import check_practice_guide
        from directions import check_directions
        from performances import check_performances
        from validate import validate

        examples = HERE / "examples"
        for path in sorted(examples.iterdir()):
            with self.subTest(example=path.name):
                if path.suffix == ".thaulian":
                    package(path)
                    continue
                if path.suffix == ".musicxml":
                    manuscript = examples / (path.stem + ".json")
                    authoring.read(path.read_bytes(), load(manuscript))
                    continue
                data = load(path)
                kind = data.get("format")
                if kind == authoring.FORMAT:
                    self.assertTrue((examples / (path.stem + ".musicxml")).exists())
                elif kind == "thaulian.vocal-lines/v0.1":
                    validate(data)
                elif kind == "thaulian.practice-guide/v0.3":
                    check_practice_guide(data, load(examples / "round.json"))
                elif kind == "thaulian.directions/v0.5":
                    check_directions(data, load(examples / "round.json"))
                elif kind == "thaulian.performances/v0":
                    names = {track["file"] for version in data["versions"].values()
                             for mix in version["mixes"].values() for track in mix["tracks"].values()}
                    check_performances(data, load(examples / "round.json"), names)
                elif kind == "thaulian.practice/v0.2":
                    practice(data, fragment=True)
                elif "practice" in data and not kind:
                    practice(data)
                else:
                    check(data)

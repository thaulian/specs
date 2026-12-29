"""Check the format label, the current schemas and the behavior of exact-version readers."""
from copy import deepcopy
from hashlib import sha256
import json
import re
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile
from urllib.parse import urlsplit
from jsonschema import Draft202012Validator, ValidationError

import package
from validate import load

V0 = Path(__file__).resolve().parents[1]
EX = V0 / "examples"


class AuthoringVersion(unittest.TestCase):
    def test_only_the_declared_version_can_use_this_grammar(self):
        import authoring
        xml = (EX / "authoring.musicxml").read_bytes()
        data = load(EX / "authoring.json")
        for other in ("v0", "v0.1", "v0.2", "v0.03", "v0.3.0", "v0.3", "v1"):
            with self.subTest(other), self.assertRaises(ValueError):
                authoring.read(xml, dict(data, format="thaulian.authoring/" + other))

    def test_an_unchanged_zip_format_does_not_authorize_unknown_member_versions(self):
        data = load(EX / "authoring.json")
        raw = (EX / "authoring.musicxml").read_bytes()
        identity = "ec09cb9e-d41c-4a72-86d5-62f98531a538"

        def write(path, tag):
            files = {"score.musicxml": raw,
                     "authoring.json": package.vocal_digest.canonical(json.dumps(dict(data, format=tag)).encode())}
            out = dict(format=package.SCORE, id=identity, title=data["song"]["title"],
                       files={k: sha256(v).hexdigest() for k, v in files.items()})
            with ZipFile(path, "w") as z:
                z.writestr("manifest.json", package.vocal_digest.canonical(json.dumps(out).encode()))
                for k, v in files.items():
                    z.writestr(k, v)
            return out["files"]

        with tempfile.TemporaryDirectory() as root:
            target = Path(root) / "example.thaulian"
            known = write(target, data["format"])
            self.assertEqual(package.read_score(target).manifest["files"], known)
            for tag in ("v0", "v0.1", "v0.2", "v0.3", "v0.8", "v0.3.0"):
                with self.subTest(tag):
                    altered = write(target, "thaulian.authoring/" + tag)
                    self.assertEqual({k for k in known if known[k] != altered[k]}, {"authoring.json"})
                    with self.assertRaisesRegex(ValidationError, "format"):
                        package.read_score(target)


def inventory(folder):
    files = {p.name: json.loads(p.read_bytes()) for p in sorted(folder.glob("*.schema.json"))}
    active, resources = set(), set()
    for name, schema in files.items():
        Draft202012Validator.check_schema(schema)
        # The practice file identifies its nested practice record.
        node = schema["$defs"]["practice"] if name == "practice.schema.json" else schema
        tag = node["properties"]["format"]["const"]
        if "format" not in node["required"] or tag in active:
            raise ValueError(f"{name}: expected a unique, mandatory format ID")
        if "$id" in schema:
            uri = schema["$id"].removesuffix("#")
            if uri in resources:
                raise ValueError(f"{name}: duplicate schema $id {uri}")
            resources.add(uri)
            # Only check a version explicitly present in a local schema name.
            match = re.search(r"-(v[0-9]+(?:\.[0-9]+)*)(?:\.schema)?\.json$", urlsplit(uri).path)
            if match and match[1] != tag.rsplit("/", 1)[-1]:
                raise ValueError(f"{name}: schema $id {uri} disagrees with {tag}")
        active.add(tag)
    return active


class CurrentFormats(unittest.TestCase):
    def test_reader_index_and_versioned_headings_match_the_current_schema(self):
        index = (V0.parent / "README.md").read_text(encoding="utf-8")
        active = set(inventory(V0 / "schemas"))
        entries = re.findall(r"^\| .*?\(v0/docs/([\w-]+\.md)(?:#.*?)?\).*?`(thaulian\.[\w-]+/v[\d.]+)`",
                             index, re.MULTILINE)
        self.assertCountEqual([tag for _, tag in entries], active)
        for filename, tag in entries:
            title = (V0 / "docs" / filename).read_text(encoding="utf-8").splitlines()[0]
            version = re.search(r"\bv[\d.]+\b", title)
            if version:
                with self.subTest(document=filename):
                    self.assertEqual(version.group(), tag.split("/")[-1])

    def test_version_is_required_even_without_any_pending_mark(self):
        from check_practice import check
        song = load(EX / "first-song.json")
        self.assertEqual(song["practice"]["format"], "thaulian.practice/v0.2")
        check(song)
        check(song["practice"], fragment=True)
        for label in ("v0", "v0.01", "v0.1.0", "v0.3", "v1"):
            song["practice"]["format"] = "thaulian.practice/" + label
            for fragment in (False, True):
                with self.subTest(label=label, fragment=fragment), self.assertRaisesRegex(ValueError, "^P0 "):
                    check(song["practice"] if fragment else song, fragment=fragment)

    def test_schema_ids_cannot_collide_or_keep_an_old_revision(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)

            def write(name, identifier):
                schema = {"$id": "https://example.test/" + identifier, "type": "object",
                          "required": ["format"], "properties": {"format": {"const": f"thaulian.{name}/v0.10"}}}
                (root / (name + ".schema.json")).write_text(json.dumps(schema))

            for suffix in (".json", ".schema.json"):
                write("sample", "sample-v0.1" + suffix)
                with self.assertRaisesRegex(ValueError, "[$]id"):
                    inventory(root)
            write("sample", "sample-v0.10.schema.json")
            self.assertEqual(set(inventory(root)), {"thaulian.sample/v0.10"})
            write("other", "sample-v0.10.schema.json")
            with self.assertRaisesRegex(ValueError, "[$]id"):
                inventory(root)

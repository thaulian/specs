"""Only authored inputs travel. Expansions remain available in memory."""

from pathlib import Path
from hashlib import sha256
import json
import subprocess
import tempfile
import sys
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from jsonschema import ValidationError
import authoring
import package
from validate import load, parse

EX = Path(__file__).resolve().parents[1] / "examples"
ID = "c8945ffb-4de4-420a-bd06-df5222363014"
from vocal_digest import canonical as jcs


class SourcePackages(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.base = Path(d.name)
        self.score = EX / "authoring.musicxml"
        self.draft = EX / "authoring.json"
        self.out = self.base / "song.thaulian"

    def build(self, **kw):
        return package.pack(None, self.out, ID, None, [], musicxml=self.score, authoring=self.draft,
                            version=package.SCORE, **kw)

    def test_one_expansion_of_identical_bytes_in_a_single_write(self):
        with patch.object(authoring, "expand_with_default", wraps=authoring.expand_with_default) as derive:
            manifest = self.build()
            self.assertEqual(derive.call_count, 1)
            item = package.read_score(self.out)
            self.assertEqual(derive.call_count, 2)
        self.assertEqual(manifest["format"], "thaulian.package/v0.8")
        self.assertEqual(manifest["title"], load(self.draft)["song"]["title"])
        self.assertEqual(item.files["authoring.json"], jcs(self.draft.read_bytes()))
        self.assertEqual(set(item.files), {"authoring.json", "score.musicxml"})
        self.assertEqual(parse(item.expanded_files["directions.json"])["format"], "thaulian.directions/v0.5")
        report = package.derive_package(self.out, self.base / "extracted")
        self.assertEqual(report["authoring"]["withPending"], 1)
        for name, raw in item.files.items():
            self.assertEqual((self.base / "extracted" / name).read_bytes(), raw)

    def test_rewriting_projected_files_and_rehashing_is_not_enough(self):
        header = self.build()
        files = dict(package.read_score(self.out).files)

        def edit(name, change):
            doc = parse(files[name])
            change(doc)
            return {**files, name: json.dumps(doc).encode()}

        variants = [
            edit("authoring.json", lambda s: s["song"].update(title="Changed")),
            *({**files, name: raw} for name, raw in package.read_score(self.out).expanded_files.items()
              if name not in files),
            {**files, "edition.json": (EX.parent / "tests/expanded.json").read_bytes()},
            {**files, "score.musicxml": files["score.musicxml"] + b"\n"},
            {**files, "scores/" + "0" * 64 + ".musicxml": files["score.musicxml"]},
        ]
        for i, entries in enumerate(variants):
            with self.subTest(case=i), self.assertRaises((ValueError, ValidationError)):
                self.rebuild(header, entries)

    def rebuild(self, header, entries):
        path = self.base / "changed.zip"
        with ZipFile(path, "w") as z:
            for name, raw in entries.items():
                z.writestr(name, raw)
            digests = {k: sha256(v).hexdigest() for k, v in entries.items()}
            z.writestr("manifest.json", json.dumps(dict(header, files=digests)))
        return package.read_score(path)

    def test_previous_container_never_accepts_a_new_member(self):
        header = self.build()
        item = package.read_score(self.out)
        for members in (item.files, {"vocal-lines.json": item.expanded_files["vocal-lines.json"]}):
            with self.assertRaisesRegex(ValueError, "format"):
                self.rebuild(dict(header, format="thaulian.package/v0.1"), members)

    def test_no_second_author_or_silent_title_change(self):
        for inputs in (
            dict(directions=EX / "directions.json"),
            dict(practice_guide=EX / "practice-guide.json"),
        ):
            with self.subTest(inputs=inputs), self.assertRaises(ValueError):
                self.build(**inputs)
        with self.assertRaisesRegex(ValueError, "Title"):
            package.pack(None, self.out, ID, "Different", [], authoring=self.draft, musicxml=self.score)
        self.assertFalse(self.out.exists())

    def test_keep_the_source_during_library_replacement(self):
        self.build()
        legacy = self.base / "before.thaulian"
        package.pack(EX / "round.json", legacy, ID, "Prior", [])
        library = self.base / "library"
        package.install(legacy, library)
        package.install(self.out, library, replace=True)
        with self.assertRaisesRegex(package.LibraryError, "authoring.json"):
            package.install(legacy, library, replace=True)
        self.assertEqual((library / (ID + ".thaulian")).read_bytes(), self.out.read_bytes())

    def test_direct_lines_match_default_package_bytes(self):
        self.build()
        tool = EX.parent / "tools/authoring.py"
        result = subprocess.run(
            [sys.executable, "-IB", tool, self.draft, self.score, "--emit", "vocal-lines"],
            cwd=self.base, capture_output=True, check=True,
        )
        self.assertEqual(jcs(result.stdout), package.read_score(self.out).expanded_files["vocal-lines.json"])

    def test_cli_accepts_a_source_without_separate_lines_or_title(self):
        proc = subprocess.run(
            [
                sys.executable,
                "-B",
                EX.parent / "tools/package.py",
                "pack",
                self.out,
                "--id",
                ID,
                "--authoring",
                self.draft,
                "--musicxml",
                self.score,
            ],
            cwd=self.base,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout), package.check(self.out))
        self.assertEqual(json.loads(proc.stdout)["format"], "thaulian.package/v0.8")
        self.assertNotIn("edition.json", json.loads(proc.stdout)["files"])

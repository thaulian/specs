import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

from jsonschema import ValidationError
from package import check, pack
from validate import load, parse, validate

HERE = Path(__file__).resolve().parents[1]
EXAMPLES = HERE / "examples"
ID = "928ca610-7c5f-48f4-8a98-06046a7a29ec"
from vocal_digest import canonical as jcs


class Lines(unittest.TestCase):
    def test_visits(self):
        score = load(EXAMPLES / "round.json")
        score["measures"][1]["visit"] = 1
        with self.assertRaisesRegex(ValueError, "visit"):
            validate(score)

    def test_bad_duration_or_coverage(self):
        for ticks, count in [(3, 2), (2, 1)]:
            score = load(EXAMPLES / "round.json")
            line = score["vocalLines"]["solo"]
            line["notes"][0]["ticks"] = ticks
            line["syllables"][0]["notes"] = count
            with self.assertRaises(ValueError):
                validate(score)

    def test_rest_requires_a_new_syllable(self):
        score = load(EXAMPLES / "round.json")
        line = score["vocalLines"]["solo"]
        line["notes"][0]["ticks"] = 1
        with self.assertRaisesRegex(ValueError, "syllable across rest"):
            validate(score)
        first = line["syllables"][0]
        first["notes"] = 1
        line["syllables"].insert(1, first.copy())
        validate(score)

    def test_group_timing(self):
        for boundary, at in [(1, 0), (2, 8), (3, 13)]:
            score = load(EXAMPLES / "branches.json")
            line = score["vocalLines"]["lower"]
            line["groups"][boundary]["at"] = at
            if boundary == 2:
                line["notes"][1]["at"] = 9
                line["notes"][1]["ticks"] = 3
            with self.assertRaises(ValueError):
                validate(score)

    def test_temporary_support(self):
        score = load(EXAMPLES / "branches.json")
        line = score["vocalLines"]["lower"]
        line["groups"] = [{"at":0,"group":"other"},{"at":8,"group":"choir"},
                          {"at":12,"group":"other"}]
        validate(score)
        line["syllables"][1]["text"] = "Li"
        with self.assertRaisesRegex(ValueError, "disagree"):
            validate(score)

    def test_invalid_json(self):
        for data in (b'{"a":1,"a":2}', b'NaN'):
            with self.assertRaises(ValueError):
                parse(data)


class Package(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def cli(self, *args, fail=False):
        p = subprocess.run([sys.executable, "-B", HERE / "tools" / "package.py", *args],
                           cwd=self.root, capture_output=True, text=True)
        if fail:
            self.assertNotEqual(p.returncode, 0)
            return
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    def build(self, example, output, *extra, identity=ID):
        return self.cli("pack", EXAMPLES / example, output, "--title", "合唱",
                        "--id", identity, *extra)

    def test_fictional_package_matches_source(self):
        with ZipFile(EXAMPLES / "round.thaulian") as sample:
            self.assertEqual(sample.read("vocal-lines.json"), jcs((EXAMPLES / "round.json").read_bytes()))
        manifest = self.cli("check", EXAMPLES / "round.thaulian")
        duplicate = self.root / "fictional-copy"
        pack(EXAMPLES / "round.json", duplicate, manifest["id"], manifest["title"], [])
        self.assertEqual(duplicate.read_bytes(), (EXAMPLES / "round.thaulian").read_bytes())

    def test_lifecycle(self):
        self.build("round.json", "one")
        self.build("round.json", "copy")
        self.assertEqual((self.root / "one").read_bytes(), (self.root / "copy").read_bytes())
        a = self.cli("check", "one")
        self.assertEqual(a, self.cli("install", "one", "lib"))
        self.cli("install", "copy", "lib")
        b = self.build("branches.json", "two")
        self.cli("install", "two", "lib", fail=True)
        self.assertEqual(self.cli("list", "lib"), [a])
        self.cli("install", "two", "lib", "--replace")
        self.assertEqual(self.cli("list", "lib"), [b])
        self.build("round.json", "three", identity="498ca610-7c5f-48f4-8a98-06046a7a29ec")
        self.cli("install", "three", "lib")
        self.assertEqual(len(self.cli("list", "lib")), 2)

    def test_replace_requires_one_explicit_flag(self):
        self.build("branches.json", "update")
        self.build("round.json", "original")
        original = (self.root / "original").read_bytes()
        for flags in [("--replace"[:n],) for n in range(3, len("--replace"))] + [
                ("--replace", "--replace")]:
            with self.subTest(flags=flags), tempfile.TemporaryDirectory(dir=self.root) as d:
                library = Path(d)
                installed = library / (ID + ".thaulian")
                installed.write_bytes(original)
                before = library.stat().st_mtime_ns
                self.cli("install", "update", library, *flags, fail=True)
                self.assertEqual(installed.read_bytes(), original)
                self.assertEqual(list(library.iterdir()), [installed])
                self.assertEqual(library.stat().st_mtime_ns, before)

    def test_assets_and_timing(self):
        timing = load(EXAMPLES / "performances.json")
        version = timing["versions"]["room"]
        version["mixes"] = {"phone": version["mixes"]["phone"]}
        timing["versions"] = {"room": version}
        (self.root / "timing.json").write_text(json.dumps(timing))
        for name in ("room.wav", "lines.pdf"):
            (self.root / name).write_bytes(b"attachment")
        manifest = self.build("round.json", "song", "--asset", "room.wav",
                              "--asset", "lines.pdf", "--performances", "timing.json")
        self.assertEqual(set(manifest["files"]), {
            "vocal-lines.json", "performances.json", "assets/lines.pdf", "assets/room.wav"})
        self.assertEqual(check(self.root / "song"), manifest)
        self.cli("pack", EXAMPLES / "round.json", "duplicate", "--title", "Test", "--id", ID,
                 "--asset", "room.wav", "--performances", "missing.json",
                 "--performances", "timing.json", fail=True)
        self.assertFalse((self.root / "duplicate").exists())
        with self.assertRaisesRegex(ValueError, "duplicate"):
            pack(EXAMPLES / "round.json", self.root / "bad", ID, "Test",
                 [self.root / "room.wav", self.root / "other/room.wav"])
        with self.assertRaisesRegex(ValueError, "--performances"):
            pack(EXAMPLES / "round.json", self.root / "bad", ID, "Test",
                 [EXAMPLES / "performances.json"])

    def test_asset_paths(self):
        score = json.dumps(dict(json.loads((EXAMPLES / "round.json").read_bytes()),
                                format="thaulian.vocal-lines/v0")).encode()
        path = self.root / "bad"
        for key in ("old.pdf", "assets/", "assets/sub/a.wav", "assets/../a.wav",
                    "assets//a.wav", "/assets/a.wav", "assets\\a.wav", "assets/vocal-lines.json"):
            files = {"vocal-lines.json": score, key: b""}
            manifest = dict(format="thaulian.package/v0.4", id=ID, title="Test",
                            files={k: hashlib.sha256(v).hexdigest() for k, v in files.items()})
            with self.subTest(key=key):
                with ZipFile(path, "w") as z:
                    for name, value in files.items():
                        z.writestr(name, value)
                    z.writestr("manifest.json", json.dumps(manifest))
                with self.assertRaises((ValidationError, ValueError)):
                    check(path)

    def test_corruption(self):
        (self.root / "guide.wav").write_bytes(b"opaque attachment")
        a = self.build("round.json", "one", "--asset", "guide.wav")
        self.assertIn("assets/guide.wav", a["files"])
        self.cli("install", "one", "lib")
        with ZipFile(self.root / "one") as z:
            original = {n: z.read(n) for n in z.namelist()}
        for key in ("assets/guide.wav", "../unexpected", "vocal-lines.json"):
            with ZipFile(self.root / "bad", "w") as z:
                for name, value in {**original, key: b"corrupt"}.items():
                    z.writestr(name, value)
            self.cli("install", "bad", "lib", "--replace", fail=True)
        self.assertEqual(self.cli("list", "lib"), [a])


class Practice(unittest.TestCase):
    def test_binary64_adjacent_segments(self):
        score = load(EXAMPLES / "round.json")
        score["practice"] = [
            dict(at="1-1-v1", id="begin", start=0, cycle=1, section="a",
                 parts={"solo": [0, 1]}, times={"1": [0, 1]}),
            dict(at="1-1-v2", id="after", start=1, cycle=1, section="a",
                 parts={"solo": [0, 4]}, times={"1": [1, 2]})]
        for raw in (b"1", b"1.0", b"10e-1", b"1.0000000000000001"):
            with self.subTest(raw=raw):
                score["practice"][0]["times"]["1"][1] = parse(raw)
                validate(score)
        for raw in (b"0.9999999999999999", b"1.0000000000000002"):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                score["practice"][0]["times"]["1"][1] = parse(raw)
                validate(score)

    def test_integer_seconds_and_exact_ticks(self):
        boundary = 2**53
        score = load(EXAMPLES / "round.json")
        score["vocalLines"]["solo"].update(notes=[], syllables=[])
        score["measures"] = [dict(source="a", visit=1, ticks=boundary + 1)]
        score["practice"] = [
            dict(at="1-1-i1", start=0, cycle=1, section="", parts={},
                 times={"1": [0, boundary]}),
            dict(at="1-1-i2", start=boundary, cycle=1, section="", parts={},
                 times={"1": [boundary + 1, boundary + 2]})]
        validate(score)
        score["practice"][1]["times"]["1"] = [boundary, 10**350]
        with self.assertRaises(ValueError):
            validate(score)

    def test_sustained_note_and_repeated_bookmark(self):
        score = load(EXAMPLES / "round.json")
        score["practice"] = [
            dict(at="1-1-v1", id="begin", start=0, cycle=1, section="a",
                 parts={"solo":[0,1]}, times={"1":[0,.25]}),
            dict(at="1-1-v2", id="after", start=1, cycle=1, section="a",
                 parts={"solo":[0,4]}, times={"1":[.25,2]})]
        validate(score)
        for changes in (dict(at="1-1-v1"),dict(id="begin"),dict(parts={"solo":[1,4]}),
                        dict(times={"1":[.5,2]}),dict(at="1-1-i1")):
            row = score["practice"][1]
            with self.assertRaises(ValueError):
                validate(dict(score,practice=[score["practice"][0],dict(row,**changes)]))

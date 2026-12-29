"""Read verified bytes without extracting attachments or reopening a score."""
from collections import Counter
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipExtFile, ZipFile

import package
from validate import load

EX = Path(__file__).resolve().parents[1] / "examples"
A, B, C = [f"73e73bd6-c447-4c50-a2ef-96de30b9904{i}" for i in range(3)]
from vocal_digest import canonical as jcs


class Reader(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.song = self.root / "score.thaulian"
        self.audio = self.root / "room.wav"
        self.audio.write_bytes(b"opaque" * 100000)
        self.timing = self.root / "times"
        data = load(EX / "performances.json")
        del data["versions"]["studio"]
        del data["versions"]["room"]["mixes"]["estimate"]
        self.timing.write_bytes(json.dumps(data, indent=3).encode() + b"\r\n")

    def plain(self):
        return package.pack(EX / "round.json", self.song, A, "Round", [self.audio],
                            performances=self.timing, directions=EX / "directions.json",
                            practice_guide=EX / "practice-guide.json")

    def test_one_pass_for_checks_and_streamed_attachments(self):
        manifest = self.plain()
        members = Counter()
        opened, read = ZipFile.open, ZipExtFile.read

        def once(archive, name, *args, **kwargs):
            members[name] += 1
            return opened(archive, name, *args, **kwargs)

        def bounded(stream, size=-1):
            if stream.name.startswith("assets/"):
                self.assertGreaterEqual(size, 0)
            return read(stream, size)

        for inspect in (package.check, package.read_score):
            members.clear()
            with patch.object(ZipFile, "open", once), patch.object(ZipExtFile, "read", bounded):
                inspect(self.song)
            self.assertEqual(members, Counter(["manifest.json", *manifest["files"]]))

    def test_plain_score_keeps_all_present_inputs(self):
        manifest = self.plain()
        score = package.read_score(str(self.song))
        self.assertIsInstance(score, package.ScorePackage)
        self.assertEqual(score.manifest, manifest)
        self.assertIsNone(score.derived)
        self.assertEqual(score.files, {"vocal-lines.json": jcs((EX / "round.json").read_bytes()),
                                       "performances.json": jcs(self.timing.read_bytes()),
                                       "directions.json": jcs((EX / "directions.json").read_bytes()),
                                       "practice-guide.json": jcs((EX / "practice-guide.json").read_bytes())})
        for name, raw in score.files.items():
            self.assertEqual(sha256(raw).hexdigest(), manifest["files"][name])
        with self.assertRaises(TypeError):
            score.files["vocal-lines.json"] = b""

    def test_old_sources_and_fixed_lines_keep_their_existing_take(self):
        draft = self.root / "source.json"
        xml = EX / "authoring.musicxml"
        doc = load(EX / "authoring.json")
        take = self.root / "take"
        for version in ("v0.4", "v0.5", "v0.6"):
            draft.write_text(json.dumps(dict(doc, format="thaulian.authoring/" + version)))
            score_path = self.root / version
            package.pack_authoring(draft, xml, score_path, A)
            song = package.read_score(score_path)
            guide = json.loads(song.expanded_files["practice-guide.json"])
            self.assertEqual(guide["format"], "thaulian.practice-guide/v0.3")
            if version == "v0.4":
                package.pack_performances(score_path, self.timing, take, B, "Take", [self.audio])
                fixed = self.root / "lines.json"
                fixed.write_bytes(song.expanded_files["vocal-lines.json"])
                package.pack(fixed, self.song, A, "Fixed", [])
                package.read_performances(take, package.read_score(self.song))
            if version == "v0.6":
                with self.assertRaisesRegex(ValueError, "digest mismatch"):
                    package.read_performances(take, song)
            else:
                package.read_performances(take, song)

    def test_one_score_can_pair_twice_without_rereading_or_rederiving(self):
        xml, edit = EX / "authoring.musicxml", EX / "authoring.json"
        package.pack_authoring(edit, xml, self.song, A)
        targets = {}
        for identity in (B, C):
            take = self.root / identity
            raw = self.timing.read_bytes() + b" "
            self.timing.write_bytes(raw)
            item = package.pack_performances(self.song, self.timing, take, identity, "Take", [self.audio])
            targets[take] = item, raw
        with patch.object(package, "_verify_authoring", wraps=package._verify_authoring) as derive:
            score = package.read_score(self.song)
            self.song.rename(self.root / "moved")
            self.assertEqual(score.files["score.musicxml"], xml.read_bytes())
            self.assertEqual(score.files["authoring.json"], jcs(edit.read_bytes()))
            self.assertEqual(set(score.derived), {"instruments", "sources", "report"})
            self.assertTrue(score.derived["report"]["pending"])
            score.derived["report"]["pending"].clear()
            self.assertTrue(score.derived["report"]["pending"])
            for take, (manifest, raw) in targets.items():
                result = package.read_performances(take, score)
                self.assertIsInstance(result, package.PerformancePackage)
                self.assertEqual(result.manifest, manifest)
                self.assertEqual(result.performances, jcs(raw))
            self.assertEqual(derive.call_count, 1)
        out = self.root / "derived"
        package.derive_package(self.root / "moved", out)
        for name, value in score.derived.items():
            self.assertEqual(value, load(out / (name + ".json")))
        for name, raw in score.files.items():
            self.assertEqual(raw, (out / name).read_bytes())

    def test_pairing_uses_verified_id_and_digest(self):
        self.plain()
        target = self.root / "take"
        package.pack_performances(self.song, self.timing, target, C, "Take", [self.audio])
        other = self.root / "other"
        package.pack(EX / "round.json", other, B, "Other", [])
        revised = self.root / "revised"
        source = self.root / "changed"
        changed = json.loads((EX / "round.json").read_bytes())
        changed["vocalLines"]["solo"]["notes"][0]["pitch"] += 1
        source.write_text(json.dumps(changed))
        package.pack(source, revised, A, "Revised", [])
        score = package.read_score(self.song)
        for path in (other, revised):
            bad = package.read_score(path)
            bad.manifest.update(score.manifest)
            with self.assertRaisesRegex(ValueError, "score id or vocal lines digest mismatch"):
                package.read_performances(target, bad)
        with self.assertRaisesRegex(ValueError, "expected a score package"):
            package.read_score(target)
        with self.assertRaisesRegex(ValueError, "expected a performance package"):
            package.read_performances(self.song, score)
        with self.assertRaises(TypeError):
            package.read_performances(target, score.manifest)

    def test_absent_inputs_have_no_keys(self):
        package.pack(EX / "branches.json", self.song, B, "Plain", [])
        score = package.read_score(self.song)
        self.assertEqual(set(score.files), {"vocal-lines.json"})
        self.assertIsNone(score.derived)

    def test_cannot_substitute_unverified_files(self):
        self.plain()
        score = package.read_score(self.song)
        score.manifest["files"].clear()
        self.assertIn("vocal-lines.json", score.manifest["files"])
        with self.assertRaises((TypeError, ValueError)):
            replace(score, files={"vocal-lines.json": b"unchecked"})

    def test_plain_dict_is_not_a_verified_package(self):
        manifest = self.plain()
        for result_type in (package.ScorePackage, package.PerformancePackage):
            with self.assertRaises(TypeError):
                result_type(manifest)

    def rewrite(self, path, name, data, *, refresh=False):
        dest = self.root / "changed.thaulian"
        with ZipFile(path) as src, ZipFile(dest, "w") as out:
            manifest = json.loads(src.read("manifest.json"))
            if refresh:
                manifest["files"][name] = sha256(data).hexdigest()
            out.writestr("manifest.json", jcs(json.dumps(manifest).encode()))
            for member in manifest["files"]:
                out.writestr(member, data if member == name else src.read(member))
        return dest

    def test_even_a_valid_digest_does_not_prove_coverage(self):
        self.plain()
        score = package.read_score(self.song)
        take = self.root / "take"
        package.pack_performances(self.song, self.timing, take, C, "Take", [self.audio])
        for kind in ("span", "route"):
            value = load(self.timing)
            version = value["versions"]["room"]
            if kind == "span":
                version["spans"] = [[[0, 0], [9, 1]]]
                error = "Out-of-range span"
            else:
                version["mixes"]["phone"]["tracks"]["room"].update(role="vocals", routes=["absent"])
                error = "Invalid vocal route assignment"
            for path in (take, self.song):
                changed = self.rewrite(path, "performances.json", jcs(json.dumps(value).encode()), refresh=True)
                with self.assertRaisesRegex(ValueError, error):
                    if path == take:
                        package.read_performances(changed, score)
                    else:
                        package.read_score(changed)

    def test_digest_check_includes_attachments(self):
        self.plain()
        take = self.root / "take"
        package.pack_performances(self.song, self.timing, take, C, "Take", [self.audio])
        score = package.read_score(self.song)
        for path, read, args in ((self.song, package.read_score, ()), (take, package.read_performances, (score,))):
            for name, data in (("assets/room.wav", b"changed"),
                               ("performances.json", self.timing.read_bytes() + b" ")):
                with self.assertRaisesRegex(ValueError, "digest mismatch for " + name):
                    read(self.rewrite(path, name, data), *args)

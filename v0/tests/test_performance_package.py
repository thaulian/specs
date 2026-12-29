"""Detached recordings against two independent, fictional scores."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import package
from zipfile import ZipFile, ZIP_DEFLATED

from jsonschema import ValidationError
from package import check, install, manifest_validator, pack, pack_performances, recordings
from validate import load

HERE = Path(__file__).resolve().parents[1]
EX = HERE / "examples"
A, B, C, D = [f"928ca610-7c5f-48f4-8a98-06046a7a29e{i}" for i in range(4)]
from vocal_digest import canonical as jcs


class PerformancePackage(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.library = self.root / "library"
        self.score = self.root / "score"
        self.timing = self.root / "timing"
        self.audio = self.root / "room.wav"
        self.audio.write_bytes(b"opaque recording")
        pack(EX / "round.json", self.score, A, "Test", [])
        self.data = load(EX / "performances.json")
        self.versions = self.data["versions"]
        del self.versions["studio"]
        self.version = self.versions["room"]
        del self.version["mixes"]["estimate"]
        self.timing.write_text(json.dumps(self.data))
        self.first = self.root / "one"
        self.item = pack_performances(self.score, self.timing, self.first, B, "One", [self.audio])

    def cli(self, *args, fail=False):
        p = subprocess.run([sys.executable, "-B", HERE / "tools" / "package.py", *args],
                           cwd=self.root, capture_output=True, text=True)
        if fail:
            self.assertNotEqual(p.returncode, 0)
            self.assertNotIn("Traceback", p.stderr)
        else:
            self.assertEqual(p.returncode, 0, p.stderr)
            return json.loads(p.stdout)

    def test_pre_rename_pair_requires_explicit_import_and_exact_original(self):
        old, take, new = (self.root / name for name in ("early", "take", "upgraded"))
        lines = load(EX / "round.json")
        lines["format"] = "thaulian.lines/v0"
        lines["lines"] = lines.pop("vocalLines")
        def score():
            raw = json.dumps(lines, indent=2).encode()
            digest = hashlib.sha256(raw).hexdigest()
            with ZipFile(old, "w") as dest:
                dest.writestr("manifest.json", json.dumps(dict(format="thaulian.package/v0", id=A,
                                  title="early", files={"lines.json":digest})))
                dest.writestr("lines.json", raw)
            return digest
        def recording(digest):
            header = dict(self.item, format="thaulian.performance-package/v0", linesSha256=digest)
            del header["vocalLinesSha256"]
            with ZipFile(self.first) as src, ZipFile(take, "w") as dest:
                dest.writestr("manifest.json", json.dumps(header))
                for name in header["files"]:
                    dest.writestr(name, src.read(name))
        recording(score())
        self.cli("upgrade-performances", old, self.score, take, new, fail=True)
        self.assertFalse(new.exists())
        self.assertEqual(self.cli("upgrade-performances", "--early-lines", old, self.score, take, new),
                         check(new, score=self.score))
        lines["lines"]["solo"]["notes"][0]["pitch"] += 1
        digest = score()
        invalid = self.root / "invalid"
        with self.assertRaisesRegex(ValueError, "mismatch"):
            package.upgrade_performances(old, self.score, take, invalid, early_lines=True)
        recording(digest)
        with self.assertRaisesRegex(ValueError, "Changed score input"):
            package.upgrade_performances(old, self.score, take, invalid, early_lines=True)
        self.assertFalse(invalid.exists())

    def test_explicit_line_upgrade_keeps_audio_and_checks_both_scores(self):
        lines = load(EX / "round.json")
        old = self.root / "old"
        text = self.root / "lines"
        text.write_text(json.dumps(dict(lines, format="thaulian.vocal-lines/v0")))
        pack(text, old, A, "Old", [])
        take, new = self.root / "take", self.root / "new"
        before = pack_performances(old, self.timing, take, B, "Take", [self.audio])
        original = take.read_bytes()
        with self.assertRaises(ValueError):
            check(take, score=self.score)
        after = self.cli("upgrade-performances", old, self.score, take, new)
        self.assertEqual(after, check(new, score=self.score))
        self.assertEqual(after["files"], before["files"])
        self.assertEqual(after["id"], before["id"])
        self.assertNotEqual(after["vocalLinesSha256"], before["vocalLinesSha256"])
        self.assertEqual(take.read_bytes(), original)
        with self.assertRaises(FileExistsError):
            package.upgrade_performances(old, self.score, take, new)
        lines["vocalLines"]["solo"]["notes"][0]["pitch"] += 1
        text.write_text(json.dumps(lines))
        for name, identity, changed in (("other", C, EX / "round.json"), ("pitch", A, text)):
            score = self.root / name
            pack(changed, score, identity, "Other", [])
            with self.assertRaises(ValueError):
                package.upgrade_performances(old, score, take, self.root / "invalid")
            self.assertFalse((self.root / "invalid").exists())
        with self.assertRaises(ValueError):
            package.upgrade_performances(old, self.score, self.first, self.root / "invalid")

    def test_upgrade_accepts_unchanged_controls_but_not_a_new_tempo(self):
        lines = self.root / "earlier-lines"
        lines.write_text(json.dumps(dict(load(EX / "round.json"), format="thaulian.vocal-lines/v0")))
        controls = self.root / "controls"
        def score(name, source, version, bpm=60):
            controls.write_text(json.dumps(dict(format="thaulian.directions/v0." + version,
                tempos=[dict(at=0, quartersPerMinute=bpm, basis="score")])))
            path = self.root / name
            pack(source, path, A, "Same", [], directions=controls)
            return package.read_score(path)

        for v in ("3", "4"):
            old = score("source" + v, lines, v)
            package._upgrade_pair(old, score("same" + v, EX / "round.json", v))
            with self.assertRaisesRegex(ValueError, "directions"):
                package._upgrade_pair(old, score("changed" + v, EX / "round.json", v, 61))
        package._upgrade_pair(score("v3", lines, "3"), score("v4", EX / "round.json", "4"))

    def test_exact_ticks_and_channels(self):
        # Write tokens directly so no intermediate float can round off the fraction.
        self.version["spans"] = [[[0, 0], ["END", 4]]]
        self.version["mixes"]["phone"]["tracks"]["room"]["channels"] = ["CHANNEL"]
        template = json.dumps(self.data)
        for tick, channel, valid in (("8.0", "1e0", True), ("80e-1", "-0.0", True),
                                     ("8.0000000000000001", "1", False),
                                     ("8", "1.0000000000000001", False),
                                     ("8", "1e-324", False)):
            with self.subTest(tick=tick, channel=channel):
                self.timing.write_text(template.replace('"END"', tick).replace('"CHANNEL"', channel))
                out = self.root / (tick + "-" + channel)
                args = self.score, self.timing, out, B, "Take", [self.audio]
                if valid:
                    pack_performances(*args)
                    check(out, score=self.score)
                else:
                    with self.assertRaises((ValidationError, ValueError)):
                        pack_performances(*args)
                    self.assertFalse(out.exists())

    def test_detached_cli(self):
        self.cli("pack-performances", "score", "timing", "copy", "--id", B,
                 "--title", "One", "--asset", "room.wav")
        self.assertEqual(self.first.read_bytes(), (self.root / "copy").read_bytes())
        self.assertEqual(set(self.item["files"]), {"performances.json", "assets/room.wav"})
        self.assertFalse(manifest_validator.is_valid(self.item))
        self.assertEqual(self.cli("inspect", "one")["status"], "unpaired")
        self.cli("check", "one", fail=True)
        self.assertEqual(self.cli("check", "one", "--score", "score")["status"], "paired")
        self.cli("install", "one", "library", fail=True)
        self.cli("install", "score", "library")
        self.cli("install", "one", "library")
        self.assertEqual(self.cli("recordings", "library"), [dict(status="paired", manifest=self.item)])
        self.assertEqual(self.cli("list", "library"), [check(self.score)])

    def test_many_recordings_and_score_revisions(self):
        install(self.score, self.library)
        original = (self.library / (A + ".thaulian")).read_bytes()
        install(self.first, self.library)
        install(self.first, self.library)
        self.versions["second"] = dict(self.version, spans=[])
        self.timing.write_text(json.dumps(self.data))
        self.audio.write_bytes(b"new recording with same name")
        other = self.root / "other"
        pack_performances(self.score, self.timing, other, C, "Two", [self.audio])
        install(other, self.library)
        self.assertEqual((self.library / (A + ".thaulian")).read_bytes(), original)
        def states():
            return [x["status"] for x in recordings(self.library)]
        self.assertEqual(states(), ["paired", "paired"])
        rename = self.root / "rename"
        pack(EX / "round.json", rename, A, "Renamed", [])
        install(rename, self.library, replace=True)
        self.assertEqual(states(), ["paired", "paired"])
        revised = self.root / "revised"
        lines = self.root / "vocalLines"
        changed = json.loads((EX / "round.json").read_bytes())
        changed["vocalLines"]["solo"]["notes"][0]["pitch"] += 1
        lines.write_text(json.dumps(changed))
        pack(lines, revised, A, "Renamed", [])
        install(revised, self.library, replace=True)
        self.assertEqual(states(), ["mismatch", "mismatch"])
        with self.assertRaises(ValueError):
            install(self.first, self.library, replace=True)
        update = self.root / "update"
        pack_performances(revised, self.timing, update, B, "One", [self.audio])
        with self.assertRaises(ValueError):
            install(update, self.library)
        install(update, self.library, replace=True)
        self.assertEqual(states(), ["paired", "mismatch"])
        install(self.score, self.library, replace=True)
        self.assertEqual(states(), ["mismatch", "paired"])
        (self.library / (A + ".thaulian")).rename(self.root / "removed")
        self.assertEqual(states(), ["missing", "missing"])

    def test_damaged_neighbor(self):
        with self.assertRaisesRegex(ValueError, f"install score {A} first"):
            install(self.first, self.library)
        install(self.score, self.library)
        install(self.first, self.library)
        bad = self.library / (C + ".thaulian")
        bad.write_bytes(b"broken")
        good, error = recordings(self.library)
        self.assertEqual(good["status"], "paired")
        self.assertEqual(error["status"], "invalid")
        self.assertEqual(error["file"], bad.name)
        self.assertTrue(error["reason"])

    def test_list_keeps_healthy_scores(self):
        install(self.score, self.library)
        (self.library / (C + ".thaulian")).write_bytes(b"x")
        good, error = self.cli("list", "library")
        self.assertEqual(good, check(self.score))
        self.assertEqual(error["status"], "invalid")
        self.assertTrue(error["reason"])

    def test_unreadable_old_packages_are_protected(self):
        install(self.score, self.library)
        install(self.first, self.library)
        for identity, path in ((B, self.first), (A, self.score)):
            dest = self.library / (identity + ".thaulian")
            dest.write_bytes(b"x")
            for replace in (False, True):
                with self.assertRaisesRegex(ValueError, "library_damaged"):
                    install(path, self.library, replace=replace)
                self.assertEqual(dest.read_bytes(), b"x")

    def test_one_read_per_file_and_scan(self):
        install(self.score, self.library)
        for i in range(10):
            out = self.root / str(i)
            pack_performances(self.score, self.timing, out, f"128ca610-7c5f-48f4-8a98-06046a7a29e{i}",
                              "Test", [self.audio])
            install(out, self.library)
        with patch.object(package, "_read", wraps=package._read) as read, \
                patch.object(package, "inspect_performances", wraps=package.inspect_performances) as inspect:
            for state in ("paired", "invalid"):
                if state == "invalid":
                    (self.library / (A + ".thaulian")).write_bytes(b"x")
                rows = list(recordings(self.library))
                self.assertEqual([row["status"] for row in rows], [state] * (10 if state == "paired" else 11))
                self.assertEqual(read.call_count, 11)
                self.assertEqual(inspect.call_count, 10)
                read.reset_mock()
                inspect.reset_mock()

    def test_unknown_format_is_not_repaired(self):
        self.library.mkdir()
        dest = self.library / (A + ".thaulian")
        with ZipFile(dest, "w") as z:
            z.writestr("manifest.json", json.dumps(dict(format="future/v1", id=A)))
        before = dest.read_bytes()
        with self.assertRaisesRegex(ValueError, "library_unsupported"):
            install(self.score, self.library, replace=True)
        self.assertEqual(dest.read_bytes(), before)

    def test_two_scores(self):
        second = self.root / "second"
        pack(EX / "branches.json", second, D, "Test", [])
        duplicate = self.root / "duplicate"
        pack(EX / "round.json", duplicate, D, "Test", [])
        for wrong in (second, duplicate, self.first):
            with self.assertRaises(ValueError):
                check(self.first, score=wrong)
        self.version["mixes"]["phone"]["tracks"]["room"].update(role="vocals", routes=["upper"])
        self.timing.write_text(json.dumps(self.data))
        other = self.root / "other"
        pack_performances(second, self.timing, other, B, "Other", [self.audio])
        unrelated = self.root / "unrelated"
        pack(EX / "branches.json", unrelated, B, "Unrelated", [])
        for path in (self.score, second, self.first):
            install(path, self.library)
        with self.assertRaisesRegex(ValueError, "conflict"):
            install(unrelated, self.library, replace=True)
        another = self.root / "another"
        for path in (unrelated, self.score):
            install(path, another)
        with self.assertRaisesRegex(ValueError, "conflict"):
            install(self.first, another, replace=True)
        self.assertEqual(check(another / (B + ".thaulian")), check(unrelated))
        with self.assertRaisesRegex(ValueError, "reassign"):
            install(other, self.library, replace=True)
        self.assertEqual(next(recordings(self.library))["manifest"], self.item)

    def test_pair_requires_valid_references(self):
        for bad in ("tick", "route"):
            if bad == "tick":
                self.version["spans"] = [[[0, 0], [9, 1]]]
            else:
                self.version["spans"] = []
                self.version["mixes"]["phone"]["tracks"]["room"].update(role="vocals", routes=["absent"])
            with ZipFile(self.first) as z:
                files = {name: z.read(name) for name in self.item["files"]}
            files["performances.json"] = jcs(json.dumps(self.data).encode())
            item = dict(self.item, files={k: hashlib.sha256(v).hexdigest() for k, v in files.items()})
            with ZipFile(self.root / bad, "w", compression=ZIP_DEFLATED) as z:
                for k, v in files.items():
                    z.writestr(k, v)
                z.writestr("manifest.json", jcs(json.dumps(item).encode()))
            self.assertEqual(self.cli("inspect", bad)["status"], "unpaired")
            with self.assertRaises(ValueError):
                check(self.root / bad, score=self.score)

    def test_reject_extra_or_missing_files(self):
        for ext in ("pdf", "wav"):
            extra = self.root / ("other." + ext)
            extra.write_bytes(b"private")
            with self.assertRaises((ValidationError, ValueError)):
                pack_performances(self.score, self.timing, self.root / "bad", B, "Test", [self.audio, extra])
        for identity, assets in ((A, [self.audio]), (B, [])):
            with self.assertRaises(ValueError):
                pack_performances(self.score, self.timing, self.root / "bad", identity, "Test", assets)
        self.assertFalse((self.root / "bad").exists())

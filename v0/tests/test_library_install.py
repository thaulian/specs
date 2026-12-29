"""A replace request must not silently turn a source package into a playback copy."""
from hashlib import sha256
import io
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import package
from test_instrument_scores import pair
from test_repeat_ties import bar, note

ROOT = Path(__file__).resolve().parents[1]
EX = ROOT / "examples"
SONG = "dc9ea536-fe4a-42af-af30-96efda50327d"
from vocal_digest import canonical as jcs


class LibraryProtection(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.library = self.root / "library"
        self.library.mkdir()
        self.old = self.library / (SONG + ".thaulian")
        self.out = self.root / "incoming.thaulian"
        self.sibling = self.library / "unrelated"
        self.sibling.write_bytes(b"unrelated")

    def simple(self, path):
        package.pack_authoring(EX / "authoring.json", EX / "authoring.musicxml", path, SONG)

    def thin(self):
        lines = self.root / "vocalLines"
        lines.write_bytes(package.read_score(self.old).expanded_files["vocal-lines.json"])
        package.pack(lines, self.out, SONG, "Example", [])

    def separate(self, path, names, pitch="D"):
        raw, edit, scores = pair(keyboard=[note(), bar(note(step=pitch), first=True, back=2)])
        work = self.root / ("inputs-" + path.stem)
        work.mkdir()
        xml, book = work / "score", work / "edit"
        xml.write_bytes(raw)
        for row in edit["order"]:
            piece = row.pop("instrumentScores")["keys"]
            if names:
                row["instrumentScores"] = {k: piece for k in names}
        info = edit.pop("instrumentScores")["keys"]
        sources = {}
        for i, name in enumerate(names):
            data = scores["keys"] + b" " * i
            sources[name] = work / str(i)
            sources[name].write_bytes(data)
            edit.setdefault("instrumentScores", {})[name] = dict(info, sha256=sha256(data).hexdigest())
        from manuscript_fixture import manuscript
        book.write_text(json.dumps(manuscript(edit)))
        package.pack(None, path, SONG, "Study", [], musicxml=xml, authoring=book, instrument_scores=sources)

    def state(self):
        def identify(path):
            info = path.lstat()
            return info.st_ino, info.st_ctime_ns, info.st_mtime_ns, path.read_bytes()
        return {p.name: identify(p) for p in self.library.iterdir()}

    def retained(self, reason, *details):
        before = self.state()
        for replace in (False, True):
            with self.subTest(replace=replace):
                with self.assertRaises(ValueError) as caught:
                    package.install(self.out, self.library, replace)
                self.assertEqual(self.state(), before)
                message = str(caught.exception)
                self.assertNotIn("--replace", message)
                for part in (reason, str(self.old), *details):
                    self.assertIn(part, message)

    def test_identical_voice_bytes_do_not_permit_dropping_the_manuscript(self):
        self.simple(self.old)
        self.thin()
        self.retained("library_source_loss", "score.musicxml", "authoring.json")

    def test_omitting_or_renaming_one_source_keeps_the_installed_file(self):
        self.separate(self.old, ("left", "right"))
        self.separate(self.out, ("left", "renamed"))
        self.retained("library_source_loss", "right")
        self.out = self.root / "reduced"
        self.separate(self.out, ("left",))
        self.retained("library_source_loss", "right")

    def test_main_score_only_does_not_replace_separate_scores(self):
        self.separate(self.old, ("distant",))
        self.separate(self.out, ())
        self.retained("library_source_loss", "distant", "scores/")

    def test_new_bytes_for_the_same_named_source_are_an_update(self):
        self.separate(self.old, ("keys",))
        self.separate(self.out, ("keys",), "F")
        old = package.read_score(self.old)
        new = package.read_score(self.out)
        self.assertEqual(old.expanded_files["vocal-lines.json"], new.expanded_files["vocal-lines.json"])
        self.assertNotEqual(set(old.files), set(new.files))
        with self.assertRaisesRegex(ValueError, "--replace"):
            package.install(self.out, self.library)
        package.install(self.out, self.library, replace=True)
        self.assertEqual(self.old.read_bytes(), self.out.read_bytes())
        self.assertEqual(package.install(self.out, self.library), new.manifest)

    def rewrite(self, change, rehash=True):
        with ZipFile(self.old) as archive:
            files = {name: archive.read(name) for name in archive.namelist()}
        manifest = json.loads(files.pop("manifest.json"))
        change(files, manifest)
        if rehash:
            manifest["files"] = {k: sha256(v).hexdigest() for k, v in files.items()}
        with ZipFile(self.old, "w") as archive:
            archive.writestr("manifest.json", jcs(json.dumps(manifest).encode()))
            for name, raw in files.items():
                archive.writestr(name, raw)

    def test_unrecognized_container_does_not_suggest_repair(self):
        self.simple(self.old)
        self.thin()
        self.rewrite(lambda _, m: m.update(format="thaulian.package/future"))
        self.retained("library_unsupported")

    def test_the_recognized_outer_version_does_not_imply_readable_contents(self):
        def change(files, _):
            doc = json.loads(files["authoring.json"])
            files["authoring.json"] = jcs(json.dumps(dict(doc, format="thaulian.authoring/unknown")).encode())
        self.simple(self.old)
        self.thin()
        self.rewrite(change)
        self.retained("library_unsupported")

    def test_previous_rehearsal_in_a_known_container_is_kept(self):
        def change(files, _):
            old = dict(json.loads(files["practice-guide.json"]), format="thaulian.practice-guide/v0")
            old.pop("extendReviews", None)
            files["practice-guide.json"] = jcs(json.dumps(old).encode())
        package.pack(EX / "round.json", self.out, SONG, "Study", [], practice_guide=EX / "practice-guide.json")
        self.old.write_bytes(self.out.read_bytes())
        self.rewrite(change)
        self.retained("library_unsupported")

    def test_replacing_a_plan_replaces_its_reviews_too(self):
        path = self.root / "plan"
        plan = json.loads((EX / "practice-guide.json").read_text(encoding="utf-8"))
        review = dict(routes=["solo"], phrases=["wind"], reason="Checked the opening.")
        path.write_text(json.dumps(dict(plan, extendReviews=[review])), encoding="utf-8")
        package.pack(EX / "round.json", self.old, SONG, "Study", [], practice_guide=path)
        plan.pop("extendReviews", None)
        path.write_text(json.dumps(plan), encoding="utf-8")
        package.pack(EX / "round.json", self.out, SONG, "Study", [], practice_guide=path)
        original = self.state()
        with self.assertRaisesRegex(ValueError, "--replace"):
            package.install(self.out, self.library)
        self.assertEqual(self.state(), original)
        package.install(self.out, self.library, True)
        self.assertEqual(package.read_score(self.old).files["practice-guide.json"], jcs(path.read_bytes()))

    def test_previous_directions_in_a_known_container_are_kept(self):
        def change(files, _):
            old = dict(json.loads(files["directions.json"]), format="thaulian.directions/v0")
            files["directions.json"] = jcs(json.dumps(old).encode())
        package.pack(EX / "round.json", self.out, SONG, "Study", [], directions=EX / "directions.json")
        self.old.write_bytes(self.out.read_bytes())
        self.rewrite(change)
        self.retained("library_unsupported")

    def test_unrecognized_member_is_not_a_damaged_attachment(self):
        self.simple(self.old)
        self.thin()
        self.rewrite(lambda files, _: files.update({"new-source.xml": b"source"}))
        self.retained("library_unsupported")

    def test_a_bad_digest_is_not_permission_to_discard_the_old_file(self):
        self.simple(self.old)
        self.simple(self.out)
        self.rewrite(lambda files, _: files.update({"authoring.json": b"broken"}), rehash=False)
        self.retained("library_damaged")

    def test_unreadable_manuscript_is_not_a_reason_to_overwrite_its_source(self):
        self.simple(self.old)
        self.simple(self.out)
        self.rewrite(lambda files, _: files.update({"score.musicxml": b"unrecognized"}))
        self.retained("library_unverified")

    def test_optional_removals_are_visible_and_do_not_block_an_update(self):
        asset = self.root / "removed.pdf"
        asset.write_bytes(b"example")
        package.pack(EX / "round.json", self.old, SONG, "Study", [asset])
        package.pack(EX / "round.json", self.out, SONG, "Study", [])
        command = [sys.executable, "-B", ROOT / "tools/package.py", "install", self.out, self.library, "--replace"]
        proc = subprocess.run(command, text=True, capture_output=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("assets/removed.pdf", proc.stderr)
        self.assertEqual(json.loads(proc.stdout), package.check(self.out))
        self.assertEqual(self.old.read_bytes(), self.out.read_bytes())

    def test_installed_file_access_errors_do_not_depend_on_size(self):
        self.simple(self.old)
        self.out.write_bytes(self.old.read_bytes())
        original = io.open

        def deny(path, *args, **kwargs):
            if path in (self.old, str(self.old)):
                raise PermissionError(13, "Cannot read original")
            return original(path, *args, **kwargs)

        for comment in (b"", b"x"):
            with ZipFile(self.old, "a") as archive:
                archive.comment = comment
            self.assertEqual(self.old.stat().st_size == self.out.stat().st_size, not comment)
            before = self.state()
            for replace in (False, True):
                with self.subTest(comment=comment, replace=replace), patch.object(io, "open", deny):
                    with self.assertRaises(package.LibraryError) as caught:
                        package.install(self.out, self.library, replace)
                    self.assertEqual(caught.exception.code, "library_unverified")
                    self.assertEqual(caught.exception.path, self.old)
                    self.assertNotIn("--replace", str(caught.exception))
                    self.assertIn("Cannot read original", str(caught.exception))
                    self.assertIsInstance(caught.exception.__cause__, PermissionError)
                self.assertEqual(self.state(), before)

    def test_failure_to_stat_the_installed_path_is_not_an_empty_slot(self):
        self.simple(self.old)
        self.out.write_bytes(self.old.read_bytes())
        original = Path.lstat

        def deny(path):
            if path == self.old:
                raise PermissionError(13, "Cannot inspect original")
            return original(path)

        before = self.state()
        with patch.object(Path, "lstat", deny), self.assertRaises(package.LibraryError) as caught:
            package.install(self.out, self.library, True)
        self.assertEqual(caught.exception.code, "library_unverified")
        self.assertEqual(caught.exception.path, self.old)
        self.assertEqual(self.state(), before)

    def test_digest_failures_identify_which_copy_could_not_be_read(self):
        self.simple(self.old)
        self.out.write_bytes(self.old.read_bytes())
        read = package.digest
        before = self.state()
        for installed in (False, True):
            def fail(stream):
                if (Path(stream.name) == self.old) == installed:
                    raise OSError(5, "Read failed")
                return read(stream)

            with self.subTest(installed=installed), patch.object(package, "digest", fail):
                if installed:
                    with self.assertRaises(package.LibraryError) as caught:
                        package.install(self.out, self.library, True)
                    self.assertEqual(caught.exception.code, "library_unverified")
                    self.assertIsInstance(caught.exception.__cause__, OSError)
                else:
                    with self.assertRaisesRegex(OSError, "Read failed"):
                        package.install(self.out, self.library, True)
                self.assertEqual(self.state(), before)

    def test_broken_link_is_not_an_empty_slot(self):
        self.simple(self.out)
        self.old.symlink_to("missing")
        before = self.old.lstat()
        for replace in (False, True):
            with self.assertRaisesRegex(ValueError, "library_unverified"):
                package.install(self.out, self.library, replace)
            self.assertEqual(self.old.lstat().st_ino, before.st_ino)
            self.assertEqual(self.old.readlink(), Path("missing"))

    def test_verified_extra_replacement_does_not_warn_for_a_new_archive_name(self):
        self.separate(self.old, ("keys",))
        self.separate(self.out, ("keys",), "A")
        removed = []
        package.install(self.out, self.library, True, on_removed=lambda path, files: removed.extend(files))
        self.assertEqual(removed, [])

    def test_cli_protects_both_modes(self):
        self.simple(self.old)
        self.thin()
        before = self.state()
        for flags in ((), ("--replace",)):
            command = [sys.executable, "-B", ROOT / "tools/package.py", "install", self.out, self.library, *flags]
            proc = subprocess.run(command, text=True, capture_output=True)
            self.assertNotEqual(proc.returncode, 0)
            self.assertNotIn("Traceback", proc.stderr)
            self.assertNotIn("--replace", proc.stderr)
            self.assertIn("library_source_loss", proc.stderr)
            self.assertIn(str(self.old), proc.stderr)
            self.assertEqual(self.state(), before)

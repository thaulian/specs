"""v0.8 transports either written lines or one complete manuscript with its scores."""

from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from jsonschema import ValidationError
import authoring
import package
from test_authoring import specimen
from test_instrument_scores import pair
from validate import load, parse


ROOT = Path(__file__).resolve().parents[1]
EX = ROOT / "examples"
SCORE = "17ff7305-e916-467a-8e62-ea751ad272ee"
TAKE = "3d25160d-3558-40ad-919f-f50026be85f7"
V2 = "thaulian.package/v0.2"
V8 = "thaulian.package/v0.8"


def encoded(data):
    return package.vocal_digest.canonical(json.dumps(data, ensure_ascii=False, allow_nan=False).encode())


class SourcePackage(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.out = self.home / "source.thaulian"
        self.draft = EX / "authoring.json"
        self.xml = EX / "authoring.musicxml"

    def build(self, **kwargs):
        return package.pack(None, self.out, SCORE, None, [], authoring=self.draft, musicxml=self.xml, version=V8, **kwargs)

    def rewrite(self, data, *, header=None, rehash=True):
        path = self.home / "rewritten.thaulian"
        manifest = dict(package.check(self.out) if header is None else header)
        if rehash:
            manifest["files"] = {k: sha256(v).hexdigest() for k, v in data.items()}
        with ZipFile(path, "w") as z:
            for name, content in data.items():
                z.writestr(name, content)
            z.writestr("manifest.json", encoded(manifest))
        return path

    def test_v6_keeps_the_v0_lines_binding_and_rejects_new_sources(self):
        header = dict(self.build(), format=package.V6)
        manuscript = load(self.draft)
        def read(tag):
            raw = encoded(dict(manuscript, format=tag))
            files = {"authoring.json": raw, "score.musicxml": self.xml.read_bytes()}
            return package.read_score(self.rewrite(files, header=header))

        for tag in (authoring.PREVIOUS, authoring.V5):
            expanded = read(tag).expanded_files
            self.assertEqual(parse(expanded["vocal-lines.json"])["format"], "thaulian.vocal-lines/v0")
            self.assertEqual(parse(expanded["directions.json"])["format"], "thaulian.directions/v0.3")
        with self.assertRaises(ValueError):
            read(authoring.FORMAT)
        with self.assertRaises(ValueError):
            package.read_score(self.rewrite({"vocal-lines.json":encoded(load(EX / "round.json"))}, header=header))

    def test_v5_requires_previous_manuscript_and_canonical_bytes(self):
        header = dict(self.build(), format="thaulian.package/v0.5")
        doc = load(self.draft)
        old = encoded(dict(doc, format=authoring.PREVIOUS))
        def load_old(raw):
            files = {"authoring.json": raw, "score.musicxml": self.xml.read_bytes()}
            return package.read_score(self.rewrite(files, header=header))
        self.assertEqual(load_old(old).files["authoring.json"], old)
        for wrong in (old + b" ", encoded(doc)):
            with self.assertRaises(ValueError):
                load_old(wrong)

    def test_guide_review_migration_requires_the_original_and_exact_result(self):
        from vocal_digest import digest
        guide = load(EX / "practice-guide.json")
        phrase = guide["routes"][0]["phrases"][0]
        phrase.update(entryMeasure=3, endMeasure="04")
        old = encoded(guide)
        for row in guide["locations"]:
            row["measure"] = str(row["measure"])
        phrase["entryMeasure"] = "3"
        new = encoded(guide)
        key = "reviewedPracticeGuideSha256"
        source = dict(file="score.pdf", sha256="a"*64, authority=["notes"])
        doc = dict(load(self.draft), format=authoring.PREVIOUS,
                   editorial={"documents": {"source": source}, "review": {"status": "candidate", key: digest(old)}})
        migrate = authoring.migrate_guide_review
        self.assertEqual(migrate(doc, old, new)["editorial"]["review"][key], digest(new))
        self.assertEqual(doc["editorial"]["review"][key], digest(old))
        for before, after in ((new, new), (old, new.replace(b"04", b"4")), (old, old)):
            with self.assertRaises(ValueError):
                migrate(doc, before, after)

    def test_json_is_canonical_even_after_a_valid_rehash(self):
        header = self.build()
        files = dict(package.read_score(self.out).files)
        self.assertEqual(files["authoring.json"], encoded(load(self.draft)))
        self.assertEqual(files["score.musicxml"], self.xml.read_bytes())
        for name in ("authoring.json", "manifest.json"):
            with self.subTest(name=name):
                if name == "authoring.json":
                    bad = self.rewrite({**files, name: files[name] + b" "})
                else:
                    bad = self.home / "manifest"
                    with ZipFile(bad, "w") as z:
                        for key, value in files.items():
                            z.writestr(key, value)
                        z.writestr(name, encoded(header) + b"\n")
                with self.assertRaisesRegex(ValueError, name + " must be canonical"):
                    package.read_score(bad)

    def test_legacy_review_requires_the_original_even_when_content_matches(self):
        doc = dict(load(self.draft), format="thaulian.authoring/v0.3")
        raw = b'{"b":2, "a":1}\n'
        previous = sha256(raw).hexdigest()
        doc["editorial"] = {"review": {"reviewedVocalLinesSha256": previous}}
        migrate = package.vocal_digest.migrate_authoring
        for originals in ({}, {"vocal-lines.json": raw.strip()}):
            with self.assertRaisesRegex(ValueError, "original"):
                migrate(doc, originals)
        updated = migrate(doc, {"vocal-lines.json": raw})
        self.assertEqual(updated["editorial"]["review"]["reviewedVocalLinesSha256"],
                         sha256(b'{"a":1,"b":2}').hexdigest())
        self.assertEqual(doc["editorial"]["review"]["reviewedVocalLinesSha256"], previous)

    def test_previous_manuscript_preserves_raw_evidence(self):
        header = dict(self.build(), format="thaulian.package/v0.4")
        doc = dict(load(self.draft), format="thaulian.authoring/v0.3")
        data = {"authoring.json": json.dumps(doc).encode(), "score.musicxml": self.xml.read_bytes()}
        restored = package.read_score(self.rewrite(data, header=header))
        self.assertEqual(restored.files, data)
        self.assertTrue(restored.expanded_files["vocal-lines.json"].endswith(b"\n"))

    def cli(self, *args, reject=False):
        result = subprocess.run([sys.executable, "-IB", ROOT / "tools/package.py", *args],
                                cwd=self.home, capture_output=True, text=True)
        if reject:
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("Traceback", result.stderr)
            return
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_same_projections_and_origins_without_the_intermediate_file(self):
        new = self.build()
        self.assertEqual(new["format"], V8)
        self.assertEqual(set(new["files"]), {"authoring.json", "score.musicxml"})
        verified = package.read_score(self.out)
        self.assertEqual(set(verified.expanded_files) - set(verified.files),
                         {"vocal-lines.json", "directions.json", "practice-guide.json"})
        with self.assertRaises(TypeError):
            verified.expanded_files["vocal-lines.json"] = b"unverified"
        self.assertTrue(verified.derived["sources"])
        self.assertTrue(verified.derived["report"]["pending"])
        dest = self.home / "review"
        summary = package.derive_package(self.out, dest)
        self.assertEqual(summary["authoring"], verified.derived["report"]["authoring"])
        self.assertFalse((dest / "edition.json").exists())
        for name, raw in verified.expanded_files.items():
            self.assertEqual((dest / name).read_bytes(), raw)
        for name, data in verified.derived.items():
            self.assertEqual(load(dest / (name + ".json")), data)

    def test_manuscripts_default_to_v6_and_explicit_versions_must_be_exact(self):
        args = ["--id", SCORE, "--authoring", self.draft, "--musicxml", self.xml]
        expected = package.pack_authoring(self.draft, self.xml, self.out, SCORE)
        self.assertEqual(expected["format"], package.SCORE)
        self.assertEqual(self.cli("pack", "new", "--format", package.SCORE, *args), expected)
        self.assertEqual((self.home / "new").read_bytes(), self.out.read_bytes())
        report = self.cli("derive", "new", "derived")
        self.assertIn("authoring", report)
        self.assertEqual((self.home / "derived/authoring.json").read_bytes(), package.vocal_digest.canonical(self.draft.read_bytes()))
        self.assertFalse((self.home / "derived/edition.json").exists())
        for old in (V2, "thaulian.package/v0.3"):
            self.cli("pack", "old", "--format", old, *args, reject=True)
        implicit = self.home / "implicit"
        self.assertEqual(package.pack(None, implicit, SCORE, None, [], musicxml=self.xml,
                                      authoring=self.draft), expected)
        self.assertEqual(implicit.read_bytes(), self.out.read_bytes())
        for flags in (["--format", V8 + " "], ["--format", V8, "--format", V2]):
            self.cli("pack", "bad", *flags, *args, reject=True)
            self.assertFalse((self.home / "bad").exists())
        self.cli("pack", "bad", "--format", V8, "--id", SCORE, "--title", "Test",
                 "--musicxml", self.xml, "--edition", EX.parent / "tests/expanded.json", reject=True)
        self.assertFalse((self.home / "bad").exists())

    def test_plain_lines_and_optional_documents_still_work(self):
        def plain(path, **kwargs):
            return package.pack(EX / "round.json", path, SCORE, "Round", [], version=V8, **kwargs)

        header = plain(self.out, directions=EX / "directions.json", practice_guide=EX / "practice-guide.json")
        self.assertEqual(header["format"], V8)
        song = package.read_score(self.out)
        self.assertIsNone(song.derived)
        self.assertEqual(song.files["vocal-lines.json"], package.vocal_digest.canonical((EX / "round.json").read_bytes()))
        thin = self.home / "thin"
        self.assertEqual(set(plain(thin)["files"]), {"vocal-lines.json"})
        self.assertEqual(package.check(thin)["format"], V8)
        with self.assertRaises(ValueError):
            package.derive_package(thin, self.home / "derived")
        with self.assertRaises(ValueError):
            package.pack(EX / "round.json", self.home / "bad", SCORE, "Test", [], version="future")
        self.assertFalse((self.home / "bad").exists())

    def test_a_second_author_or_incomplete_source_cannot_produce_a_v4_package(self):
        for options in (
            dict(musicxml=self.xml), dict(authoring=self.draft),
            dict(musicxml=self.xml, authoring=self.draft, practice_guide=EX / "practice-guide.json"),
            dict(musicxml=self.xml, authoring=self.draft, directions=EX / "directions.json"),
        ):
            with self.subTest(options=options), self.assertRaisesRegex(ValueError, "--authoring"):
                package.pack(None, self.out, SCORE, None, [], version=V8, **options)
            self.assertFalse(self.out.exists())

    def test_bad_sources_and_stale_projections_fail_even_after_rehash(self):
        header = self.build()
        song = package.read_score(self.out)
        files = dict(song.files)

        def change(name, mutate):
            doc = parse(song.expanded_files[name])
            mutate(doc)
            return {**files, name: encoded(doc)}

        edit = (EX.parent / "tests/expanded.json").read_bytes()
        thin = {"vocal-lines.json": song.expanded_files["vocal-lines.json"]}
        extra = "scores/" + sha256(files["score.musicxml"]).hexdigest() + ".musicxml"
        variants = [
            {**files, "edition.json": edit},
            {**thin, "score.musicxml": files["score.musicxml"], "edition.json": edit},
            {**thin, extra: files["score.musicxml"]},
            {**files, extra: files["score.musicxml"]},
            {**files, "score.musicxml": files["score.musicxml"] + b" "},
            change("vocal-lines.json", lambda d: d["vocalLines"]["high"]["notes"][0].update(pitch=50)),
            change("directions.json", lambda d: d["tempos"][0].update(quartersPerMinute=99)),
            change("practice-guide.json", lambda d: d["routes"][1]["phrases"][0].update(meaning="Other")),
            change("authoring.json", lambda d: d["song"].update(title="Other")),
        ]
        variants.extend({k: v for k, v in files.items() if k != key} for key in files)
        for index, data in enumerate(variants):
            with self.subTest(case=index), self.assertRaises((ValueError, ValidationError)):
                package.check(self.rewrite(data, header=header))
        for bad in (dict(header, format=V2), dict(header, title="Wrong"), dict(header, id="bad")):
            with self.assertRaises((ValueError, ValidationError)):
                package.check(self.rewrite(files, header=bad))
        for data in ({**files, "vocal-lines.json": b"!"}, {**files, "outer.txt": b"extra"}):
            with self.assertRaises(ValueError):
                package.check(self.rewrite(data, header=header, rehash=False))

    def test_an_unselected_option_is_checked_on_write_and_read(self):
        xml, doc = specimen()
        self.xml = self.home / "score"
        self.xml.write_bytes(xml)
        self.draft = self.home / "draft"
        self.draft.write_bytes(encoded(doc))
        header = self.build()
        score = package.read_score(self.out)
        report = score.derived["report"]["authoring"]
        self.assertEqual(report["checked"], 4)
        self.assertEqual(len(report["selections"]), 4)
        choices = doc["singing"]["score"]["choices"]["second"]
        self.assertNotEqual(choices["default"], "A")
        choices["options"]["A"]["routes"]["path"]["vocalPart"] = "missing"
        changed = encoded(doc)
        with self.assertRaises(ValueError):
            package.read_score(self.rewrite({**score.files, "authoring.json": changed}, header=header))
        self.draft.write_bytes(changed)
        self.out = self.home / "invalid"
        with self.assertRaises(ValueError):
            self.build()
        self.assertFalse(self.out.exists())

    def test_independent_instrument_score_and_unresolved_source_are_preserved(self):
        xml, book, extras = pair()
        del book["decisions"]
        routes = book.pop("routes")
        routes["x"]["textKinds"] = [dict(syllables=3, vocalise=True)]
        for row in book["order"]:
            for key in ("first", "last"):
                row[key] = str(row[key])
        book["instrumentScores"]["keys"].update(basis="reference", question="Check the source")
        doc = dict(format=authoring.FORMAT, song=dict(title="Study", languages=[]),
                   singing=dict(score=book, routes=routes))
        self.draft = self.home / "author"
        self.draft.write_bytes(encoded(doc))
        self.xml = self.home / "main"
        self.xml.write_bytes(xml)
        extra = self.home / "instrument"
        extra.write_bytes(extras["keys"])
        with self.assertRaises(ValueError):
            self.build()
        header = self.build(instrument_scores={"keys": extra})
        song = package.read_score(self.out)
        path = "scores/" + sha256(extras["keys"]).hexdigest() + ".musicxml"
        self.assertEqual(set(song.files), {"score.musicxml", "authoring.json", path})
        out = self.home / "extracted"
        summary = package.derive_package(self.out, out)
        self.assertEqual((out / path).read_bytes(), extras["keys"])
        self.assertEqual(summary["pendingInstrumentScores"][0]["instrumentScore"], "keys")
        notes = song.derived["instruments"]["instrumentScores"]["keys"]["parts"]["V"]["notes"]
        self.assertEqual([h["source"]["visit"] for h in notes], [1, 1, 2])
        missing = {k: v for k, v in song.files.items() if k != path}
        for wrong in (missing, {**missing, path: xml}, {**song.files, "directions.json": b"{}"}):
            with self.assertRaises((ValueError, ValidationError)):
                package.check(self.rewrite(wrong, header=header))

    def test_recording_pairs_across_sources_for_the_same_vocal_lines(self):
        self.build()
        lines = self.home / "vocalLines"
        lines.write_bytes(package.read_score(self.out).expanded_files["vocal-lines.json"])
        plain = self.home / "plain"
        package.pack(lines, plain, SCORE, "Test", [])
        data = load(EX / "performances.json")
        del data["versions"]["studio"], data["versions"]["room"]["mixes"]["estimate"]
        audio = self.home / "room.wav"
        audio.write_bytes(b"opaque")
        timing = self.home / "timing"
        timing.write_bytes(encoded(data))
        take = self.home / "take"
        package.pack_performances(plain, timing, take, TAKE, "Take", [audio])
        score = package.read_score(self.out)
        self.assertEqual(package.read_performances(take, score).manifest["scoreId"], SCORE)
        self.assertEqual(score.vocal_lines_sha256, package.read_score(plain).vocal_lines_sha256)
        library = self.home / "library"
        package.install(self.out, library)
        package.install(take, library)
        self.assertEqual(list(package.recordings(library))[0]["status"], "paired")
        changed = self.home / "changed"
        lines.write_bytes(lines.read_bytes() + b"\n")
        package.pack(lines, changed, SCORE, "Test", [])
        paired = package.read_performances(take, package.read_score(changed))
        self.assertEqual(paired.manifest["vocalLinesSha256"], score.vocal_lines_sha256)
        self.assertNotEqual(sha256(lines.read_bytes()).hexdigest(), score.vocal_lines_sha256)

    def test_line_identity_is_independent_of_performance_directions(self):
        self.build()
        first = package.read_score(self.out).expanded_files
        doc = load(self.draft)
        doc["singing"]["directions"]["tempos"][0]["quartersPerMinute"] += 1
        self.draft = self.home / "changed.json"
        self.draft.write_bytes(encoded(doc))
        self.out = self.home / "changed.thaulian"
        self.build()
        revised = package.read_score(self.out).expanded_files
        self.assertEqual(first["vocal-lines.json"], revised["vocal-lines.json"])
        self.assertNotEqual(first["directions.json"], revised["directions.json"])
        self.assertNotEqual(first["authoring.json"], revised["authoring.json"])

    def test_library_keeps_retired_and_unknown_sources(self):
        self.build()
        song = package.read_score(self.out)
        unknown = self.rewrite(song.files, header=dict(song.manifest, format="thaulian.package/future"))
        unknown = unknown.rename(self.home / "future")
        thin = self.home / "thin"
        package.pack(EX / "round.json", thin, SCORE, "Thin", [], version=V8)
        for index, (existing, incoming, error) in enumerate((
            (self.rewrite(song.files, header=dict(song.manifest, format=V2)), self.out, "library_unsupported"),
            (self.out, thin, "library_source_loss"), (unknown, self.out, "library_unsupported"),
        )):
            with self.subTest(index=index):
                lib = self.home / str(index)
                lib.mkdir()
                dest = lib / (SCORE + ".thaulian")
                dest.write_bytes(existing.read_bytes())
                for replace in (False, True):
                    with self.assertRaisesRegex(package.LibraryError, error):
                        package.install(incoming, lib, replace=replace)
                    self.assertEqual(dest.read_bytes(), existing.read_bytes())
        lib = self.home / "verified"
        self.assertEqual(package.install(self.out, lib), song.manifest)
        self.assertEqual(self.cli("list", lib), [song.manifest])
        changed = dict(parse(song.files["authoring.json"]), format="thaulian.authoring/future")
        unknown = self.rewrite({**song.files, "authoring.json": encoded(changed)})
        installed = lib / (SCORE + ".thaulian")
        installed.write_bytes(unknown.read_bytes())
        with self.assertRaisesRegex(package.LibraryError, "library_unsupported"):
            package.install(self.out, lib, replace=True)
        self.assertEqual(installed.read_bytes(), unknown.read_bytes())

    def test_editorial_evidence_roundtrips_without_changing_the_performance(self):
        doc = load(self.draft)
        xml = self.xml.read_bytes()
        baseline = authoring.read(xml, doc)
        self.assertIsNone(baseline.editorial)
        source = dict(file="print.pdf", sha256="1"*64, authority=["score"])
        at = dict(bar=1, offset=0, groups=["first"])
        pending = dict(source="unclear", suffix="t", ipa="t", positions=[at])
        doc["editorial"] = dict(documents={"paper": source}, review=dict(status="candidate"),
                                printed=dict(document="paper", releaseCandidates=[pending]))
        self.draft = self.home / "manuscript"
        self.draft.write_bytes(encoded(doc))
        self.build()
        received = package.read_score(self.out)
        restored = authoring.read(received.files["score.musicxml"], received.files["authoring.json"])
        self.assertEqual(restored.editorial, doc["editorial"])
        self.assertEqual(restored.vocal_lines, baseline.vocal_lines)
        self.assertEqual(restored.directions, baseline.directions)
        self.assertEqual(restored.practice_guide, baseline.practice_guide)
        for key, value in (("document", "absent"), ("systems", [dict(page=1, firstBar=2, instruments=[]),
                                                                dict(page=2, firstBar=1, instruments=[])])):
            with self.subTest(key), self.assertRaises(ValueError):
                authoring.read(xml, dict(doc, editorial=dict(doc["editorial"],
                    printed=dict(doc["editorial"]["printed"], **{key: value}))))

"""Independent printed sources may share a part id, but never a repeat counter."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile
from manuscript_fixture import manuscript

from jsonschema import ValidationError
import package

from check_choices import audit_with_default
from score_expansion import derive
from test_repeat_ties import bar, note, score


def pair(voices=None, keyboard=None, positions=None, *, piano=None, divisions=2):
    # The default move is 1,1,2 for singers and 1,2,2 for players.
    raw, data = score(voices or [bar(note("a"), first=True, back=2), note("b")], piano)
    keys, _ = score(keyboard or [note(), bar(note(), first=True, back=2)])
    for key in (b"divisions", b"duration"):
        keys = keys.replace(b"<" + key + b">1<", b"<" + key + b">" + str(divisions).encode() + b"<")
    data["instrumentScores"] = {"keys": dict(sha256=sha256(keys).hexdigest(), parts=["V"], basis="score")}
    data["order"] = []
    for first, last, start in positions or [(1, 1, 1), (1, 1, 2), (2, 2, 2)]:
        row = "rest" if start is None else dict(first=start, last=start + last - first)
        data["order"].append(dict(first=first, last=last, lyricPass=1, instrumentScores={"keys": row}))
    return raw, data, {"keys": keys}


def project(item):
    xml, data, instruments = item
    return derive(xml, data, instrument_scores=instruments)
from vocal_digest import canonical as jcs


class PrintedSources(unittest.TestCase):
    def test_parts_and_visits_are_local_to_each_source(self):
        xml, data, files = pair(piano=[bar(note(step="E"), first=True, back=2), note(step="F")])
        result = project((xml, data, files))
        lines, keys, origins, report = result
        self.assertEqual([m["source"] for m in lines["measures"]], ["1", "1", "2"])
        self.assertEqual([h[0]["visit"] for h in origins["x"]], [1, 2, 1])
        self.assertEqual(set(keys["parts"]), {"K"})
        other = keys["instrumentScores"]["keys"]
        self.assertEqual(other["sha256"], sha256(files["keys"]).hexdigest())
        self.assertEqual(set(other["parts"]), {"V"})
        notes = other["parts"]["V"]["notes"]
        self.assertEqual([(n["at"], n["ticks"], n["source"]["measure"], n["source"]["visit"])
                          for n in notes], [(0, 1, 1, 1), (1, 1, 2, 1), (2, 1, 2, 2)])
        record = report["instrumentScores"]["keys"]
        self.assertEqual(record["sha256"], other["sha256"])
        self.assertEqual([(m["measure"], m["visit"]) for m in record["order"]], [(1, 1), (2, 1), (2, 2)])
        self.assertNotIn("orderReview", record)
        summary, fixed = audit_with_default(xml, data, instrument_scores=files, locate_instruments=False)
        self.assertEqual(summary["status"], "passed")
        self.assertEqual(fixed, result)

    def test_wrong_ending_with_right_lengths_is_not_silently_accepted(self):
        item = pair([note("a")] * 4, [bar(note(), first=True), bar(note(), back=2, ending=1),
                                      bar(note(), ending=2)], [(1, 2, 1), (3, 4, 1)])
        _, data, _ = item
        with self.assertRaisesRegex(ValueError, "keys.*order.*2.*2.*orderBasis"):
            project(item)
        data["instrumentScores"]["keys"]["orderBasis"] = "directive"
        review = project(item)[3]["instrumentScores"]["keys"]["orderReview"]
        self.assertEqual(review["printed"], [1, 2, 1, 3])
        self.assertEqual(review["selected"], [1, 2, 1, 2])
        self.assertEqual(review["basis"], "directive")

    def test_second_ending_is_its_own_first_visit_on_the_second_turn(self):
        keys = [bar(note(start=2), first=True), bar(note(), back=2, ending=1),
                bar(note(stop=2), ending=2)]
        item = pair([note("a")] * 4, keys, [(1, 2, 1), (3, 3, 1), (4, 4, 3)])
        _, out, _, report = project(item)
        notes = out["instrumentScores"]["keys"]["parts"]["V"]["notes"]
        self.assertNotIn("tieStart", notes[0])
        self.assertTrue(notes[2]["tieStart"] and notes[3]["tie"])
        self.assertEqual(notes[3]["source"], dict(measure=3, visit=1, note=1))
        self.assertNotIn("unmatchedInstrumentTies", report["instrumentScores"]["keys"])

    def test_explicit_rest_interrupts_a_tie_without_collapsing_time(self):
        item = pair([note("a")] * 3, [note(start=True), note(stop=True)],
                    [(1, 1, 1), (2, 2, None), (3, 3, 2)])
        _, out, _, report = project(item)
        notes = out["instrumentScores"]["keys"]["parts"]["V"]["notes"]
        self.assertEqual([n["at"] for n in notes], [0, 2])
        record = report["instrumentScores"]["keys"]
        self.assertEqual(record["order"][1], "rest")
        self.assertEqual({p["end"] for p in record["unmatchedInstrumentTies"]}, {"start", "stop"})
        self.assertNotIn("unmatchedInstrumentTies", report)

    def test_choice_combinations_use_the_same_independent_score(self):
        from test_check_choices import independent
        xml, data = independent()
        keys, _ = score([note() * 4] * 3)
        data["instrumentScores"] = {"k": dict(sha256=sha256(keys).hexdigest(), parts=["V"], basis="score")}
        data["order"] = [dict(first=1, last=3, lyricPass=1, instrumentScores={"k": dict(first=1, last=3)})]
        summary, documents = audit_with_default(xml, data, instrument_scores={"k": keys})
        self.assertEqual((summary["status"], summary["checked"]), ("passed", 12))
        self.assertEqual(documents, derive(xml, data, instrument_scores={"k": keys}, locate_instruments=True))
        summary, documents = audit_with_default(xml, data, instrument_scores={"k": keys}, limit=11)
        self.assertEqual((summary["status"], documents), ("notChecked", None))
        for wrong in ({}, {"k": keys + b" "}, {"k": xml}):
            with self.subTest(names=list(wrong)), self.assertRaisesRegex(ValueError, "instrumentScores"):
                audit_with_default(xml, data, instrument_scores=wrong, limit=11)

    def test_reference_for_instrument_selection_is_always_provisional(self):
        xml, data, files = pair()
        spec = data["instrumentScores"]["keys"]
        spec["basis"] = "reference"
        with self.assertRaisesRegex(ValueError, "keys.*question"):
            project((xml, data, files))
        spec["question"] = "Confirm this source"
        summary, docs = audit_with_default(xml, data, instrument_scores=files)
        self.assertEqual((summary["status"], summary["withPending"]), ("passed", 1))
        self.assertIn(dict(instrumentScore="keys", question=spec["question"]), docs[3]["pending"])

    def test_reference_cannot_authorize_reordering_either_score(self):
        raw, data = score([bar(note("a"), first=True, back=2)])
        data["order"] = [dict(first=1, last=1, lyricPass=1)]
        data["orderBasis"] = "reference"
        with self.assertRaisesRegex(ValueError, "orderBasis"):
            derive(raw, data)
        item = pair()
        item[1]["order"][-1]["instrumentScores"]["keys"] = "rest"
        spec = item[1]["instrumentScores"]["keys"]
        spec.update(orderBasis="reference", question="Confirm this source")
        with self.assertRaisesRegex(ValueError, "keys.*orderBasis"):
            project(item)
        spec["orderBasis"] = "directive"
        self.assertEqual(project(item)[3]["instrumentScores"]["keys"]["orderReview"]["basis"], "directive")

    def test_explicit_names_and_unique_sources_are_required(self):
        xml, data, files = pair()
        for bad in (["keys"], {"keys": files["keys"], 1: b"x", "x": b"x"}):
            with self.subTest(kind=type(bad)), self.assertRaisesRegex(ValueError, "instrumentScores"):
                derive(xml, data, instrument_scores=bad)
        data["instrumentScores"]["keys"]["sha256"] = data["scoreSha256"]
        with self.assertRaisesRegex(ValueError, "only once"):
            derive(xml, data, instrument_scores={"keys": xml})

    def test_rest_does_not_change_the_turn_of_the_second_ending(self):
        keys = [bar(note(start=2), first=True), bar(note(), back=2, ending=1),
                bar(note(stop=2), ending=2)]
        item = pair([note("a")] * 5, keys, [(1, 2, 1), (3, 3, None), (4, 4, 1), (5, 5, 3)])
        _, out, _, report = project(item)
        notes = out["instrumentScores"]["keys"]["parts"]["V"]["notes"]
        self.assertEqual([n["at"] for n in notes], [0, 1, 3, 4])
        self.assertTrue(notes[2]["tieStart"] and notes[3]["tie"])
        self.assertEqual(notes[3]["source"]["visit"], 1)
        self.assertNotIn("unmatchedInstrumentTies", report["instrumentScores"]["keys"])

    def test_pending_and_unplayed_marks_keep_their_source(self):
        marks = "<notations><articulations><caesura/></articulations></notations>"
        item = pair([note("a")], [note(marks=marks)], [(1, 1, 1)])
        item[1]["instrumentScores"]["keys"]["question"] = "Which printing?"
        report = project(item)[3]
        self.assertEqual(report["pending"], [dict(instrumentScore="keys", question="Which printing?")])
        self.assertNotIn("pauseAndBreathMarks", report)
        self.assertNotIn("caesura", report["notCarriedOver"])
        record = report["instrumentScores"]["keys"]
        self.assertEqual(record["notCarriedOver"]["caesura"], [1])
        self.assertEqual(record["pauseAndBreathMarks"][0]["part"], "V")

    def test_wrong_identity_missing_alignment_bad_ranges_and_unused_score(self):
        cases = [
            (lambda d, f: f.clear(), "instrumentScores"),
            (lambda d, f: f.update(extra=f["keys"]), "instrumentScores"),
            (lambda d, f: f.update(keys=f["keys"] + b" "), "sha256"),
            (lambda d, f: d.pop("order"), "order"),
            (lambda d, f: d["order"][1].pop("instrumentScores"), "instrumentScores"),
            (lambda d, f: d["order"][1]["instrumentScores"].update(extra="rest"), "instrumentScores"),
            (lambda d, f: d["order"][0]["instrumentScores"]["keys"].update(last=2), "count"),
            (lambda d, f: d["order"][0]["instrumentScores"]["keys"].update(first=3, last=3), "range"),
            (lambda d, f: d["instrumentScores"]["keys"].update(parts=["absent"]), "part"),
            (lambda d, f: d["instrumentScores"]["keys"].update(orderBasis="score"), "orderBasis"),
            (lambda d, f: [p.update(instrumentScores={"keys": "rest"}) for p in d["order"]], "unused"),
        ]
        for index, (mutate, error) in enumerate(cases):
            xml, data, files = pair()
            mutate(data, files)
            with self.subTest(index=index), self.assertRaisesRegex(ValueError, error):
                project((xml, data, files))
        with self.assertRaisesRegex(ValueError, "ticks"):
            project(pair([note("a"), note("b") * 2], [note() * 2, note()], [(1, 2, 1)]))

    def test_each_extra_source_is_checked_even_if_another_one_is_valid(self):
        xml, data, files = pair()
        files["wind"] = files["keys"].replace(b"<step>D", b"<step>E")
        data["instrumentScores"]["wind"] = dict(data["instrumentScores"]["keys"],
                                                sha256=sha256(files["wind"]).hexdigest())
        for row in data["order"]:
            row["instrumentScores"]["wind"] = deepcopy(row["instrumentScores"]["keys"])
        self.assertEqual(set(project((xml, data, files))[1]["instrumentScores"]), {"keys", "wind"})
        data["order"][-1]["instrumentScores"]["wind"] = "rest"
        with self.assertRaisesRegex(ValueError, "wind.*orderBasis"):
            project((xml, data, files))

    def test_single_score_uses_measure_order_not_lyric_pass(self):
        xml, data = score([bar(note("a"), first=True, back=2), note("b")])
        row = lambda i: dict(first=i, last=i, lyricPass=1)
        data["order"] = [row(1), row(2)]
        with self.assertRaisesRegex(ValueError, "orderBasis"):
            derive(xml, data)
        data["orderBasis"] = "directive"
        self.assertEqual(derive(xml, data)[3]["orderReview"]["selected"], [1, 2])
        data["order"].insert(1, row(1))
        with self.assertRaisesRegex(ValueError, "orderBasis"):
            derive(xml, data)
        del data["orderBasis"]
        self.assertNotIn("orderReview", derive(xml, data)[3])

    def test_unknown_walk_is_reported_without_certifying_it(self):
        xml, data = score([note("a") + '<sound dacapo="yes"/>'])
        data["order"] = [dict(first=1, last=1, lyricPass=1)]
        self.assertEqual(derive(xml, data)[3]["orderReview"]["status"], "unverified")


class PrintedPackages(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        raw, self.data, self.files = pair()
        self.xml, self.edit, self.extra, self.song, self.out = [
            self.root / name for name in ("voice", "book", "keyboard", "piece", "out")]
        self.xml.write_bytes(raw)
        self.data["instrumentScores"]["keys"]["question"] = "Check this part"
        self.edit.write_bytes(self.encode(manuscript(self.data)))
        self.extra.write_bytes(self.files["keys"])
        self.name = "scores/" + sha256(self.files["keys"]).hexdigest() + ".musicxml"
        self.identity = "eb5eaca3-15f5-45a5-803a-d0985fff35e2"

    @staticmethod
    def encode(obj):
        return jcs(json.dumps(obj, ensure_ascii=False).encode())

    def pack(self, **inputs):
        return package.pack(None, self.song, self.identity, "Study", [], musicxml=self.xml, authoring=self.edit,
                            instrument_scores=inputs)

    def built(self):
        self.pack(keys=self.extra)
        with ZipFile(self.song) as source:
            return {key: source.read(key) for key in source.namelist() if key != "manifest.json"}

    def rewrite(self, files):
        manifest = dict(format=package.SCORE, title="Study", id=self.identity,
                        files={k: sha256(v).hexdigest() for k, v in files.items()})
        with ZipFile(self.song, "w") as target:
            for k, v in files.items():
                target.writestr(k, v)
            target.writestr("manifest.json", self.encode(manifest))

    def cli(self, tool, *args, ok=True):
        path = Path(__file__).resolve().parents[1] / "tools" / tool
        run = subprocess.run([sys.executable, "-B", path, *args], cwd=self.root, text=True, capture_output=True)
        self.assertEqual(run.returncode == 0, ok, run.stderr)
        self.assertNotIn("Traceback", run.stderr)
        return run.stdout

    def test_sources_survive_pack_and_derive_byte_for_byte(self):
        files = self.built()
        self.assertEqual(package.SCORE, "thaulian.package/v0.8")
        self.assertEqual(set(files), {"score.musicxml", "authoring.json", self.name})
        self.assertEqual(files[self.name], self.files["keys"])
        summary = package.derive_package(self.song, self.out)
        self.assertEqual([v["instrumentScore"] for v in summary["pendingInstrumentScores"]], ["keys"])
        for path, raw in files.items():
            self.assertEqual((self.out / path).read_bytes(), raw)
        checked = package.read_score(self.song)
        self.assertEqual(checked.derived["report"]["instrumentScores"], summary["instrumentScores"])
        self.assertEqual(checked.files[self.name], self.files["keys"])

    def test_missing_extra_mismatched_and_outside_files_fail_even_after_rehashing(self):
        files = self.built()
        rest = {k: v for k, v in files.items() if k != self.name}
        other = "scores/" + "f" * 64 + ".musicxml"
        for where, content in (("", b""), (self.name, files[self.name] + b" "), (other, files[self.name]),
                               ("scores/../part.musicxml", files[self.name]),
                               ("assets/" + self.name.split("/")[1], files[self.name])):
            with self.subTest(path=where):
                self.rewrite({**rest, **({where: content} if where else {})})
                with self.assertRaises((ValidationError, ValueError)):
                    package.derive_package(self.song, self.out)
                self.assertFalse(self.out.exists())
        self.rewrite({**files, other: files[self.name]})
        with self.assertRaisesRegex(ValueError, "scores"):
            package.check(self.song)
        self.rewrite({k: v for k, v in files.items() if k not in ("score.musicxml", "authoring.json")})
        with self.assertRaises((ValidationError, ValueError)):
            package.check(self.song)

    def test_rehashed_package_cannot_confirm_a_reference(self):
        files = self.built()
        entry = self.data["instrumentScores"]["keys"]
        entry["basis"] = "reference"
        del entry["question"]
        self.rewrite({**files, "authoring.json": self.encode(manuscript(self.data))})
        with self.assertRaisesRegex(ValidationError, "question"):
            package.read_score(self.song)

    def test_wrong_order_cannot_hide_behind_correct_vocal_lines(self):
        files = self.built()
        self.data["order"][1]["instrumentScores"]["keys"] = dict(first=1, last=1)
        files["authoring.json"] = self.encode(manuscript(self.data))
        self.rewrite(files)
        with self.assertRaisesRegex(ValueError, "keys.*orderBasis"):
            package.check(self.song)

    def test_cli_and_default_checks_read_the_same_explicit_files(self):
        pair_args = ["--instrument-score", "keys", self.extra]
        import authoring
        report = authoring.read(self.xml.read_bytes(), self.edit.read_bytes(), instrument_scores=self.files).report
        self.assertIn("keys", report["instrumentScores"])
        result = self.cli("authoring.py", self.edit, self.xml, *pair_args)
        self.assertEqual(json.loads(result)["withPending"], 1)
        args = ["pack", self.song, "--id", self.identity, "--title", "Study",
                "--musicxml", self.xml, "--authoring", self.edit]
        for extra in ([], [*pair_args, *pair_args], ["--instrument-score", "wrong", self.extra]):
            self.cli("package.py", *args, *extra, ok=False)
            self.assertFalse(self.song.exists())
        self.cli("package.py", *args, *pair_args)
        self.assertEqual(package.read_score(self.song).derived["report"]["instrumentScores"], report["instrumentScores"])

    def test_pack_needs_a_map_from_names_to_local_paths(self):
        for bad in ([], [self.extra], {"keys": self.extra.name}):
            with self.subTest(kind=type(bad)), self.assertRaisesRegex(ValueError, "instrumentScores"):
                package.pack(None, self.song, self.identity, "Study", [], musicxml=self.xml, authoring=self.edit,
                             instrument_scores=bad)
            self.assertFalse(self.song.exists())

    def test_no_instrument_file_name_is_taken_from_the_score(self):
        self.data["instrumentScores"]["keys"]["sha256"] = "../outside"
        self.edit.write_bytes(self.encode(manuscript(self.data)))
        with self.assertRaises((ValidationError, ValueError)):
            self.pack(keys=self.extra)
        self.assertFalse(self.song.exists())

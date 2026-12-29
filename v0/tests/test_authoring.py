"""Author an invented score, then expose the same independently checked scores."""

from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from hashlib import sha256
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import json

import authoring
import check_choices
from authoring_score import Bars, Grid, align, replace
from score_expansion import derive
from test_assignments import written, book, across
from test_choices import options
from validate import load

EX = Path(__file__).resolve().parents[1] / "examples"


def specimen():
    xml = written([[1, 2]])
    data = book(xml, "AB", dict(path="A"))
    routes = data.pop("routes")
    routes["path"].update(name=dict(label="同行"), textKinds=[dict(syllables=8, vocalise=False)])
    data["choices"] = {
        key: across("1", "end", [visit], basis="directive", default="B", options=options("path", "AB"))
        for visit, key in enumerate(("first", "second"), 1)
    }
    plan = dict(
        wordUnit="syllable",
        referenceBars="printed",
        order=["path"],
        choices={k: dict(text=k) for k in data["choices"]},
        sections=[
            dict(cycle=i, name=None, rows=[dict(id=k, start=["1", 1, i], entries=[{"for": ["path"]}])])
            for i, k in enumerate(("one", "two"), 1)
        ],
    )
    return xml, dict(
        format=authoring.FORMAT,
        song=dict(title="交錯", languages=["cmn"]),
        singing=dict(score=data, routes=routes),
        practiceGuide=plan,
    )


class Authoring(unittest.TestCase):
    def setUp(self):
        self.doc = load(EX / "authoring.json")
        self.xml = (EX / "authoring.musicxml").read_bytes()
        self.s = self.doc["singing"]
        self.r = self.doc["practiceGuide"]
        self.row = self.r["sections"][0]["rows"][0]

    def test_full_example_and_pending(self):
        previous = deepcopy(self.doc)
        got, report = authoring.expand(self.xml, self.doc)
        self.assertEqual(previous, self.doc)
        self.assertNotIn("edition", got)
        self.assertNotIn("expandedScore", got)
        self.assertEqual(authoring.read(self.xml, self.doc).vocal_lines, derive(self.xml, load(EX.parent / "tests/expanded.json"))[0])
        self.assertEqual(report["withPending"], 1)
        self.assertEqual(report["selections"][0]["pendingDecisions"], 1)
        self.assertEqual(got["directions"]["tempos"][0]["at"], 0)
        self.assertEqual(got["practiceGuide"]["locations"][0]["singingGroups"], [["high"], ["low"]])
        self.assertEqual(got["practiceGuide"]["locations"][1]["tick"], 16)
        self.assertEqual(
            got["practiceGuide"]["routes"][0]["phrases"][0]["annotation"],
            got["practiceGuide"]["routes"][1]["phrases"][0]["annotation"],
        )

    def test_singing_without_lessons_or_recordings(self):
        del self.doc["practiceGuide"], self.s["directions"]
        for row in self.s["routes"].values():
            del row["name"]
        got, _ = authoring.expand(self.xml, self.doc)
        self.assertEqual(set(got), {"song"})
        self.assertNotIn("edition", got)
        self.assertNotIn("expandedScore", got)
        self.assertEqual(authoring.read(self.xml, self.doc).vocal_lines, derive(self.xml, load(EX.parent / "tests/expanded.json"))[0])

    def test_never_infer_participation_from_a_shared_entry(self):
        del self.row["singingGroups"]
        got, _ = authoring.expand(self.xml, self.doc)
        self.assertNotIn("singingGroups", got["practiceGuide"]["locations"][0])
        self.row["singingGroups"] = [["low"], ["low"]]
        with self.assertRaises(ValueError):
            authoring.expand(self.xml, self.doc)

    def test_role_name_requires_a_declared_single_part(self):
        self.r["performerLabels"] = {"vocal-a": "領唱"}
        got, _ = authoring.expand(self.xml, self.doc)
        first, second = got["practiceGuide"]["routes"]
        self.assertEqual(first["phrases"][0]["performer"], "領唱")
        self.assertNotIn("performer", second["phrases"][0])
        self.row["entries"][0]["performer"] = "另一人"
        with self.assertRaises(ValueError):
            authoring.expand(self.xml, self.doc)

    def test_unknown_or_incomplete_data_do_not_become_defaults(self):
        for change in (
            lambda d: d.update(format="thaulian.authoring/v0.1"),
            lambda d: d.update(edition={}),
            lambda d: d["singing"]["score"].update(scoreSha256="9" * 64),
            lambda d: d["singing"]["score"]["instructions"][0]["entries"][0].update(at=["2", 2]),
            lambda d: d["practiceGuide"]["sections"][0]["rows"][0].update(start=["1", 1]),
            lambda d: d["singing"]["routes"]["low"].update(textKinds=[dict(syllables=6, vocalise=False)]),
            lambda d: d["singing"]["routes"]["low"].update(
                textKinds=[dict(syllables=10**9, vocalise=False)]
            ),
            lambda d: d["singing"]["directions"]["tempos"][0].update(at=["1", "4/3", 1]),
            lambda d: d["singing"]["score"]["instructions"][-1].update(
                columns=["number", "quarter", "staff"]
            ),
            lambda d: d["practiceGuide"]["sections"][0]["rows"][0]["entries"][0].update(
                words=[{"singles": 10**9}]
            ),
            lambda d: d["practiceGuide"]["sections"][0]["rows"][0]["entries"][0].update(
                wordMarks=[{"word": 90}]
            ),
            lambda d: d["practiceGuide"].update(order=["high", "high"]),
        ):
            with self.subTest(case=change.__code__.co_firstlineno), self.assertRaises(ValueError):
                target = deepcopy(self.doc)
                change(target)
                authoring.expand(self.xml, target)

    def test_positions_count_written_bars_and_visits_separately(self):
        grid = Grid(Bars(["2", "2", "A"], 4), [1, 2, 1, 3], [4, 6, 4, 12])
        self.assertEqual(grid.read([{"number": "2", "index": 1}, "3/2", 2]), 12)
        self.assertEqual(grid.read("A"), 14)
        self.assertEqual(grid.read("end"), 26)
        for where in ("2", ["A", 4], ["A", 1, 2], ["A", "1/4"], ["A", True], {"number": "2", "index": 3}):
            with self.subTest(where=where), self.assertRaises(ValueError):
                grid.read(where)

    def test_default_is_the_one_declared_and_all_visits_are_checked(self):
        xml, doc = specimen()
        out, status = authoring.expand(xml, doc)
        self.assertEqual(status["checked"], 4)
        self.assertEqual(status["selections"][0]["picks"], dict(first="B", second="B"))
        lines = authoring.read(xml, doc, picks=dict(first="B", second="A")).vocal_lines
        self.assertEqual([g["group"] for g in lines["vocalLines"]["path"]["groups"]], ["B", "A"])
        with self.assertRaisesRegex(ValueError, "notChecked"):
            authoring.expand(xml, doc, limit=3)
        doc["singing"]["score"]["choices"]["second"]["options"]["A"]["routes"]["path"]["vocalPart"] = (
            "unassigned"
        )
        with self.assertRaises(ValueError):
            authoring.expand(xml, doc)

    def test_binding_to_each_printed_staff_is_recomputed_per_selection(self):
        xml, doc = specimen()
        xml = xml.replace(
            b"<note>",
            b"<direction><direction-type><dynamics><p/></dynamics></direction-type><staff>1</staff></direction><note>",
            1,
        )
        doc["singing"]["score"]["scoreSha256"] = sha256(xml).hexdigest()
        rule = dict(
            basis="editor",
            visits=[2],
            vocalParts=["A"],
            where=dict(part="P1", staff=1, measure="1", beat=1, kind="dynamics"),
        )
        doc["singing"]["staffInstructions"] = dict(staffMarks=["dynamics"], exceptions=[rule])
        _, rep = authoring.expand(xml, doc)
        for item in rep["selections"]:
            start, again = item["staffInstructions"]
            self.assertEqual(start["routes"], ["path"])
            self.assertEqual(again["routes"], ["path"] if item["picks"]["second"] == "A" else [])
        rule["visits"] = [3]
        with self.assertRaises(ValueError):
            authoring.expand(xml, doc)

    def test_staff_positions_match_exact_beats_and_distinguish_visits(self):
        for offset, beats in ((0, (1, "1/1", "2/2")), (1, ("3/2", "6/4"))):
            xml, doc = specimen()
            mark = (b"<direction><direction-type><words>p</words></direction-type>"
                    + f"<offset>{offset}</offset>".encode() + b"<staff>1</staff></direction>")
            xml = (xml.replace(b"<divisions>1", b"<divisions>2")
                   .replace(b"<duration>1", b"<duration>2").replace(b"<duration>4", b"<duration>8")
                   .replace(b"<note>", mark + b"<note>", 1))
            doc["singing"]["score"].update(scoreSha256=sha256(xml).hexdigest(), ticksPerQuarter=2)
            where = dict(part="P1", staff=1, measure="1", kind="words", beat=beats[0])
            rule = dict(basis="editor", visits=[2], vocalParts=["A"], where=where)
            rules = [rule]
            doc["singing"]["staffInstructions"] = dict(staffMarks=["words"], exceptions=rules)
            expected = authoring.expand(xml, doc)
            for beat in beats[1:]:
                with self.subTest(beat=beat):
                    where["beat"] = beat
                    self.assertEqual(authoring.expand(xml, doc), expected)
                    self.assertEqual(where["beat"], beat)
            rules.append(dict(rule, where=dict(where, beat=beats[0])))
            with self.assertRaisesRegex(ValueError, "Overlapping instructions"):
                authoring.expand(xml, doc)
            rules[1]["visits"] = [1]
            authoring.expand(xml, doc)
            where["beat"] = "4/3"
            with self.assertRaisesRegex(ValueError, "Unmatched"):
                authoring.expand(xml, doc)

    def test_staff_exception_numbers_are_local_to_the_exact_beat(self):
        xml, doc = specimen()
        mark = b"<direction><direction-type><words>a</words><words>b</words></direction-type></direction>"
        xml = xml.replace(b"<note>", mark + b"<note>", 1)
        doc["singing"]["score"]["scoreSha256"] = sha256(xml).hexdigest()
        where = dict(part="P1", staff=1, measure="1", kind="words", beat="2/2")
        rules = [dict(where=dict(where, number=n), basis="editor", vocalParts=[part])
                 for n, part in enumerate(("A", "B"), 1)]
        doc["singing"]["staffInstructions"] = dict(staffMarks=["words"], exceptions=rules)
        _, report = authoring.expand(xml, doc)
        for item in report["selections"]:
            for assigned in item["staffInstructions"]:
                self.assertEqual(assigned["vocalParts"], rules[assigned["where"]["number"] - 1]["vocalParts"])
        del rules[0]["where"]["number"]
        with self.assertRaisesRegex(ValueError, "Unmatched"):
            authoring.expand(xml, doc)

    def test_row_reference_counts_manual_positions_and_preserves_printed_end(self):
        xml, doc = specimen()
        first, second = doc["practiceGuide"]["sections"]
        first["rows"][0].update(reference="1-1-v7", displayMeasure="A")
        second["cycle"] = first["cycle"]
        guide = authoring.expand(xml, doc)[0]["practiceGuide"]
        self.assertEqual([(x["at"], x["measure"]) for x in guide["locations"]], [("1-1-v7", "A"), ("1-1-v2", "1")])
        self.assertEqual(guide["routes"][0]["phrases"][0]["endMeasure"], "1")
        first["rows"][0]["reference"] = "x"
        with self.assertRaisesRegex(ValueError, "locations"):
            authoring.expand(xml, doc)

    def test_change_history_is_selective_and_never_an_instruction(self):
        doc = load(EX / "authoring-divisi.json")
        xml = (EX / "authoring-divisi.musicxml").read_bytes()
        before = authoring.read(xml, doc)
        bare = deepcopy(doc)
        log = bare.pop("changes")
        self.assertEqual(before.changes, tuple(log))
        self.assertEqual(authoring.expand_with_default(xml, bare), authoring.expand_with_default(xml, doc))
        self.assertEqual(authoring.changes(doc, date="2027-01-04"), log[:1])
        self.assertEqual(authoring.changes(doc, route="route-a", visit=2, active=True), log[1:])
        self.assertFalse(authoring.changes(doc, route="route-b"))
        self.assertFalse(authoring.changes(doc, visit=1))
        global_row = dict(log[0], id="all", scoreSha256="f"*64)
        del global_row["routes"], global_row["visits"], global_row["date"]
        more = dict(doc, changes=[*log, global_row])
        self.assertEqual(authoring.changes(more, route="route-b", visit=1), [global_row])
        self.assertEqual(authoring.read(xml, more).vocal_lines, before.vocal_lines)
        for row in (dict(global_row, date="2027-02-29"), dict(global_row, id=log[0]["id"]),
                    dict(global_row, supersedes=["all"]), dict(global_row, supersedes=["missing"]),
                    dict(global_row, supersedes=[log[0]["id"]])):
            with self.assertRaises(ValueError):
                authoring.read(xml, dict(doc, changes=[*log, row]))

    def test_signed_ranks_and_legacy_format_are_separate(self):
        from vocal_assignments import choose
        for count in (2, 3, 4):
            heads = [dict(pitch=60+i) for i in range(count)]
            for index in range(1, count+1):
                self.assertEqual(choose(heads, -index, "a"), heads[index-1])
                self.assertEqual(choose(heads, index, "a"), heads[-index])
        doc = load(EX / "authoring-divisi.json")
        xml = (EX / "authoring-divisi.musicxml").read_bytes()
        doc.pop("changes")
        doc["format"] = authoring.V5
        old = dict(doc, format=authoring.PREVIOUS)
        old = json.loads(json.dumps(old).replace('"chord": 1', '"chord": "highest"')
                         .replace('"chord": -1', '"chord": "lowest"'))
        self.assertEqual(authoring.upgrade(old), doc)
        self.assertEqual(authoring.read(xml, old).vocal_lines, authoring.read(xml, doc).vocal_lines)
        with self.assertRaises(ValueError):
            authoring.read(xml, dict(doc, format=authoring.PREVIOUS))
        with self.assertRaises(ValueError):
            authoring.read(xml, dict(old, format=authoring.FORMAT))
        for rank in (0, -9, True, 1.5):
            invalid = deepcopy(doc)
            for part in invalid["singing"]["score"]["vocalParts"].values():
                if "chord" in part.get("notesFrom", {}):
                    part["notesFrom"]["chord"] = rank
            with self.assertRaises(ValueError):
                authoring.read(xml, invalid)

    def test_names_use_only_explicit_display_order(self):
        xml, doc = specimen()
        names = authoring.route_names(doc)
        self.assertEqual(names["routes"], [dict(id="path", label="同行")])
        self.assertEqual(names["abbreviations"], {})
        del doc["practiceGuide"]
        with self.assertRaises(ValueError):
            authoring.route_names(doc)

    def test_unique_lexicon_and_targeted_override(self):
        self.assertEqual(align("甲乙丙", {"甲乙": "あい", "丙": "う"}), "あいう")
        for lex in ({"甲": "あ"}, {"甲乙": "あい", "甲": "あ", "乙": "い"}, {"甲乙": "あ"}):
            with self.assertRaises(ValueError):
                align("甲乙", lex)
        at = dict(part="P", staff=1, layer=1, visits=[1, 2], measure=1, at=0)
        old = dict(id="r", where=[at], basis="directive", status="confirmed", about="reading", value="か")
        narrow = dict(
            id="x",
            replaces="r",
            basis="directive",
            status="confirmed",
            on=dict(visits=[2]),
            at=["1", 1],
            value="が",
        )
        edited = replace([old], [narrow], Bars(["1"], 2))
        self.assertEqual([t["where"][0]["visits"] for t in edited], [[1], [2]])
        for updates in (dict(basis="editor"), dict(on=dict(visits=[3])), dict(replaces="missing")):
            with self.assertRaises(ValueError):
                replace([old], [dict(narrow, **updates)], Bars(["1"], 2))

    def test_direct_lines_match_each_repeat_with_one_pass_per_selection(self):
        xml, doc = specimen()
        original = deepcopy(doc)
        prior, summary, default = authoring.expand_with_default(xml, doc)
        self.assertNotIn("vocalLines", prior)
        for picks, groups in (({}, ["B"]), ({"second": "A"}, ["B", "A"]),
                              ({"first": "A"}, ["A", "B"]), ({"first": "A", "second": "A"}, ["A"])):
            with self.subTest(picks=picks), patch.object(
                check_choices, "render_selection", wraps=check_choices.render_selection
            ) as render:
                result = authoring.read(xml, json.dumps(doc).encode(), picks=picks)
                self.assertEqual(render.call_count, 4)
                self.assertEqual(result.audit, summary)
                line = result.vocal_lines
                self.assertEqual(result.picks, {"first": "B", "second": "B", **picks})
                self.assertNotIn("choices", result.practice_guide)
                self.assertEqual(set(result.menu), set(result.picks))
                self.assertEqual(result.menu["second"]["text"], "second")
                self.assertFalse(hasattr(result, "edition"))
                self.assertEqual([row["group"] for row in line["vocalLines"]["path"]["groups"]], groups)
                self.assertEqual(
                    (line, result.instruments, result.sources, result.report),
                    derive(xml, authoring._checked(xml, doc, None, 256, None)[0]["expandedScore"], picks=picks, locate_instruments=True),
                )
                if not picks:
                    self.assertEqual(line, default[0])
        self.assertEqual(doc, original)

    def test_sources_are_preserved_even_when_written_layers_sound_identical(self):
        xml, doc = specimen()
        selected = {"first": "A"}
        before = authoring.read(xml, doc, picks=selected)
        parts = doc["singing"]["score"]["vocalParts"]
        parts["A"]["notesFrom"], parts["B"]["notesFrom"] = parts["B"]["notesFrom"], parts["A"]["notesFrom"]
        after = authoring.read(xml, doc, picks=selected)
        self.assertEqual(before.vocal_lines, after.vocal_lines)
        self.assertNotEqual(before.sources["path"][0][0]["layer"], after.sources["path"][0][0]["layer"])

    def test_no_partial_export_or_fallback(self):
        xml, doc = specimen()
        for picks in ({"missing": "A"}, {"first": "missing"}, {"second": True}, []):
            with self.subTest(picks=picks), self.assertRaises(ValueError):
                authoring.read(xml, doc, picks=picks)
        with self.assertRaisesRegex(ValueError, "notChecked"):
            authoring.read(xml, doc, picks={}, limit=3)
        # The default was already seen when an unselected option fails its text coverage.
        choice = doc["singing"]["score"]["choices"]["second"]
        choice["options"]["A"]["routes"]["path"] = {"tacet": True}
        with self.assertRaisesRegex(ValueError, "text kind past end"):
            authoring.read(xml, doc, picks={})

    def test_select_only_the_second_repeat_from_the_cli(self):
        xml, doc = specimen()
        out, _ = authoring.expand(xml, doc)
        expected = authoring.read(xml, doc, picks={"second":"A"}).vocal_lines
        with TemporaryDirectory() as directory:
            draft, score, picks = [Path(directory) / name for name in ("input", "score", "picks")]
            draft.write_bytes(json.dumps(doc).encode())
            score.write_bytes(xml)
            picks.write_bytes(b'{"second": "A"}')
            argv = [str(draft), str(score), "--emit", "vocal-lines"]
            for option in (["--pick", "second", "A"], ["--picks-file", str(picks)]):
                with self.subTest(option=option), redirect_stdout(StringIO()) as stream:
                    authoring.main(argv + option)
                self.assertEqual(json.loads(stream.getvalue()), expected)

    def test_emit_practice_guide(self):
        argv = [str(EX / "authoring.json"), str(EX / "authoring.musicxml"), "--emit", "practice-guide"]
        with redirect_stdout(StringIO()) as stream, redirect_stderr(StringIO()):
            authoring.main(argv)
        guide = json.loads(stream.getvalue())
        self.assertEqual(guide["format"], "thaulian.practice-guide/v0.3")
        self.assertEqual(guide, authoring.read(self.xml, load(EX / "authoring.json")).practice_guide)

    def test_direct_cli_output_keeps_unsettled_decisions_visible(self):
        argv = [str(EX / "authoring.json"), str(EX / "authoring.musicxml"), "--emit", "vocal-lines"]
        with redirect_stdout(StringIO()) as stream, redirect_stderr(StringIO()) as warnings:
            authoring.main(argv)
        self.assertEqual(json.loads(stream.getvalue()), derive(self.xml, load(EX.parent / "tests/expanded.json"))[0])
        self.assertIn("Pending", warnings.getvalue())
        for options in (["--pick", "absent", "A"],
                        ["--pick", "a", "A", "--pick", "a", "B"],
                        ["--picks-file", str(EX.parent / "tests/expanded.json")]):
            with self.subTest(options=options), redirect_stdout(StringIO()) as stream, redirect_stderr(StringIO()):
                with self.assertRaises(SystemExit):
                    authoring.main(argv + options)
                self.assertEqual(stream.getvalue(), "")
        with self.assertRaises(SystemExit), redirect_stderr(StringIO()):
            authoring.main(argv[:-2] + ["--pick", "a", "B"])

    def test_cli_can_extract_only_present_fields_and_reports_unsettled_decisions(self):
        argv = [str(EX / "authoring.json"), str(EX / "authoring.musicxml"), "--emit"]
        with redirect_stdout(StringIO()) as stream, redirect_stderr(StringIO()) as warnings:
            authoring.main(argv + ["song"])
        self.assertEqual(json.loads(stream.getvalue())["title"], self.doc["song"]["title"])
        with self.assertRaises(SystemExit), redirect_stderr(StringIO()):
            authoring.main(argv + ["edition"])
        self.assertIn("Pending", warnings.getvalue())
        with self.assertRaises(SystemExit), redirect_stderr(StringIO()):
            authoring.main(argv + ["unknown"])

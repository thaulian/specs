"""Transfer rehearsal decisions without a clock, then supply two different recordings."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from jsonschema import ValidationError
from check_practice import check as check_practice
from package import pack, check, read_score
from project import project
from practice_guide import PUNCTUATION, check_practice_guide
from validate import load, parse, validate

EX = Path(__file__).resolve().parents[1] / "examples"


def punctuation_ranges():
    """Regenerate the reference reader's ranges on Python with Unicode 16.0.0."""
    import unicodedata
    if unicodedata.unidata_version != "16.0.0":
        raise ValueError("Unicode 16.0.0 required to generate the table")
    points = (n for n in range(0x110000) if unicodedata.category(chr(n)).startswith("P"))
    start = end = next(points)
    for n in points:
        if n != end + 1:
            yield f"{start:X}-{end:X}" if start != end else f"{start:X}"
            start = n
        end = n
    yield f"{start:X}-{end:X}" if start != end else f"{start:X}"
from vocal_digest import canonical as jcs


class Punctuation(unittest.TestCase):
    def test_unicode_16_punctuation_on_every_python(self):
        from hashlib import sha256
        import unicodedata
        codes = "".join(f"{ord(c):X}\n" for c in sorted(PUNCTUATION))
        self.assertEqual(sha256(codes.encode("ascii")).hexdigest(),
                         "8213359d2eb26d7df58239227aee42a5d6cede3b23b7209dccf63a410eba236f")
        if unicodedata.unidata_version == "16.0.0":
            import practice_guide
            self.assertEqual(" ".join(punctuation_ranges()), " ".join(practice_guide.PUNCTUATION_RANGES.split()))


class Rehearsal(unittest.TestCase):
    def setUp(self):
        self.score = load(EX / "round.json")
        self.plan = load(EX / "practice-guide.json")
        self.route = self.plan["routes"][0]
        self.first, self.last = self.route["phrases"]
        self.times = dict(rates=[1], locations={"1-1-v1": {"1": 0}, "2-1-v1": {"1": 2}},
                          notes={"solo": {2*i: {"1": [i, i+1]} for i in range(4)}},
                          phrases={"solo": {"wind": {"1": [0, 2]}, "rain": {"1": [2, 4]}}},
                          counts={}, prompts={}, interludes={})

    def verify(self):
        return check_practice_guide(self.plan, self.score)

    def reject(self, rule, row, **edits):
        original = row.copy()
        row.update(edits)
        with self.assertRaisesRegex(ValueError, "^" + rule + " "):
            self.verify()
        row.clear()
        row.update(original)

    def test_performer_is_explicit_for_each_phrase_and_independent_of_group_codes(self):
        self.score["vocalLines"]["solo"]["groups"] = [dict(at=0, group="choir"), dict(at=4, group="solo")]
        view, _ = project(self.score, self.plan, **self.times)
        self.assertTrue(all("performer" not in row for row in view["routes"][0]["phrases"]))
        self.first["performer"], self.last["performer"] = "Lead", "Section"
        for groups in ([dict(at=0, group="choir"), dict(at=4, group="solo")], [dict(at=0, group="a")]):
            self.score["vocalLines"]["solo"]["groups"] = groups
            view, _ = project(self.score, self.plan, **self.times)
            self.assertEqual([p["performer"] for p in view["routes"][0]["phrases"]], ["Lead", "Section"])

    def test_review_may_explain_both_a_mark_and_a_deliberate_omission(self):
        self.first["words"][0]["extend"] = True
        before = project(self.score, self.plan, **self.times)
        self.plan["extendReviews"] = [dict(routes=["solo"], phrases=["wind", "rain"],
                                           reason="Only remind on the change of pitch.")]
        view, detail = project(self.score, self.plan, **self.times)
        self.assertEqual((view, detail), before)
        first, last = view["routes"][0]["phrases"]
        self.assertTrue(first["words"][0]["extend"])
        self.assertNotIn("extend", last["words"][0])
        with tempfile.TemporaryDirectory() as d:
            plan, dest = Path(d) / "plan", Path(d) / "example"
            plan.write_text(json.dumps(self.plan), encoding="utf-8")
            pack(EX / "round.json", dest, "95aee4a5-c28d-486a-bb9b-ab5b556c09ab", "A", [], practice_guide=plan)
            self.assertEqual(read_score(dest).files["practice-guide.json"], jcs(plan.read_bytes()))

    def test_review_scope_covers_only_the_selected_pairs(self):
        self.score["vocalLines"]["echo"] = deepcopy(self.score["vocalLines"]["solo"])
        self.plan["routes"].append(dict(deepcopy(self.route), id="echo"))
        both = dict(routes=["solo", "echo"], phrases=["rain", "wind"], reason="No reminder needed.")
        one = dict(routes=["echo"], phrases=["wind"], reason="Separately checked.")
        self.plan["extendReviews"] = [both]
        self.verify()
        self.reject("H9", self.plan, extendReviews=[both, one])
        self.plan["extendReviews"] = [dict(both, phrases=["rain"]), one]
        self.verify()  # No review for solo/wind.
        self.add_rest_route()
        for change in [dict(routes=["solo", "rest"]), dict(routes=["missing"]), dict(phrases=["2-1-v1"])]:
            with self.subTest(change):
                self.reject("H9", self.plan, extendReviews=[dict(both, **change)])
        self.plan["locations"][0]["id"] = self.first["id"] = "revised"
        self.plan["routes"][1]["phrases"][0]["id"] = "revised"
        with self.assertRaisesRegex(ValueError, "^H9 "):
            self.verify()
        one["phrases"] = ["revised"]
        self.verify()

    def test_review_of_a_merged_away_phrase_is_stale(self):
        self.plan["extendReviews"] = [dict(routes=["solo"], phrases=["wind", "rain"], reason="Checked.")]
        self.first["words"].extend(self.last["words"])
        self.route["phrases"].pop()
        self.plan["locations"].pop()
        with self.assertRaisesRegex(ValueError, "^H9 "):
            self.verify()
        del self.plan["extendReviews"]
        self.verify()

    def test_review_must_state_an_explicit_scope_and_reason(self):
        item = dict(routes=["solo"], phrases=["wind"], reason="Checked.")
        self.plan.update(extendReviews=[item])
        self.verify()
        for reviews in ([], [{}], [{k: v for k, v in item.items() if k != "routes"}],
                        [dict(item, routes=[])], [dict(item, phrases=[])], [dict(item, reason=" \n")],
                        [dict(item, routes=["solo", "solo"])], [dict(item, phrases=["wind", "wind"])],
                        [dict(item, extend=True)]):
            with self.subTest(reviews), self.assertRaises(ValidationError):
                check_practice_guide(dict(self.plan, extendReviews=reviews), self.score)

    def test_untimed_package(self):
        with tempfile.TemporaryDirectory() as d:
            dest = Path(d) / "exercise"
            pack(EX / "round.json", dest, "4e74a176-7e5a-467c-a9e6-b8f2df954ba4", "A", [],
                 practice_guide=EX / "practice-guide.json", directions=EX / "directions.json")
            self.assertEqual(set(check(dest)["files"]), {"vocal-lines.json", "directions.json", "practice-guide.json"})
        self.first["times"] = {"1": [0, 1]}
        with self.assertRaises(ValidationError):
            self.verify()

    def add_rest_route(self):
        self.score["vocalLines"]["rest"] = dict(groups=[dict(at=0, group="rest")], notes=[], syllables=[])
        route = dict(id="rest", label="休止", phrases=[])
        self.plan["routes"].append(route)
        validate(self.score)
        return route

    def test_silent_route_from_package_to_complete_song(self):
        rest = self.add_rest_route()
        self.assertEqual(self.verify()["rest"], {})
        with tempfile.TemporaryDirectory() as directory:
            lines, plan, song = (Path(directory) / name for name in ("vocalLines", "plan", "song"))
            lines.write_text(json.dumps(self.score))
            plan.write_text(json.dumps(self.plan))
            pack(lines, song, "3e9c42c0-8c8e-44c1-bcd9-fd41568fb200", "Test", [], practice_guide=plan)
            self.assertIn("practice-guide.json", check(song)["files"])
        song = load(EX / "first-song.json")
        for metro in (False, True):
            if metro:
                self.plan.update(metronome=True, beats=[[0, 2], [4, 1]])
                self.times["clock"] = {"1": {0: 0, 4: 2}}
            # Supply no notes, playback intervals or prompts for the silent route.
            view, _ = project(self.score, self.plan, **self.times)
            self.assertEqual(view["routes"][1], rest)
            song["practice"] = view
            check_practice(song)
        silent = view["metronome"].pop()
        self.assertEqual(silent, dict(route="rest", picks={}, beats={"1": []}))
        with self.assertRaisesRegex(ValueError, "^P16c "):
            check_practice(song)
        view["metronome"].append(silent)
        silent["beats"]["1"].append([0, 2])
        with self.assertRaisesRegex(ValueError, "^P16d "):
            check_practice(song)

    def test_empty_phrases_do_not_hide_omissions(self):
        rest = self.add_rest_route()
        self.reject("H4", self.route, phrases=[])
        self.reject("H3", rest, phrases=self.route["phrases"])
        self.reject("H6", rest, questions=[dict(id="q", cue=None, answer=["wind"], children=[])])
        self.reject("H7", self.plan["locations"][0], singingGroups=[["solo"], ["rest"]])
        del rest["phrases"]
        with self.assertRaises(ValidationError):
            self.verify()

    def test_placements_and_coverage(self):
        self.verify()
        self.reject("H2", self.plan["locations"][1], tick=0)
        self.reject("H2", self.plan["locations"][1], at="2-1-i1")
        self.reject("H3", self.last, tick=5)
        self.reject("H3", self.route, id="missing")
        self.reject("H4", self.last["words"][0], syllables=2)
        self.reject("H4", self.last["words"][0], reading=["a","b"])
        self.reject("H4", self.first["words"][0], written=[dict(text="A", syllables=2)])
        self.reject("H5", self.last, countIn=[2], downbeats=[0])
        self.reject("H5", self.last, cue="call", joinAfter=1)

    def test_questions(self):
        q = dict(id="q", answer=["rain"], cue="wind", children=[])
        self.route["questions"] = [q]
        self.verify()
        for changes in (dict(answer=["bad"]), dict(children=["q"]), dict(children=["bad"]),
                        dict(cue="rain"), dict(answer=["rain", "wind"])):
            self.reject("H6", q, **changes)
        self.times["prompts"] = {"solo": {"q": {"1": [0, 2]}}}
        view, _ = project(self.score, self.plan, **self.times)
        self.assertEqual(view["recall"][0]["questions"][0]["cue"], "wind")

    def test_legacy_lines_and_directions_keep_the_old_player_contract(self):
        old = dict(self.score, format="thaulian.vocal-lines/v0")
        for tag, target in ((None, "v0.1"), ("v0.3", "v0.1"), ("v0.4", "v0.2")):
            directions = dict(load(EX / "directions.json"), format="thaulian.directions/" + tag) if tag else None
            view, _ = project(old, self.plan, directions=directions, **self.times)
            self.assertEqual(view["format"], "thaulian.practice/" + target)

    def test_projection(self):
        before = deepcopy(self.plan)
        for factor in (1, 2):
            t = self.times
            t["locations"]["2-1-v1"]["1"] = 2 * factor
            for row in [*t["notes"]["solo"].values(), *t["phrases"]["solo"].values()]:
                row["1"] = [v * factor for v in row["1"]]
            view, remaining = project(self.score, self.plan, **t)
            self.assertEqual(remaining, [])
            original = load(EX / "first-song.json")["practice"]
            self.assertEqual(view["format"], "thaulian.practice/v0.2")
            self.assertNotIn("markNotices", json.dumps(view))
            for row in view["routes"][0]["phrases"]:
                for word in row["words"]:
                    self.assertEqual(len(word.pop("pitches")), len(word.pop("rhythm")["notes"]))
            if factor == 1:
                self.assertEqual(original, view)
            else:
                self.assertEqual(view["routes"][0]["phrases"][1]["times"]["1"], [4, 8])
            self.assertEqual(self.plan, before)

    def test_other_route_late_entry_and_translation(self):
        self.score = load(EX / "branches.json")
        for route in ("upper", "lower"):
            self.score["vocalLines"][route]["groups"] = [dict(at=0, group=route)]
        self.score["vocalLines"]["lower"]["notes"][0].update(at=1, ticks=3)
        validate(self.score)
        self.route["id"] = "upper"
        self.first["meaning"] = "Here"
        self.first["words"][0].pop("reading")
        self.first["annotation"] = "Count the rest."
        self.last.update(tick=8, countIn=[4,6], downbeats=[0])
        self.last["words"].pop()
        self.plan["locations"][1]["tick"] = 8
        lower = deepcopy(self.route)
        lower["id"] = "lower"
        lower["phrases"][0]["tick"] = 1
        del lower["phrases"][0]["meaning"], lower["phrases"][0]["annotation"]
        self.plan["routes"].append(lower)
        self.plan["locations"].insert(1, dict(at="1-1-i1", tick=4, until=8,
                                               label="Keys", cycle=1, measure=1, section=None))
        self.plan.update(beats=[[t,0] for t in (0,1,4,6,8)], metronome=True)
        view, pending = project(self.score, self.plan, rates=[1],
            clock={"1": {i:i for i in range(9)}}, counts={
            r: {"1": {4: 4, 6: 6}} for r in ("upper","lower")},
            locations={p["at"]: {"1": p["tick"]} for p in self.plan["locations"]},
            notes={r: {i: {"1":[i,4]}, 8: {"1":[8,12]}, 12: {"1":[12,16]}}
                   for i, r in enumerate(("upper","lower"))},
            phrases={r: {"wind":{"1":[i,4]}, "rain":{"1":[8,16]}}
                     for i, r in enumerate(("upper","lower"))},
            instruments=[dict(kind="piano", label="Keys")], prompts={}, interludes={"1-1-i1":{"1":[4,8]}})
        self.assertEqual([m["beats"]["1"] for m in view["metronome"]],
                         [[[0,0],[1,0],[8,0]], [[1,0],[8,0]]])
        self.assertNotIn("meaning", view["routes"][1]["phrases"][0])
        self.assertEqual(pending, [dict(route="upper", id="wind", annotation="Count the rest.")])
        self.assertEqual(view["interludes"][0]["words"], [])

    def test_groups_and_track_capability(self):
        self.score["vocalLines"]["also"] = deepcopy(self.score["vocalLines"]["solo"])
        self.plan["routes"].append(dict(deepcopy(self.route), id="also", label="Other"))
        for field in ("notes", "phrases"):
            self.times[field]["also"] = self.times[field]["solo"]
        self.plan["abbreviations"] = {"Pair": ["solo", "also"]}
        a, b = self.plan["locations"]
        a["singingGroups"] = [["solo"], ["also"]]
        b["singingGroups"] = [["solo", "also"]]
        self.reject("H7", a, singingGroups=[["solo"]])
        self.reject("H7", a, singingGroups=[["also"], ["also","solo"]])
        self.reject("H7", self.plan, abbreviations={"Pair":["solo","unknown"]})
        for isolated in (None, set(), {("solo", "rain")}):
            v, _ = project(self.score, self.plan, inseparable=isolated, **self.times)
            one, two = v["routes"][1]["phrases"]
            if isolated is None:
                self.assertNotIn("together", one)
            else:
                self.assertEqual(one["together"], [])
            if isolated == set():
                self.assertEqual(two["together"], ["solo"])
            else:
                self.assertNotIn("together", two)
            self.assertEqual(v["abbreviations"], self.plan["abbreviations"])

    def test_sparse_location_ids_and_empty_beats(self):
        self.plan["locations"][0]["at"] = "1-1-v2"
        times = self.times["locations"]
        times["1-1-v2"] = times.pop("1-1-v1")
        self.plan.update(metronome=True, hiddenBeats=[[0,8]])
        with self.assertRaises(ValidationError):
            self.verify()
        self.plan["beats"] = []
        view, _ = project(self.score, self.plan, clock={"1": {}}, **self.times)
        self.assertEqual(view["beats"], {"1": []})
        self.assertEqual(view["metronome"], [dict(route="solo", picks={}, beats={"1": []})])

    def test_integer_beat_levels_before_and_after_projection(self):
        from check_practice import check as check_practice
        self.plan["beats"] = parse(b"[[0.0, 1e0]]")
        view, _ = project(self.score, self.plan, clock={"1": {0: 0}}, **self.times)
        for token in (b"1.0000000000000001", b"1e-324", b"true"):
            with self.subTest(token=token):
                self.plan["beats"][0][1] = parse(token)
                with self.assertRaises(ValidationError):
                    self.verify()
                view["beats"]["1"][0][1] = parse(token)
                with self.assertRaisesRegex(ValueError, r"^P0 .*beats"):
                    check_practice(view, fragment=True)

    def test_keep_notices_on_the_exact_head_even_when_the_recording_changes(self):
        notes = self.score["vocalLines"]["solo"]["notes"]
        notes[0] = dict(at=0, pitch=60, heads=[dict(ticks=1),
                        dict(ticks=1, marks=["scoop", dict(other="turn")])])
        notes[1] = dict(at=2, pitch=62, heads=[dict(ticks=2, marks=["scoop"])])
        notes[2] = dict(at=4, pitch=60, heads=[dict(ticks=2, marks=[dict(other="tenuto")])])

        def where(tick):
            return dict(at=tick, routes=["solo"])

        def source(at, name, category="articulations"):
            row = dict(route="solo", expandedAt=at, mark=name, category=category)
            if name != "scoop":
                row["other"] = name
            return row

        report = dict(sourceTicksPerQuarter=2, sourceMarks=[source(1,"turn","ornaments"),
                      source(1,"scoop"), source(2,"scoop"), source(4,"tenuto")])
        data = dict(format="thaulian.directions/v0.4", marks=[
            dict(mark="scoop", where=[where(2), where(1)], basis="practice", effect="plain", question="private?"),
            dict(mark="turn", where=[where(1)], basis="practice", effect="plain", question="private?"),
            dict(mark="tenuto", where=[where(4)], basis="score", effect="fullValue")])
        original = deepcopy((self.score, self.plan, data, report))
        with self.assertRaisesRegex(ValueError, "^D9 "):
            project(self.score, self.plan, directions=data, **self.times)
        for pause in (0, 0.125):
            self.times["notes"]["solo"][0]["1"][1] = 1 - pause
            view, _ = project(self.score, self.plan, directions=data, report=report, **self.times)
            self.assertEqual(view["format"], "thaulian.practice/v0.2")
            first, last = view["routes"][0]["phrases"]
            word = first["words"][0]
            self.assertEqual(word["markNotices"], [dict(at=1, mark="scoop", effect="plain"),
                             dict(at=1, mark="turn", effect="plain"), dict(at=2, mark="scoop", effect="plain")])
            self.assertEqual(word["rhythm"]["notes"][0]["heads"], notes[0]["heads"])
            self.assertNotIn("private?", json.dumps(view))
            self.assertNotIn("markNotices", last["words"][0])
            self.assertEqual((self.score, self.plan, data, report), original)
        data["marks"][-1]["question"] = "ask later"
        view, _ = project(self.score, self.plan, directions=data, report=report, **self.times)
        self.assertEqual(view["routes"][0]["phrases"][1]["words"][0]["markNotices"],
                         [dict(at=4, mark="tenuto", effect="fullValue")])

    def directed_example(self):
        # Leave space after each phrase. All supplied seconds are deliberately
        # independent of the recording's notated length.
        self.score["measures"][-1]["ticks"] = 8
        notes = self.score["vocalLines"]["solo"]["notes"]
        notes[1]["fall"] = {}
        notes[2]["at"] = 6
        notes[3] = dict(at=8, pitch=notes[3]["pitch"], heads=[{"ticks": 1}, {"ticks": 1}])
        self.last.update(tick=6, watchConductor=True)
        self.plan["locations"][1]["tick"] = 6
        self.plan.update(metronome=True, beats=[[i, 0] for i in range(12)], hiddenBeats=[[4, 5]])
        self.times.update(locations={"1-1-v1": {"1": 0}, "2-1-v1": {"1": 3}},
                          notes={"solo": {a: {"1": [a / 2, b / 2]} for a, b in [(0, 2), (2, 5), (6, 8), (8, 9)]}},
                          phrases={"solo": {"wind": {"1": [0, 2.5]}, "rain": {"1": [3, 4.5]}}},
                          clock={"1": {i: i / 2 for i in range(12)}})
        return dict(format="thaulian.directions/v0.4",
                    falls=[dict(routes=["solo"], at=2, basis="practice", borrow=1, ticks=1),
                           dict(routes=["solo"], at=2, basis="directive", cents=100)],
                    releases=[dict(routes=["solo"], at=8, basis="directive", ticks=1)])

    def test_directed_window_keeps_written_ties_and_score_marks(self):
        directions = self.directed_example()
        original = deepcopy((self.score, self.plan, directions, self.times))
        view, _ = project(self.score, self.plan, directions=directions, **self.times)
        self.assertEqual([t for t, _ in view["metronome"][0]["beats"]["1"]],
                         [0, .5, 1, 1.5, 2, 3, 3.5, 4])
        self.assertEqual(view["beats"]["1"], [[i / 2, 0] for i in range(12) if i != 4])
        first, last = view["routes"][0]["phrases"]
        self.assertEqual(first["words"][0]["rhythm"]["notes"][-1], dict(at=2, ticks=2, fall={}))
        self.assertEqual(last["words"][-1]["rhythm"]["notes"][0],
                         dict(at=8, heads=[{"ticks": 1}, {"ticks": 1}]))
        self.assertEqual(original, (self.score, self.plan, directions, self.times))

    def test_one_route_borrows_and_the_other_keeps_its_written_end(self):
        directions = self.directed_example()
        self.score["vocalLines"]["both"] = deepcopy(self.score["vocalLines"]["solo"])
        self.plan["routes"].append(dict(deepcopy(self.route), id="both", label="Together"))
        for field in ("notes", "phrases"):
            self.times[field]["both"] = deepcopy(self.times[field]["solo"])
        self.times["notes"]["both"][2]["1"][1] = 2
        self.times["notes"]["both"][8]["1"][1] = 5
        self.times["phrases"]["both"]["wind"]["1"][1] = 2
        self.times["phrases"]["both"]["rain"]["1"][1] = 5
        view, _ = project(self.score, self.plan, directions=directions, **self.times)
        a, b = [{t for t, _ in r["beats"]["1"]} for r in view["metronome"]]
        self.assertEqual((a - b, b - a), ({2}, {4.5}))

    def test_extended_note_checks_count_in_even_without_metronome(self):
        directions = self.directed_example()
        self.last.pop("watchConductor")
        self.last.update(countIn=[4], downbeats=[0])
        self.times["counts"] = {"solo": {"1": {4: 2, 5: 2.5}}}
        self.verify()
        for enabled in (True, False):
            if not enabled:
                self.plan.pop("metronome")
                self.plan.pop("hiddenBeats")
                self.plan.pop("beats")
                self.times.pop("clock")
            with self.subTest(enabled=enabled), self.assertRaisesRegex(ValueError, "solo.*rain.*4.*5"):
                project(self.score, self.plan, directions=directions, **self.times)
        self.last["countIn"] = [5]
        view, _ = project(self.score, self.plan, directions=directions, **self.times)
        self.assertEqual(view["routes"][0]["phrases"][1]["countIn"], {"1": [2.5]})

    def test_directed_window_only_splits_on_a_cue(self):
        directions = self.directed_example()
        self.last.pop("watchConductor")
        view, _ = project(self.score, self.plan, directions=directions, **self.times)
        self.assertEqual(view["metronome"][0]["beats"]["1"], [[i / 2, 0] for i in range(9)])
        self.last.update(countIn=[5], downbeats=[0])
        self.times["counts"] = {"solo": {"1": {5: 2.5}}}
        view, _ = project(self.score, self.plan, directions=directions, **self.times)
        self.assertNotIn([2.5, 0], view["metronome"][0]["beats"]["1"])
        self.assertIn([2, 0], view["metronome"][0]["beats"]["1"])

    def test_project_validates_directions_but_uses_supplied_seconds(self):
        before = project(self.score, self.plan, **self.times)
        directions = dict(format="thaulian.directions/v0.4",
                          stretches=[dict(at=0, kind="fermata", spans=[[2, 5]], basis="practice")])
        self.assertEqual(before, project(self.score, self.plan, directions=directions, **self.times))
        self.assertEqual(before, project(self.score, self.plan, directions=None, **self.times))
        directions["releases"] = [dict(routes=["solo"], at=0, basis="practice", ticks=2)]
        with self.assertRaisesRegex(ValueError, "^D4 "):
            project(self.score, self.plan, directions=directions, **self.times)

    def test_project_package_reads_its_own_directions_and_plan(self):
        from project import project_package
        identity = "e82bb0ec-e74d-4bea-89dc-172bc2c110c4"
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            path = base / "plain.thaulian"
            pack(EX / "round.json", path, identity, "Plain", [])
            with self.assertRaisesRegex(ValueError, "practice-guide.json"):
                project_package(read_score(path), **self.times)
            path = base / "default.thaulian"
            pack(EX / "round.json", path, identity, "Default", [], practice_guide=EX / "practice-guide.json")
            self.assertEqual(project_package(read_score(path), **self.times),
                             project(self.score, self.plan, **self.times))
            directions = self.directed_example()
            lines, plan, detail = (base / (k + ".json") for k in ("vocalLines", "practiceGuide", "directions"))
            for file, body in ((lines, self.score), (plan, self.plan), (detail, directions)):
                file.write_text(json.dumps(body))
            path = base / "directed.thaulian"
            pack(lines, path, identity, "Directed", [], practice_guide=plan, directions=detail)
            verified = read_score(path)
        self.assertEqual(project_package(verified, **self.times),
                         project(self.score, self.plan, directions=directions, **self.times))
        with self.assertRaisesRegex(TypeError, "read_score"):
            project_package(verified.files, **self.times)
        with self.assertRaises(TypeError):
            project_package(verified, directions=None, **self.times)

    def test_beats_and_performer(self):
        self.plan["beats"] = [[0,2], [2,0], [4,1]]
        self.plan.update(metronome=True, hiddenBeats=[[2,4]])
        for spans in ([[0,3],[2,4]], [[3,3]], [[1,9]], [[5,7],[2,3]]):
            self.reject("H8", self.plan, hiddenBeats=spans)
        with self.assertRaisesRegex(ValueError, "missing beat time at 2"):
            project(self.score, self.plan, clock={"1":{0:0, 4:2}}, **self.times)
        self.reject("H8", self.plan, beats=[[2,1],[2,1]])
        part = dict(id="one", label="One")
        self.route["assignment"] = dict(base=[part], duty=None)
        self.reject("H7", self.first, performer="One")
        self.score["vocalLines"]["solo"]["syllables"][0]["text"] += "!"
        self.first.update(performer="One", scoreEnding="!")
        self.last.update(performer="One")
        v, _ = project(self.score, self.plan, clock={"1":{0:0, 2:1, 4:2}}, **self.times)
        self.assertEqual(v["beats"]["1"], [[0,2], [2,1]])
        self.assertEqual(v["metronome"][0]["beats"]["1"], [[0,2],[1,0],[2,1]])
        del self.plan["metronome"]
        silent, _ = project(self.score, self.plan, clock={"1":{0:0,2:1,4:2}}, **self.times)
        self.assertNotIn("metronome", silent)
        self.assertEqual(v["routes"][0]["phrases"][0]["scoreEnding"], "!")
        self.assertEqual(v["routes"][0]["assignment"], self.route["assignment"])

    def test_score_ending_round_trips_once_with_and_without_a_reading(self):
        first, middle, last = self.score["vocalLines"]["solo"]["syllables"]
        for mark in ("!", "……", "?!", "、"):
            with self.subTest(mark):
                first["text"] = "風" + mark
                middle["text"] = "雨" + mark
                last["text"] = "雨" + mark + mark
                self.first["scoreEnding"] = self.last["scoreEnding"] = mark
                original = deepcopy((self.score, self.plan))
                view, _ = project(self.score, self.plan, **self.times)
                one, two = view["routes"][0]["phrases"]
                a, = one["words"]
                b, c = two["words"]
                self.assertEqual(a["text"] + one["scoreEnding"], first["text"])
                self.assertEqual(a["written"][0]["text"], "風")
                self.assertEqual(a["syllables"][0]["text"], a["reading"])
                self.assertEqual(a["reading"], self.first["words"][0]["reading"][0])
                self.assertEqual(b["text"], middle["text"])
                self.assertEqual(c["text"] + two["scoreEnding"], last["text"])
                self.assertEqual(c["syllables"][-1]["text"], "雨" + mark)
                self.assertEqual(original, (self.score, self.plan))

    def test_score_ending_after_a_merged_display_and_explicit_spelling(self):
        units = self.score["vocalLines"]["solo"]["syllables"]
        units[-1]["text"] = "雨。"
        self.last["scoreEnding"] = "。"
        word = dict(syllables=2, vocalise=False, reading=["a."], sourceCounts=[2],
                    written=[dict(text="雨雨。", syllables=1)])
        self.last["words"] = [word]
        for explicit in (True, False):
            if not explicit:
                del word["written"]
            before = deepcopy(self.plan)
            view, _ = project(self.score, self.plan, **self.times)
            shown, = view["routes"][0]["phrases"][-1]["words"]
            self.assertEqual(shown["text"], "雨雨")
            self.assertEqual(shown["written"], [dict(text="雨雨", syllables=1)])
            self.assertEqual(shown["reading"], "a.")
            self.assertEqual(shown["syllables"], [dict(text="a.", notes=2)])
            self.assertEqual(self.plan, before)

    def test_score_ending_is_explicit_even_when_syllable_details_are_omitted(self):
        self.score["vocalLines"]["solo"]["syllables"][-1].update(text="La,", lang="und")
        self.last["words"][-1]["vocalise"] = True
        for use in (False, True):
            if use:
                self.last["scoreEnding"] = ","
            view, _ = project(self.score, self.plan, **self.times)
            shown = view["routes"][0]["phrases"][-1]["words"][-1]
            self.assertNotIn("syllables", shown)
            self.assertEqual(shown["text"], "La" if use else "La,")

    def test_score_ending_must_match_the_last_sung_and_written_unit(self):
        unit = self.score["vocalLines"]["solo"]["syllables"][0]
        for text, mark in (("風", "。"), ("風，", "。"), ("。", "。"), (" 。", "。"),
                           ("風\U00010ED0", "\U00010ED0"), ("風\u2E60", "\u2E60"),
                           ("Rain", "n"), ("A1", "1"), ("啊～", "～"), ("Ah !", " !")):
            with self.subTest(text=text, mark=mark):
                unit["text"] = text
                self.reject("H10", self.first, scoreEnding=mark)
        unit["text"] = "風！"
        for written in ("風。", "！", "雪！"):
            self.first["words"][0].update(written=[dict(text=written, syllables=1)])
            self.reject("H10", self.first, scoreEnding="！")

    def test_a_combined_unit_cannot_hide_an_empty_tail(self):
        last = self.score["vocalLines"]["solo"]["syllables"][-1]
        last["text"] = "。"
        word = dict(vocalise=False, syllables=2, reading=["a"], sourceCounts=[2])
        self.last["words"] = [word]
        self.reject("H10", self.last, scoreEnding="。")
        last["text"] = "雨。"
        self.last["words"] = [dict(vocalise=False, syllables=2, reading=["a", "b"],
                                   written=[dict(text="雨雨", syllables=1), dict(text="。", syllables=1)])]
        self.reject("H10", self.last, scoreEnding="。")

    def test_optional_pitch(self):
        self.reject("H4", self.last["words"][0], pitchOptional=[0])
        self.score["vocalLines"]["solo"]["syllables"][1].update(lang="ja", text="っ")
        self.last["words"][0]["pitchOptional"] = [0]
        self.reject("H4", self.last["words"][0], pitchOptional=[1])
        v, _ = project(self.score, self.plan, **self.times)
        self.assertTrue(v["routes"][0]["phrases"][1]["words"][0]["syllables"][0]["pitchOptional"])

    def test_grouped_reading(self):
        # Four notes, three source syllables, two displayed syllables.
        self.plan["locations"].pop()
        self.route["phrases"].pop()
        self.first["words"] = [dict(syllables=3, vocalise=False, reading=["ka", "no"],
                                     sourceCounts=[2, 1])]
        word = self.first["words"][0]
        line = self.score["vocalLines"]["solo"]
        for syllable, text in zip(line["syllables"], ["か", "あ", "の"], strict=True):
            syllable.update(lang="ja", text=text)
        self.times["locations"].pop("2-1-v1")
        self.times["phrases"] = {"solo": {"wind": {"1": [0,4]}}}

        def result():
            view, _ = project(self.score, self.plan, **self.times)
            return view["routes"][0]["phrases"][0]["words"][0]

        original = deepcopy(self.score)
        out = result()
        self.assertEqual(out["syllables"], [dict(text="ka", notes=3), dict(text="no", notes=1)])
        self.assertEqual(out["written"], [dict(text="かあ", syllables=1), dict(text="の", syllables=1)])
        self.assertEqual((out["reading"], out["text"]), ("kano", "かあの"))
        self.assertEqual(self.score, original)
        word["written"] = [dict(text="仮", syllables=2)]
        self.assertEqual(result()["text"], "仮")
        self.reject("H4", word, written=[dict(text="仮", syllables=3)])
        self.reject("H4", word, sourceCounts=[3])
        self.reject("H4", word, sourceCounts=[2,2])
        self.reject("H4", word, sourceCounts=[1,1,1], reading=["a","b","c"],
                    written=[dict(text="Test", syllables=3)])
        self.reject("H4", word, pitchOptional=[0])
        self.reject("H4", word, pitchOptional=[2])
        line["notes"][1]["ticks"] = 1
        validate(self.score)
        self.reject("H4", word)
        word["sourceCounts"] = [1,2]
        self.verify()  # The rest now lies between two display syllables.

    def test_optional_pitch_uses_display_index(self):
        self.plan["locations"].pop()
        self.route["phrases"].pop()
        line = self.score["vocalLines"]["solo"]
        line["syllables"] = [dict(lang="ja", text=c, notes=1) for c in "かあっこ"]
        line["notes"][2]["pitch"] = line["notes"][1]["pitch"]
        word = dict(syllables=3, vocalise=False, reading=["kā","k"],
                    sourceCounts=[2,1], pitchOptional=[1])
        self.first["words"] = [word, dict(syllables=1, vocalise=False)]
        self.times["locations"].pop("2-1-v1")
        self.times["phrases"] = {"solo": {"wind": {"1": [0,4]}}}
        view, _ = project(self.score, self.plan, **self.times)
        out = view["routes"][0]["phrases"][0]["words"][0]
        self.assertEqual(out["syllables"], [dict(text="kā", notes=2),
                                            dict(text="k", notes=1, pitchOptional=True)])
        self.reject("H4", word, pitchOptional=[0])

    def test_grouped_reading_requires_canonical_counts(self):
        word = self.last["words"][0]
        word["sourceCounts"] = [1]
        with self.assertRaises(ValidationError):
            self.verify()
        word["reading"] = ["ame"]
        self.reject("H4", word)
        word["sourceCounts"] = [0]
        with self.assertRaises(ValidationError):
            self.verify()

    def test_vocalise_language_is_explicit(self):
        source = self.score["vocalLines"]["solo"]["syllables"][1]
        source.update(lang="und", text="lu")
        word = self.last["words"][0]
        for lang, vocalise, expected in (("und", False, "und"), ("und", True, "zxx"),
                                         ("zxx", True, "zxx"), ("ja", True, "ja")):
            source["lang"] = lang
            word["vocalise"] = vocalise
            view, _ = project(self.score, self.plan, **self.times)
            out = view["routes"][0]["phrases"][1]["words"][0]
            self.assertEqual(out["lang"], expected)
            self.assertEqual(source["lang"], lang)
            self.assertEqual("syllables" in out, not vocalise)

    def test_display_spelling_keeps_the_source_and_does_not_add_a_reading(self):
        units = self.score["vocalLines"]["solo"]["syllables"]
        units[0].update(text="light", lang="en", reading="laɪt")
        units[1].update(text="sun", lang="en")
        units[2].update(text="rise", lang="en")
        self.first["words"] = [dict(syllables=1, vocalise=False,
                                    written=[dict(text="Light,", syllables=1)])]
        self.last["words"] = [dict(syllables=2, vocalise=False,
                                   written=[dict(text="Sun-", syllables=1), dict(text="rise?", syllables=1)])]
        saved = deepcopy((self.score, self.plan))
        view, _ = project(self.score, self.plan, **self.times)
        first, last = (row["words"][0] for row in view["routes"][0]["phrases"])
        self.assertEqual(first["text"], "Light,")
        self.assertEqual(first["syllables"], [dict(text="Light,", notes=2)])
        self.assertEqual(last["text"], "Sun-rise?")
        self.assertEqual(last["syllables"], [dict(text="Sun-", notes=1), dict(text="rise?", notes=1)])
        for word in (first, last):
            self.assertNotIn("reading", word)
            self.assertNotIn("written", word)
        self.assertEqual(saved, (self.score, self.plan))

    def test_spelling_differences_keep_route_phrase_word_and_group(self):
        from practice_guide import spelling_differences
        self.first["words"][0]["written"] = [dict(text="風", syllables=1)]
        self.last["words"][1]["written"] = [dict(text="雨。", syllables=1)]
        other = deepcopy(self.route)
        other.update(id="next", label="另一部")
        self.plan["routes"].append(other)
        self.score["vocalLines"]["next"] = deepcopy(self.score["vocalLines"]["solo"])
        other["phrases"][0]["words"][0]["written"][0]["text"] = "風！"
        before = deepcopy((self.plan, self.score))
        rain = dict(phrase="rain", word=2, group=1, source="雨", written="雨。")
        self.assertEqual(spelling_differences(self.plan, self.score), [
            dict(rain, route="solo"),
            dict(route="next", phrase="wind", word=1, group=1, source="風", written="風！"),
            dict(rain, route="next")])
        self.assertEqual(before, (self.plan, self.score))

    def test_spelling_differences_compare_the_groups_even_when_the_word_matches(self):
        from practice_guide import spelling_differences
        pieces = self.score["vocalLines"]["solo"]["syllables"]
        pieces[1]["text"], pieces[2]["text"] = "海風", "雨"
        word = dict(syllables=2, vocalise=False, written=[
            dict(text="海", syllables=1), dict(text="風雨", syllables=1)])
        self.last["words"] = [word]
        changes = spelling_differences(self.plan, self.score)
        self.assertEqual([(c["group"], c["source"], c["written"]) for c in changes],
                         [(1, "海風", "海"), (2, "雨", "風雨")])

    def test_spelling_review_follows_display_groups_and_validates_first(self):
        from practice_guide import spelling_differences
        self.plan["locations"].pop()
        self.route["phrases"].pop()
        word = dict(syllables=3, vocalise=False, reading=["a", "b"], sourceCounts=[2, 1],
                    written=[dict(text="風雨", syllables=1), dict(text="雨。", syllables=1)])
        self.first["words"] = [word]
        self.assertEqual(spelling_differences(self.plan, self.score),
                         [dict(route="solo", phrase="wind", word=1, group=2, source="雨", written="雨。")])
        word["written"] = [dict(text="雲", syllables=2)]
        self.assertEqual(spelling_differences(self.plan, self.score)[0]["source"], "風雨雨")
        word["written"] = [dict(text="雲", syllables=1)]
        with self.assertRaisesRegex(ValueError, "^H4 "):
            spelling_differences(self.plan, self.score)

    def test_spelling_cli_does_not_treat_a_difference_as_an_error(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from practice_guide import main
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "plan.json"
            args = [str(EX / "round.json"), str(path)]
            for text in ["風", "風！"]:
                self.first["words"][0]["written"] = [dict(text=text, syllables=1)]
                path.write_text(json.dumps(self.plan))
                with redirect_stdout(stream := StringIO()):
                    main(args)
                self.assertEqual(len(json.loads(stream.getvalue())), int(text != "風"))

    def test_written_alone_needs_one_explicit_group_per_source_syllable(self):
        word = dict(syllables=2, vocalise=False, written=[dict(text="two", syllables=2)])
        self.last["words"] = [word]
        with self.assertRaises(ValidationError):
            self.verify()
        word["written"] = [dict(text="one", syllables=1)]
        self.reject("H4", word)
        word.update(sourceCounts=[2])
        with self.assertRaises(ValidationError):
            self.verify()

    def test_written_without_reading_does_not_overrule_score_ending(self):
        unit = self.score["vocalLines"]["solo"]["syllables"][-1]
        unit["text"] = "雨！！"
        word = self.last["words"][-1]
        word.update(written=[dict(text=unit["text"], syllables=1)])
        self.last["scoreEnding"] = "！"
        for vocalise in (False, True):
            word["vocalise"] = vocalise
            view, _ = project(self.score, self.plan, **self.times)
            shown = view["routes"][0]["phrases"][-1]["words"][-1]
            self.assertEqual(shown["text"], "雨！")
            if vocalise:
                self.assertNotIn("syllables", shown)
            else:
                self.assertEqual(shown["syllables"], [dict(text="雨！", notes=1)])
            self.assertEqual(word["written"][0]["text"], "雨！！")
        self.reject("H10", word, written=[dict(text="雪！！", syllables=1)])

    def test_old_rehearsal_id_is_not_silently_upgraded(self):
        self.plan["format"] = "thaulian.practice-guide/v0.1"
        with self.assertRaises(ValidationError):
            self.verify()

    def test_display_is_separate(self):
        self.first["words"][0].pop("reading")
        view, _ = project(self.score, self.plan, **self.times)
        self.assertNotIn("reading", view["routes"][0]["phrases"][0]["words"][0])
        self.last["words"] = [dict(syllables=2, vocalise=False, reading=["lu","lu"],
                                   written=[dict(text="Example", syllables=2)])]
        view, _ = project(self.score, self.plan, **self.times)
        word = view["routes"][0]["phrases"][1]["words"][0]
        self.assertEqual((word["text"], word["reading"]), ("Example", "lulu"))

"""The same performance travels with a manuscript or independent vocal lines."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

from jsonschema import ValidationError
import authoring
import package
from directions import check_directions
from performance_curves import PerformanceClock
from route_dynamics import RouteDynamics
from validate import encoded_result, load, parse

EX = Path(__file__).resolve().parents[1]/"examples"
ID = "48e05f69-f202-4c70-ae89-2563372e9288"


class Curves(unittest.TestCase):
    def setUp(self):
        self.lines = load(EX/"round.json")
        self.data = dict(format="thaulian.directions/v0.5", tempos=[
            dict(at=0, quartersPerMinute=120, basis="score",
                 transition=dict(until=8, target=60, basis="directive", shapeBasis="practice"))])

    def test_beats_and_interior(self):
        expected = [(.25, [.6029131592, 1.3233804423, 2.1504908086, 3.0903548890]),
                    (.5, [.5341255705, 1.1507282898, 1.8800145170, 2.7725887222]),
                    (.7, [.5058620199, 1.0479858141, 1.6773966271, 2.5031470034])]
        for mean, values in expected:
            self.data["tempos"][0]["transition"]["meanTempoAt"] = mean
            c = PerformanceClock(self.lines, self.data)
            for k, value in enumerate(values, 1):
                self.assertAlmostEqual(c.seconds(2*k), value, places=8)
                self.assertAlmostEqual(c.seconds(2*k, rate=.5), 2*value, places=8)
            if mean == .5:
                self.assertGreater((values[2]+values[3])/2-c.seconds(7), .024)
                self.assertNotAlmostEqual(c.seconds(4), c.duration/2)

    def test_endpoint_jump_and_stretch(self):
        t = self.data["tempos"][0]["transition"]
        t.update(until=4)
        self.data["stretches"] = [dict(at=4, spans=[[2,4]], basis="score",kind="fermata")]
        c = PerformanceClock(self.lines, self.data)
        self.assertAlmostEqual(c.seconds(8)-c.seconds(4), 3)
        self.data["tempos"].append(dict(at=4, quartersPerMinute=90, basis="score"))
        c = PerformanceClock(self.lines, self.data)
        self.assertAlmostEqual(c.seconds(8)-c.seconds(4), 2)
        del t["target"], t["basis"]
        implicit = PerformanceClock(self.lines, self.data)
        self.assertLess(implicit.seconds(4), c.seconds(4))

    def test_loop_hints_and_bad_inputs(self):
        frame = dict(at=0, until=8, intensity=2, frameLength=4, loop=True, basis="practice")
        baseline = PerformanceClock(self.lines, self.data)
        self.data.update(rubato=[frame], tempoHints=[dict(at=0,kind="ritardando",basis="score")])
        c = PerformanceClock(self.lines, self.data)
        for at in (0,4,8):
            self.assertEqual(c.seconds(at), baseline.seconds(at))
        self.assertEqual(c.seconds(6), baseline.seconds(5))
        for change in (dict(loop=False),dict(frameLength=3),dict(intensity=0),dict(lateStart=.1),
                       dict(at=8),dict(until=12)):
            with self.subTest(change=change), self.assertRaises((ValueError, ValidationError)):
                check_directions(dict(self.data, rubato=[dict(frame, **change)]),self.lines)
        for change in (dict(format="thaulian.directions/v0.4"),
                       dict(stretches=[dict(at=1,kind="fermata",spans=[[1,2]],basis="score")]),
                       dict(tempos=self.data["tempos"]+[dict(at=3,quartersPerMinute=90,basis="practice")])):
            with self.assertRaises((ValueError, ValidationError)):
                check_directions(dict(self.data,**change), self.lines)
        del self.data["tempos"][0]["transition"]["target"]
        del self.data["tempos"][0]["transition"]["basis"]
        with self.assertRaises(ValueError):
            check_directions(self.data, self.lines)

    def test_both_paths_and_identity(self):
        doc = load(EX/"authoring.json")
        original = deepcopy(doc)
        vectors = Path(__file__).with_name("vectors")
        doc["singing"]["directions"] = load(vectors / "curve-directions.json")
        expected = load(vectors / "curve.expected.json")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            def build(draft, name):
                (root/"source").write_bytes(encoded_result(draft))
                package.pack_authoring(root/"source", EX/"authoring.musicxml",root/name, ID)
                return package.read_score(root/name)
            a, b = build(original,"a"), build(doc,"b")
            from vocal_digest import digest, canonical
            for key in ("vocal-lines.json", "directions.json", "practice-guide.json"):
                self.assertEqual(canonical(b.expanded_files[key]), canonical(encoded_result(expected[key])))
                self.assertEqual(digest(b.expanded_files[key]), expected["sha256"][key])
            self.assertEqual(a.vocal_lines_sha256,b.vocal_lines_sha256)
            with self.assertRaisesRegex(ValueError,"Changed score input"):
                package._upgrade_pair(a,b)
            for key in ("directions.json","vocal-lines.json"):
                (root/key).write_bytes(b.expanded_files[key])
            package.pack(root/"vocal-lines.json",root/"c",ID,"Example",[],directions=root/"directions.json")
            c = package.read_score(root/"c")
            for item in (b,c):
                d = parse(item.expanded_files["directions.json"])
                s = parse(item.expanded_files["vocal-lines.json"])
                clock = PerformanceClock(s,d)
                lane = RouteDynamics(d,s).at("high",0)
                self.assertAlmostEqual(lane.progress(clock.end/2),.2428892982,places=8)
                self.assertAlmostEqual(clock.seconds(clock.end/2),clock.base.seconds(clock.end/4))
                self.assertEqual(lane.target,"f")
        doc["format"] = "thaulian.authoring/v0.6"
        with self.assertRaises(ValidationError):
            authoring.check(doc)

    def test_independent_stretches(self):
        self.data["tempos"][0].pop("transition")
        self.data["stretches"] = [dict(at=t,kind="fermata",basis="score",spans=[[1,2]]) for t in (0,2)]
        c = PerformanceClock(self.lines,self.data)
        self.assertEqual(c.seconds(3),1.25)

    def test_progress_and_sustained_note(self):
        change = dict(at=0,until=8,routes=["solo"],change="louder",basis="score",curve=dict(target="f"))
        levels = dict(p=0, f=8, mf=5)
        rows = [dict(at=0,level="p",routes=["solo"],basis="score"), change]
        self.data["dynamics"] = rows
        def lanes():
            return RouteDynamics(self.data,self.lines)
        with self.assertRaisesRegex(ValueError,"Unspecified"):
            lanes().sample("solo",1,4,levels)
        for mode, value in [(True,4),(False,1)]:
            change["curve"]["subNoteDynamics"] = mode
            self.assertEqual(lanes().sample("solo",1,4,levels),value)
        rows.append(dict(at=4,level="mf",routes=["solo"],basis="score"))
        self.assertEqual(lanes().at("solo",4).progress(4),.5)
        with self.assertRaisesRegex(ValueError,"Interior level"):
            lanes().sample("solo",0,4,levels)

    def test_explicit_policy_across_boundaries(self):
        level = dict(at=0, level="p", routes=["solo"], basis="score")
        curve = dict(target="f", subNoteDynamics=True)
        change = dict(at=2, until=8, routes=["solo"], change="louder", basis="score", curve=curve)
        self.data["dynamics"] = [level, change]
        levels = dict(p=0, f=6)
        lanes = RouteDynamics(self.data, self.lines)
        self.assertEqual(lanes.sample("solo", 0, 5, levels, sustain=False), 3)
        curve["subNoteDynamics"] = False
        change["until"] = 5
        del curve["target"]
        self.data["dynamics"].append(dict(level, at=5, level="f"))
        lanes = RouteDynamics(self.data, self.lines)
        self.assertEqual(lanes.sample("solo", 3, 6, levels, sustain=True), 2)

    def test_dictionary_code_points(self):
        from authoring_score import align
        self.assertEqual(align("𠮷e\u0301",{"𠮷":"あ","e\u0301":"いう"}),"あいう")
        with self.assertRaises(ValueError):
            align("é",{"e\u0301":"ab"})

"""Cross-field examples for route trees and tracks. Each fault passes shape validation."""
from copy import deepcopy
from pathlib import Path
import unittest

from check_practice import PRACTICE, SONG, require
from practice_relations import check_relations
from validate import load
from rule_coverage import monitor


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def verify(view, tracks=None):
    if tracks is None:
        PRACTICE.validate(view)
    else:
        SONG.validate(dict(id="sample", title="Mix", languages=[], tracks=tracks, practice=view))
    check_relations(view, tracks, require)


verify, load_tests = monitor(verify, "practice_relations.py")


class Assignments(unittest.TestCase):
    def setUp(self):
        self.view = load(EXAMPLES / "echo-practice.json")
        self.base, self.solo = self.view["routes"]
        self.duty = dict(id="solo", label="Solo")
        for route, duty in ((self.base, None), (self.solo, self.duty)):
            route["assignment"] = dict(base=[dict(id="a", label="A")], duty=duty)
            for row in route["phrases"]:
                row["performer"] = route["label"]
        self.view["abbreviations"] = {"Pair": ["lead", "response"]}
        verify(self.view)

    def test_presence(self):
        del self.solo["assignment"]
        with self.assertRaisesRegex(ValueError, "P13a /routes/1/assignment"):
            verify(self.view)
        del self.base["assignment"]
        verify(self.view)

    def test_performers(self):
        del self.base["phrases"][0]["performer"]
        with self.assertRaisesRegex(ValueError, "P13b /routes/0/phrases/0/performer"):
            verify(self.view)
        view = load(EXAMPLES / "route-options.json")["practice"]
        route = view["routes"][0]
        route["assignment"] = self.base["assignment"]
        for option in route["choices"][0]["options"]:
            option["phrases"][0]["performer"] = "Echo"
        verify(view)
        del option["phrases"][0]["performer"]
        with self.assertRaisesRegex(ValueError, "P13b /routes/0/choices/0/options/1/phrases/0"):
            verify(view)

    def test_names_and_titles(self):
        self.solo["assignment"]["base"][0]["label"] = "B"
        with self.assertRaisesRegex(ValueError, "P13c /routes/1/assignment/base/0"):
            verify(self.view)
        self.solo["assignment"]["base"][0]["label"] = "A"
        self.solo["assignment"]["dutyLabel"] = "Task"
        with self.assertRaisesRegex(ValueError, "P13d /routes/1/assignment/dutyLabel"):
            verify(self.view)
        self.base["assignment"]["dutyLabel"] = "Task"
        verify(self.view)

    def test_parent_scoped_base_and_global_duty(self):
        others = deepcopy(self.view["routes"])
        for route in self.view["routes"]:
            route["assignment"]["base"].insert(0, dict(id="x", label="X"))
        for route in others:
            route["id"] += "-y"
            route["assignment"]["base"][0]["label"] = "Other A"
            route["assignment"]["base"].insert(0, dict(id="y", label="Y"))
        self.view["routes"].extend(others)
        verify(self.view)
        others[1]["assignment"]["duty"]["label"] = "Other solo"
        with self.assertRaisesRegex(ValueError, "P13e /routes/3/assignment/duty/label"):
            verify(self.view)

    def test_leaf_and_base(self):
        self.solo["assignment"]["duty"] = None
        with self.assertRaisesRegex(ValueError, "P13f /routes/1/assignment"):
            verify(self.view)
        self.solo["assignment"]["base"].append(dict(id="b", label="B"))
        with self.assertRaisesRegex(ValueError, "P13h /routes/1/assignment/base"):
            verify(self.view)
        self.solo["assignment"]["base"] = [dict(id="b", label="B")]
        verify(self.view)
        self.solo["assignment"]["duty"] = self.duty
        with self.assertRaisesRegex(ValueError, "P13g /routes/1/assignment/base"):
            verify(self.view)

    def test_abbreviations(self):
        names = self.view["abbreviations"]
        names[self.base["label"]] = names.pop("Pair")
        with self.assertRaisesRegex(ValueError, "P13i /abbreviations/"):
            verify(self.view)
        names["Pair"] = names.pop(self.base["label"])
        names["Both"] = list(reversed(names["Pair"]))
        with self.assertRaisesRegex(ValueError, "P13j /abbreviations/Both"):
            verify(self.view)


class Tracks(unittest.TestCase):
    def setUp(self):
        song = load(EXAMPLES / "route-options.json")
        self.view = song["practice"]
        self.tracks = song["tracks"]
        self.track = self.tracks[0]
        self.choice = self.view["routes"][0]["choices"][0]
        verify(self.view, self.tracks)

    def test_choice_ids(self):
        self.view["routes"].append(dict(id="second", label="Other", phrases=[], choices=[self.choice]))
        with self.assertRaisesRegex(ValueError, "P14a /routes/1/choices/0/id"):
            verify(self.view)

    def test_versions(self):
        for style in (None, self.track["singerStyle"]):
            tracks = deepcopy(self.tracks)
            if style is None:
                del tracks[1]["singerStyle"]
            else:
                tracks[1]["singerStyle"] = style
            for ordered in (tracks, tracks[::-1]):
                with self.assertRaisesRegex(ValueError, "P14b /tracks/1/singerStyle"):
                    verify(self.view, ordered)

    def test_disjoint_audiences(self):
        view = load(EXAMPLES / "echo-practice.json")
        a = dict(id="north", label="A", url="a.opus", part="lead", singer="demo")
        b = dict(a, id="south", part="response")
        verify(view, [a, b])
        del b["part"]
        with self.assertRaisesRegex(ValueError, "P14b /tracks/1"):
            verify(view, [a, b])

    def test_one_tone_track_per_route(self):
        view = load(EXAMPLES / "echo-practice.json")
        sung = dict(id="voice", label="V", url="v.opus")
        a = dict(id="north", label="A", url="a.opus", part="lead", sound="tone")
        b = dict(a, id="south", part="response")
        verify(view, [sung, a, b])
        shared = dict(id="all", label="All", url="all.opus", sound="tone")
        lanes = dict(shared, channels=[["lead"], ["response"]], probe=dict(url="p.opus", hz=[500, 900]))
        for extra in (dict(b, part="lead"), shared, lanes):
            with self.subTest(extra=extra), self.assertRaisesRegex(ValueError, "P14m /tracks/2/sound"):
                verify(view, [sung, a, extra])

    def test_instrument_track_is_not_a_tone_track(self):
        view = load(EXAMPLES / "echo-practice.json")
        view["accompaniment"] = [dict(id="piano", label="Piano")]
        track = dict(id="piano", label="Piano", url="p.opus")
        verify(view, [track])
        with self.assertRaisesRegex(ValueError, "P14n /tracks/0/sound"):
            verify(view, [dict(track, sound="tone")])

    def test_fallback_speeds(self):
        view = load(EXAMPLES / "metronome-practice.json")
        backup = dict(url="pair.opus")
        track = dict(id="mix", label="Mix", url="mix.opus", slow={"0.5": "slow.opus"},
                     channels=[["line"], None], probe=dict(url="p.opus", hz=[500, 900]),
                     fallback={"line": backup})
        with self.assertRaisesRegex(ValueError, "P14c /tracks/0/fallback/line/slow"):
            verify(view, [track])
        backup["slow"] = {"0.5": "slow-pair.opus"}
        verify(view, [track])

    def test_choice_channels(self):
        for rule, key, mapping in [
            ("P14d", "unknown", {"early": [0], "late": [1]}),
            ("P14e", "entry", {"early": [0], "other": [1]}),
            ("P14f", "entry", {"early": [0], "late": []}),
            ("P14g", "entry", {"early": [0], "late": [3]}),
            ("P14h", "entry", {"early": [0], "late": [0]}),
            ("P14i", "entry", {"early": [0], "late": [2]}),
        ]:
            self.track["choiceChannels"] = {key: mapping}
            with self.subTest(rule=rule), self.assertRaisesRegex(ValueError, rule + " /tracks/0/choiceChannels/"):
                verify(self.view, self.tracks)
        self.choice["options"][1]["phrases"] = []
        self.track["choiceChannels"]["entry"]["late"] = []
        verify(self.view, self.tracks)

    def test_instruments(self):
        self.tracks.append(dict(id="room", label="Room", url="room.wav"))
        with self.assertRaisesRegex(ValueError, "P14k /accompaniment/0/id"):
            verify(self.view, self.tracks)
        self.tracks.append(dict(id="piano", label="Piano", url="piano.wav"))
        verify(self.view, self.tracks)
        self.view["accompaniment"][0]["id"] = self.view["routes"][0]["id"]
        with self.assertRaisesRegex(ValueError, "P14j /accompaniment/0/id"):
            verify(self.view, self.tracks)

    def test_interlude_requires_declared_instrument(self):
        view = load(EXAMPLES / "two-parts.json")["practice"]
        instruments = view.pop("instruments")
        verify(view)  # A separately controlled instrument suffices.
        view["accompaniment"] = []
        with self.assertRaisesRegex(ValueError, "^P14l /interludes"):
            verify(view)
        view["instruments"] = instruments
        verify(view)  # An instrument in the mix also suffices.

    def test_instrument_shapes(self):
        view = load(EXAMPLES / "two-parts.json")["practice"]
        PRACTICE.validate(dict(view, accompaniment=[dict(id="keys", label="Keys")]))
        for bad in (dict(view, instruments=[]),
                    dict(view, instruments=[dict(label="Keys")]),
                    dict(view, instruments=[dict(kind="piano")]),
                    dict(view, instruments=[dict(id="keys", kind="piano", label="Keys")]),
                    dict(view, accompaniment=[dict(label="Keys")]),
                    dict(view, accompaniment=[dict(id="keys")]),
                    dict(view, interludes=[dict(view["interludes"][0], kinds=[])])):
            self.assertFalse(PRACTICE.is_valid(bad))
        view["accompaniment"] *= 2
        with self.assertRaisesRegex(ValueError, "^P14j /accompaniment/1/id"):
            verify(view)

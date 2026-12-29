"""Exercise the format contracts using only fictional data."""
from copy import deepcopy
from pathlib import Path
import unittest

from jsonschema import ValidationError

import check_authoring
from rule_coverage import monitor
from check_practice import check
from validate import load

check, load_tests = monitor(check, "check_practice.py")
EX = Path(__file__).resolve().parents[1] / "examples"


class Authoring(unittest.TestCase):
    def test_authoring_identifiers(self):
        self.assertEqual(set(check_authoring.FORMATS), {
            "thaulian.song/v0", "thaulian.route-names/v0",
            "thaulian.route-defaults/v0", "thaulian.routes/v0.1", "thaulian.routes/v0",
        })
        for unknown in ("song/0", "routes/0", "route-defaults/0",
                        "thaulian.routes/draft", "thaulian.ensemble/draft"):
            with self.subTest(format=unknown), self.assertRaisesRegex(ValueError, "^A0 "):
                check_authoring.check(dict(format=unknown))

    def test_route_names(self):
        names = dict(format="thaulian.route-names/v0", routes=[dict(id="a", label="A"), dict(id="b", label="B")],
                     abbreviations={"both": ["a", "b"]})
        check_authoring.check(names)
        for bad in (dict(names, routes=[names["routes"][0], dict(id="a", label="B")]),
                    dict(names, abbreviations={"both": ["a", "c"]}),
                    dict(names, abbreviations={"both": ["a","b"], "again": ["b","a"]}),
                    dict(names, abbreviations={"A": ["a", "b"]})):
            with self.assertRaisesRegex(ValueError, "A1"):
                check_authoring.check(bad)

    def test_authoring_formats(self):
        for data in (load(EX / "route-defaults.json"), dict(format="thaulian.song/v0", title="Demo", languages=[])):
            check_authoring.check(data)
            with self.assertRaises(ValidationError):
                check_authoring.check(dict(data, extra=True))
        with self.assertRaisesRegex(ValueError, "A0"):
            check_authoring.check({})

    def test_alternative_blocks(self):
        score = load(EX / "choices.json")
        check_authoring.check(score)
        fixed, choice, _ = score["routes"]["lead"]
        for bad in (dict(fixed, ticks=0), dict(fixed, id="other"),
                    dict(choice, options={"one": choice["options"]["rest"]}),
                    dict(choice, line=fixed["line"])):
            with self.subTest(block=bad), self.assertRaises(ValidationError):
                check_authoring.check(dict(score, routes={"demo": [bad]}))
        choice["default"] = "missing"
        with self.assertRaises(ValueError):
            check_authoring.check(score)


class Practice(unittest.TestCase):
    def setUp(self):
        self.view = load(EX / "echo-practice.json")
        self.route = self.view["routes"][0]
        first, last = self.route["phrases"]
        self.word = first["words"][0]
        self.word.update(reading="O", syllables=[dict(text="O", notes=2)],
                         written=[dict(text="Oh", syllables=1)])
        self.child = dict(id="a", leadIn={"1": None}, children=[], answer=[first["id"]], cue=None)
        self.tail = dict(id="b", leadIn={"1": [7, 9]}, children=[], answer=[last["id"]],
                         voicesUntil={"1": 8}, cue=first["id"])
        self.parent = dict(self.child, id="both", children=["a", "b"],
                           answer=[first["id"], last["id"]])
        self.deck = dict(route=self.route["id"], picks={}, questions=[self.parent, self.child, self.tail])
        self.view["recall"] = [self.deck]
        check(self.view, fragment=True)

    def rejected(self, rule, target, key, *values):
        for value in values:
            old = target[key]
            if value is None:
                del target[key]
            else:
                target[key] = value
            with self.subTest(field=key, value=value), self.assertRaisesRegex(ValueError, "^" + rule + " "):
                check(self.view, fragment=True)
            target[key] = old

    def test_word(self):
        self.rejected("P0", self.word, "syllables", None)
        self.rejected("P0", self.word, "written", None, [])
        self.rejected("P0", self.word, "reading", None)
        self.rejected("P0", self.word, "vocalise", None)
        for field, count in (("written", "syllables"), ("syllables", "notes")):
            item = self.word[field][0]
            self.rejected("P0", item, count, None, 0, -1, True)
            self.rejected("P3b", item, count, 3)
            self.rejected("P3b", item, "text", "wrong")

    def test_location_and_clock(self):
        self.rejected("P1", self.route, "phrases", self.route["phrases"] * 2)
        self.rejected("P2a", self.word, "notes", [{"1": [0.2, 1], "0.5": [0.4, 2]}, self.word["notes"][1]])
        self.rejected("P2b", self.word["notes"][0], "1", [1, 1], [2, 1], [0, 10**350])
        self.rejected("P4a", self.route["phrases"][1], "at", "1-99-v1", "1-1-v1")
        self.rejected("P4b", self.route["phrases"][1]["times"], "1", [4, 6])

    def test_questions(self):
        self.rejected("P0", self.tail, "cue", None)
        self.rejected("P0", self.child, "answer", [])
        self.rejected("P1", self.tail, "id", "a")
        self.rejected("P5e", self.deck, "route", "absent")
        self.rejected("P5c", self.deck, "picks", {"absent": "one"})
        self.rejected("P6b", self.parent, "children", ["absent"])
        self.rejected("P6c", self.parent, "children", ["b", "a"])
        self.rejected("P6d", self.child, "children", ["a"])
        self.rejected("P6a", self.tail, "cue", "absent")
        self.rejected("P7a", self.tail, "voicesUntil", {"0.5": 8})
        self.rejected("P7d", self.tail, "cue", self.tail["answer"][0])
        self.rejected("P7b", self.tail["leadIn"], "1", [7, 8.5])
        self.rejected("P7c", self.tail["voicesUntil"], "1", 6, 9)
        self.deck["responses"] = {"1": [[6, 7], [7, 8]]}
        with self.assertRaisesRegex(ValueError, "^P7e "):
            check(self.view, fragment=True)

    def test_responses(self):
        self.deck["responses"] = {"1": [[3, 6]]}
        self.rejected("P7f", self.deck["responses"], "1", [[3, 6]])
        self.rejected("P7e", self.deck["responses"], "1", [[3, 10**350]])
        first = self.route["phrases"][0]
        first["words"].pop()
        first["times"]["1"][1] = 2
        check(self.view, fragment=True)
        self.rejected("P7g", self.deck["responses"], "1", [[3, 5]], [[3, 7]])

    def test_choices(self):
        song = load(EX / "route-options.json")
        check(song)
        bad = deepcopy(song)
        bad["practice"]["routes"][0]["defaultFor"][0]["picks"]["entry"] = "absent"
        with self.assertRaisesRegex(ValueError, "^P5d "):
            check(bad)
        choice = song["practice"]["routes"][0]["choices"][0]
        for field, value, rule in (("options", choice["options"][:1], "P0"),
                                   ("default", "absent", "P5f"), ("measure", None, "P0")):
            bad = deepcopy(song)
            block = bad["practice"]["routes"][0]["choices"][0]
            if value is None:
                del block[field]
            else:
                block[field] = value
            with self.assertRaisesRegex(ValueError, "^" + rule + " "):
                check(bad)


class References(unittest.TestCase):
    """Two clocks, two routes, a shared phrase and an independent count-in."""
    def setUp(self):
        view = load(EX / "echo-practice.json")
        self.song = dict(id="sample", title="Example", languages=["en"], practice=view,
                         tracks=[dict(id="demo", label="Mix", url="main.opus",
                                      slow={"0.5": "slow.opus"}, channels=[["lead"], ["response"], []],
                                      probe=dict(url="tones.opus", hz=[500, 900, 1300]))])
        self.view = view
        self.lead, self.response = view["routes"]
        self.last = self.lead["phrases"][-1]
        self.last.update(together=["response"], onset={"1": 8, "0.5": 16},
                         countIn={"1": [7, 8], "0.5": [14, 16]}, downbeats=[0])
        self.response["phrases"][-1]["together"] = ["lead"]
        view["rates"].append(0.5)
        for point in view["locations"].values():
            point["0.5"] = 2 * point["1"]
        for route in view["routes"]:
            for row in route["phrases"]:
                for span in [row["times"], *(n for w in row["words"] for n in w["notes"])]:
                    span["0.5"] = [2*t for t in span["1"]]
        view["abbreviations"] = {"Both": ["lead", "response"]}
        view["beats"] = {"1": [[0, 2], [1, 0]], "0.5": [[0, 2], [2, 0]]}
        view["metronome"] = [
            dict(route="lead", picks={}, beats={"1": [[1, 0]], "0.5": [[2, 0]]}),
            dict(route="response", picks={}, beats={"1": [[4, 0]], "0.5": [[8, 0]]})]
        check(self.song)

    def invalid(self, rule, target, key, value):
        old = target.get(key)
        with self.subTest(rule=rule, key=key):
            try:
                target[key] = value
                with self.assertRaisesRegex(ValueError, "^" + rule + " "):
                    check(self.song)
            finally:
                if old is None:
                    del target[key]
                else:
                    target[key] = old

    def test_ambiguous_time_cluster(self):
        intro = self.lead["phrases"][0]
        intro["times"]["1"][0] = 0.9e-6
        self.invalid("P11e", intro["words"][0]["notes"][0], "1", [1.8e-6, 1])

    def test_counts(self):
        self.invalid("P10a", self.last["onset"], "1", 9)
        self.invalid("P10b", self.last["countIn"], "1", [7])
        self.invalid("P10c", self.last["countIn"], "1", [8, 10])
        self.invalid("P10d", self.last, "downbeats", [2])
        beats = self.view["beats"]
        self.invalid("P8a", self.view, "beats", {"1": beats["1"]})
        self.invalid("P8b", beats, "1", [[0, 2]])
        self.invalid("P8c", beats, "1", [[2, 2], [1, 0]])
        self.invalid("P5b", self.view["metronome"][0], "route", "missing")
        self.invalid("P5a", self.view, "metronome", self.view["metronome"] * 2)
        deck = dict(route="lead", picks={}, questions=[])
        self.invalid("P5a", self.view, "recall", [deck, deck])

    def test_tracks_and_sources(self):
        track = self.song["tracks"][0]
        self.invalid("P1", self.song, "tracks", [track, track])
        self.invalid("P9a", track, "slow", {"0.75": "other.opus"})
        self.invalid("P9b", self.song, "tracks", [dict(id="x", label="X", url="x", part="missing")])
        self.invalid("P9c", track, "channels", [["lead"], ["response", "absent"], []])
        self.invalid("P9d", track["probe"], "hz", [500, 900])
        self.invalid("P9e", track["probe"], "hz", [500, 650, 900])
        self.invalid("P9f", track, "fallback", {"lead": {"url": "lead.opus"}})
        self.invalid("P9g", self.song, "sources", [{"of":"score", "from":[{"name":"x", "score":"absent"}]}])

    def test_references(self):
        self.invalid("P12a", self.last, "together", ["absent"])
        self.invalid("P12b", self.last, "together", [])
        self.invalid("P12c", self.view["abbreviations"], "Both", ["lead", "absent"])
        self.invalid("P12d", self.song, "languages", ["fr"])
        self.invalid("P0", self.last["words"][0], "lang", "two tags")

    def test_positions(self):
        locations = self.view["locations"]
        self.invalid("P11a", locations[self.last["at"]], "1", 99)
        self.invalid("P11b", self.last["words"][0]["notes"][-1], "1", [20, 21])
        self.invalid("P11c", self.lead["phrases"][0]["words"][0]["notes"][1], "1", [0.8, 2])
        self.invalid("P11d", locations, "1-5-v1", {"1": 11, "0.5": 22})
        self.invalid("P11f", locations[self.last["at"]], "0.5", 17.9)
        self.invalid("P11f", locations, self.last["at"], {"1": 8, "0.5": 1})

    def test_sequence_rules(self):
        other = self.response["phrases"][-1]
        self.invalid("P15b", other, "id", "different")
        self.invalid("P15c", other, "joinAfter", 1)
        self.invalid("P15d", self.last["words"][0], "groupStart", True)
        self.invalid("P15g", self.last["countIn"], "1", [4, 8])
        self.invalid("P15j", self.last, "times", {"1": [9, 10.5], "0.5": [18, 21]})
        self.invalid("P15i", self.lead["phrases"][0], "cycle", 2)
        self.last["cue"] = "combined"
        other["cue"] = "combined"
        check(self.song)
        self.invalid("P15h", other, "joinAfter", 1)

    def test_metronome_windows_and_rests(self):
        rests = {"1": [[1, 2], [2, 4]], "0.5": [[2, 4], [4, 8]]}
        self.view["unaccompanied"] = rests
        check(self.song)
        self.invalid("P16a", self.view, "unaccompanied", {"1": []})
        self.invalid("P16b", rests, "1", [[1, 3], [2, 4]])
        clicks = self.view["metronome"]
        self.invalid("P16c", self.view, "metronome", clicks[:1])
        self.invalid("P16d", clicks[0], "beats", {"1": [[7, 0]], "0.5": [[14, 0]]})

    def test_notice_matches_one_head_in_this_word_and_never_a_playback_time(self):
        word = self.lead["phrases"][0]["words"][0]
        mark = dict(at=19, mark="tenuto", effect="fullValue")
        self.invalid("P0", word, "markNotices", [mark])
        head = dict(ticks=2, marks=[dict(other="tenuto"), dict(other="turn")])
        word.update(pitches=[64, 69], rhythm=dict(ticksPerQuarter=3,
                    notes=[dict(at=16, heads=[dict(ticks=3), head]), dict(at=21, ticks=3)]))
        word["markNotices"] = [mark, dict(at=19, mark="turn", effect="plain")]
        check(self.song)
        for extra in (dict(at=16), dict(at=3), dict(at=21), dict(mark="unwritten")):
            self.invalid("P3f", word, "markNotices", [dict(mark, effect="plain", **extra)])
        self.invalid("P3f", word, "markNotices", [mark, dict(mark, effect="plain")])
        self.invalid("P3f", head, "marks", [*head["marks"], "staccato"])
        for invalid in ([], [dict(mark, question="editor only")], [dict(mark, mark="turn")],
                        [dict(mark, effect="guess")], [dict(mark, at=True)], [dict(mark, mark=" ")]):
            self.invalid("P0", word, "markNotices", invalid)
        self.invalid("P0", self.view, "format", "thaulian.practice/v0")
        head["marks"] = ["scoop", "staccato", "scoop"]
        notice = dict(at=19, mark="scoop", effect="plain", occurrence=2)
        word["markNotices"] = [notice]
        check(self.song)
        self.invalid("P3f", word, "markNotices", [notice, notice])
        self.invalid("P3f", word, "markNotices", [dict(notice, occurrence=3)])
        head["marks"] = ["scoop", dict(other="scoop")]
        self.invalid("P3f", word, "markNotices", [dict(at=19, mark="scoop", effect="plain")])

    def test_rhythm(self):
        word = self.lead["phrases"][0]["words"][0]
        word.update(pitches=[64, 69], rhythm=dict(ticksPerQuarter=2,
                    notes=[dict(at=0, ticks=2), dict(at=2, ticks=2)]))
        check(self.song)
        self.invalid("P3a", word, "pitches", [64])
        self.invalid("P3c", word["rhythm"]["notes"][1], "at", 1)
        self.invalid("P3d", word["rhythm"]["notes"][1], "fall", {"cents": 6901})
        self.invalid("P3e", word["rhythm"]["notes"][0], "fall", {"ticks": 2})
        word["rhythm"]["notes"][0] = dict(at=0, heads=[dict(ticks=1), dict(ticks=1)], fall={})
        check(self.song)
        self.invalid("P3c", word["rhythm"]["notes"][1], "at", 1)

    def test_alternatives(self):
        song = load(EX / "route-options.json")
        route = song["practice"]["routes"][0]
        choice = route["choices"][0]
        route["choices"].append(dict(choice, id="other"))
        with self.assertRaisesRegex(ValueError, "P15a"):
            check(song)
        route["choices"].pop()
        row = deepcopy(choice["options"][0]["phrases"][0])
        route["phrases"].append(row)
        with self.assertRaisesRegex(ValueError, "P15e"):
            check(song)
        row.update(id="other", at="1-1-v2")
        song["practice"]["locations"][row["at"]] = {"1": 0.1}
        with self.assertRaisesRegex(ValueError, "P15f"):
            check(song)


class AdditionalExamples(unittest.TestCase):
    def test_locator_roles_and_rounds(self):
        for at, error in (("1-1-i1", "P11g"), ("2-1-v1", "P11i"), ("1-1-v0", "P0")):
            view = load(EX / "echo-practice.json")
            view["routes"][0]["phrases"][0]["at"] = at
            view["locations"][at] = view["locations"].pop("1-1-v1")
            with self.assertRaisesRegex(ValueError, error):
                check(view, fragment=True)
        view = load(EX / "echo-practice.json")
        view["locations"]["1-1-v2"]["1"] = 0
        with self.assertRaisesRegex(ValueError, "P11h"):
            check(view, fragment=True)

    def test_singing_groups(self):
        song = load(EX / "route-options.json")
        view = song["practice"]
        route = view["routes"][0]
        early, late = route["choices"][0]["options"]
        other = deepcopy(early["phrases"][0])
        view["routes"].append(dict(id="second", label="Second", phrases=[other]))
        other["together"] = ["echo"]
        early["phrases"][0]["together"] = ["second"]
        with self.assertRaisesRegex(ValueError, "P12e"):
            check(song)
        late["phrases"][0]["together"] = ["second"]
        with self.assertRaisesRegex(ValueError, "P12f"):
            check(song)

"""Check the practice examples and editor rules for individual fields."""
import json
from pathlib import Path
import unittest

from jsonschema import Draft202012Validator


class TrackSchema(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        schema = json.loads((Path(__file__).resolve().parents[1] / "schemas" / "practice.schema.json").read_bytes())
        Draft202012Validator.check_schema(schema)
        cls.shape = Draft202012Validator(schema).evolve(schema=schema["$defs"]["track"])

    def setUp(self):
        self.plain = dict(id="sample", label="Demo", url="audio/voice.m4a")
        self.pair = dict(self.plain, part="north", mix="pair")
        self.lanes = dict(self.plain, channels=[["north"], ["north"], [], None],
                          probe=dict(url="channels.m4a", hz=[300, 600, 900, 8000]))
        self.switch = {"entry": {"lead": [0], "wait": []}, "ending": {"high": [0], "low": [1]}}

    def refused(self, *tracks):
        for track in tracks:
            with self.subTest(track=track):
                self.assertFalse(self.shape.is_valid(track))

    def test_part_is_not_an_instruction_to_mix(self):
        for track in (self.plain, dict(self.plain, part="north"), self.pair):
            self.shape.validate(track)
        self.refused(dict(self.plain, mix="pair"), dict(self.pair, mix="solo"),
                     dict(self.pair, split=True), dict(self.pair, choiceChannels=self.switch),
                     dict(self.lanes, **self.pair), dict(self.lanes, part="north"))

    def test_tone_has_no_singer(self):
        for track in (self.plain, self.pair, self.lanes):
            self.shape.validate(dict(track, sound="tone"))
        self.refused(dict(self.plain, sound="voice"), dict(self.plain, sound=None))
        for field in ("singer", "singerLabel", "singerIcon", "singerStyle", "singerStyleLabel"):
            self.shape.validate(dict(self.plain, **{field: "demo"}))
            self.refused(dict(self.plain, sound="tone", **{field: "demo"}))

    def test_cues_need_a_calibrated_multichannel_recording(self):
        self.shape.validate(self.lanes)
        self.shape.validate(dict(self.lanes, choiceChannels=self.switch))
        self.refused(dict(self.plain, choiceChannels=self.switch),
                     dict(self.plain, fallback={"north": {"url": "fallback.mp3"}}),
                     dict(self.plain, channels=[["north"], []]),
                     dict(self.plain, probe=self.lanes["probe"]),
                     dict(self.lanes, choiceChannels={"verse": {"one": [0, 0], "two": []}}),
                     dict(self.lanes, choiceChannels={"verse": {"one": [-1], "two": []}}),
                     dict(self.lanes, choiceChannels={"verse": {"one": [], "two": []}}))

    def test_channel_and_tone_bounds(self):
        for n in (2, 32):
            self.shape.validate(dict(self.lanes, channels=[["north"]] * n,
                                     probe=dict(url="tones", hz=[300 + 200*i for i in range(n)])))
        self.refused(dict(self.lanes, channels=[["north"]]),
                     dict(self.lanes, channels=[["north"]] * 33),
                     dict(self.lanes, channels=[["north", "north"], []]),
                     dict(self.lanes, channels=[None, []]),
                     dict(self.lanes, probe=dict(url="tones", hz=[299, 900, 1800, 3600])),
                     dict(self.lanes, probe=dict(url="tones", hz=[400, 900, 1800, 8001])))


class PracticeSchema(unittest.TestCase):
    def test_original_rate_is_exactly_one(self):
        from check_practice import check
        from validate import load, parse
        data = load(Path(__file__).resolve().parents[1] / "examples" / "first-song.json")
        rates = data.get("practice", data)["rates"]
        index = rates.index(1)
        rates[index] = parse(b"1.00e0")
        check(data)
        rates[index] = parse(b"1.0000000000000001")
        with self.assertRaisesRegex(ValueError, r"^P0 .*rates"):
            check(data)

    def test_practice_examples(self):
        root = Path(__file__).resolve().parents[1]
        schema = json.loads((root / "schemas" / "practice.schema.json").read_bytes())
        song = Draft202012Validator(schema)
        practice = song.evolve(schema=schema["properties"]["practice"])
        for name, validator in (("route-options.json", song),
                                ("metronome-practice.json", practice)):
            with self.subTest(example=name):
                validator.validate(json.loads((root / "examples" / name).read_bytes()))

    def test_score_and_playback_are_distinct_and_both_written_fields_travel_together(self):
        schema = json.loads((Path(__file__).resolve().parents[1] / "schemas" / "practice.schema.json").read_bytes())
        validate = Draft202012Validator(schema).evolve(schema=schema["$defs"]["word"])
        old = dict(text="la", lang="it", vocalise=False, syllables=[dict(text="la", notes=1)], notes=[{"1": [0, 1]}])
        note = dict(at=0, ticks=12)
        rhythm = dict(ticksPerQuarter=8, notes=[note])
        word = dict(old, pitches=[0], rhythm=rhythm)
        validate.validate(old)
        validate.validate(word)
        for n in (dict(note, fall={}), dict(note, fall=dict(ticks=2, cents=135))):
            validate.validate(dict(word, pitches=[127], rhythm=dict(rhythm, notes=[n])))
        invalid = [dict(old, pitches=[60]), dict(old, rhythm=rhythm),
                   dict(word, rhythm=dict(rhythm, ticksPerQuarter=0)), dict(word, rhythm=dict(rhythm, notes=[]))]
        invalid += [dict(word, pitches=p) for p in ([], [-1], [128], [70.5], [True])]
        invalid += [dict(word, rhythm=dict(rhythm, notes=[n])) for n in (
            dict(note, ticks=0), dict(note, at=-1), dict(note, fallTicks=0),
            dict(note, fall=dict(ticks=0)), dict(note, fall=dict(cents=0)), dict(note, pitch=60))]
        for item in invalid:
            with self.subTest(word=item):
                self.assertFalse(validate.is_valid(item))

    def test_only_a_single_pitched_japanese_lyric_can_permit_an_unvoiced_note(self):
        schema = json.loads((Path(__file__).resolve().parents[1] / "schemas" / "practice.schema.json").read_bytes())
        validate = Draft202012Validator(schema).evolve(schema=schema["$defs"]["word"])
        unit = dict(text="q", notes=1, pitchOptional=True)
        prior = dict(text="q", lang="ja", notes=[{"1": [1, 2]}], vocalise=False)
        word = dict(prior, pitches=[66], syllables=[unit],
                    rhythm=dict(ticksPerQuarter=4, notes=[dict(at=4, ticks=4)]))
        validate.validate(word)
        validate.validate(dict(prior, syllables=[dict(text="q", notes=1)]))
        for wrong in (dict(word, lang="en"), dict(word, vocalise=True),
                      dict(prior, syllables=[unit]), dict(word, syllables=[dict(unit, notes=2)]),
                      dict(word, syllables=[dict(text="q", pitchOptional=True)]),
                      *(dict(word, syllables=[dict(unit, pitchOptional=v)]) for v in (False, 1, "true"))):
            with self.subTest(wrong=wrong):
                self.assertFalse(validate.is_valid(wrong))

    def test_optional_extension_is_boolean(self):
        schema = json.loads((Path(__file__).resolve().parents[1] / "schemas" / "practice.schema.json").read_bytes())
        validate = Draft202012Validator(schema).evolve(schema=schema["$defs"]["word"])
        word = {"text": "la", "lang": "it", "vocalise": False, "syllables": [{"text":"la","notes":1}], "notes": [{"1": [0, 1]}]}
        validate.validate(word)
        for flag in (True, False):
            validate.validate(dict(word, extend=flag))
        for flag in (0, 1, "false", None, [], {}):
            with self.subTest(flag=flag):
                self.assertFalse(validate.is_valid(dict(word, extend=flag)))

    def test_phrase_has_at_most_one_complete_entry_cue(self):
        schema = json.loads((Path(__file__).resolve().parents[1] / "schemas" / "practice.schema.json").read_bytes())
        validate = Draft202012Validator(schema).evolve(schema=schema["$defs"]["phrase"])
        phrase = dict(id="sing", at="1-1-v1", section=None, cycle=None, measure=1,
                      times={"1": [1, 2]}, words=[dict(text="la", lang="it", vocalise=False, syllables=[dict(text="la", notes=1)], notes=[{"1": [1, 2]}])])
        count = {"1": [0.5]}
        for cue in ({}, dict(watchConductor=True), dict(countIn=count, downbeats=[]),
                    dict(countIn=count, downbeats=[0])):
            validate.validate(dict(phrase, **cue))
        for cue in (dict(watchConductor=False), dict(watchConductor=1),
                    dict(countIn=count), dict(downbeats=[]),
                    dict(countIn={"1": []}, downbeats=[]),
                    dict(watchConductor=True, countIn=count, downbeats=[])):
            with self.subTest(cue=cue):
                self.assertFalse(validate.is_valid(dict(phrase, **cue)))

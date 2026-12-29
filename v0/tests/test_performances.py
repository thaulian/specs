from pathlib import Path
import tempfile
import unittest
import wave

from jsonschema import ValidationError

from package import pack, install
from performances import check_performances, positions
from validate import load, parse

EX = Path(__file__).resolve().parents[1] / "examples"


class Performances(unittest.TestCase):
    def setUp(self):
        self.data = load(EX/"performances.json")
        self.room = self.data["versions"]["room"]
        self.studio = self.data["versions"]["studio"]
        self.files = {"room.wav", "keys.wav", "voices.wav", "duo.wav", "guide.wav"}

    def check(self):
        check_performances(self.data, load(EX/"round.json"), self.files)

    def test_switch_and_repeat(self):
        self.check()
        tick, = positions(self.studio, 1, from_seconds=True)
        self.assertEqual(list(positions(self.room, tick[1])), [(0, 2), (1, 9.5)])
        self.assertEqual(list(positions(self.room, 6, from_seconds=True)), [])
        self.room["spans"] = []
        self.check()
        self.assertEqual(list(positions(self.room, 1)), [])

    def test_binary64_duration_boundary(self):
        self.room["duration"] = parse(b"1")
        self.room["spans"] = parse(b"[[[0,0],[1,1]]]")
        self.check()
        self.room["spans"] = parse(b'[[[0,0],[1,1.0000000000000001]]]')
        self.check()
        self.room["spans"] = parse(b'[[[0,0],[1,1.0000000000000002]]]')
        with self.assertRaises(ValueError):
            self.check()

    def test_binary64_start(self):
        self.room["spans"] = parse(b'[[[0,-1e-324],[1,1]]]')
        self.check()
        self.room["spans"] = parse(b'[[[0,-5e-324],[1,1]]]')
        with self.assertRaises(ValidationError):
            self.check()

    def test_binary64_adjacent_spans(self):
        self.room["spans"] = parse(b'[[[0,0],[1,1.0000000000000001]],[[0,1],[1,2]]]')
        self.check()
        self.room["spans"] = parse(b'[[[0,0],[1,1.0000000000000002]],[[0,1],[1,2]]]')
        with self.assertRaises(ValueError):
            self.check()

    def test_integer_seconds(self):
        boundary = 2**53
        self.room.update(duration=boundary, spans=[[[0, 0], [1, boundary + 1]]])
        self.check()
        self.assertEqual(list(positions(self.room, boundary, from_seconds=True)), [])
        self.room.update(duration=boundary + 2, spans=[[[0, boundary], [1, boundary + 1]]])
        with self.assertRaises(ValueError):
            self.check()
        self.room.update(duration=10**350, spans=[])
        with self.assertRaises(ValueError):
            self.check()

    def test_bad_timing(self):
        for spans in ([[[0,0],[9,2]]], [[[0,1],[4,3],[0,4]]],
                      [[[0,1],[2,3]],[[0,2],[2,4]]], [[[1,2],[2,13]]]):
            self.room["spans"] = spans
            with self.assertRaises(ValueError):
                self.check()

    def test_controls(self):
        lead = self.studio["mixes"]["live"]["tracks"]["lead"]
        for key, val in (("channels",[1]), ("channels",None), ("routes",["unknown"]),
                         ("file","absent.wav")):
            old = lead[key]
            if val is None:
                del lead[key]
            else:
                lead[key] = val
            with self.assertRaises(ValueError):
                self.check()
            lead[key] = old
        self.room["mixes"]["phone"]["tracks"]["room"]["routes"] = ["solo"]
        with self.assertRaises(ValueError):
            self.check()

    def test_pack_install(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            assets = []
            timing = EX/"performances.json"
            for name in self.files:
                assets.append(root/name)
                with wave.open(str(root/name),"wb") as w:
                    w.setparams((2 if name=="duo.wav" else 1,2,8000,0,"NONE",""))
                    seconds = 6 if name in ("duo.wav","guide.wav") else 12
                    w.writeframes(bytes(seconds*8000*2*w.getnchannels()))
            dest = root/"song.thaulian"
            pack(EX/"round.json",dest,"928ca610-7c5f-48f4-8a98-06046a7a29ec","Round",assets,
                 performances=timing)
            self.assertIn("performances.json",install(dest,root/"library")["files"])
            with self.assertRaises(ValueError):
                pack(EX/"round.json",root/"bad", "928ca610-7c5f-48f4-8a98-06046a7a29ec",
                     "Missing",assets[:-1],performances=timing)

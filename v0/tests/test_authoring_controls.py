"""Only explicitly selected MusicXML marks become pre-recording instructions."""

from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from xml.etree import ElementTree as ET
import unittest
import authoring
from validate import load
from test_authoring import specimen

EX = Path(__file__).resolve().parents[1] / "examples"


def changed(xml, doc, mutate):
    tree = ET.fromstring(xml)
    mutate(tree)
    raw = ET.tostring(tree)
    doc["singing"]["score"]["scoreSha256"] = sha256(raw).hexdigest()
    return raw


def insert(bar, where, body, staff=True):
    mark = "<staff>1</staff>" if staff else ""
    bar.insert(where, ET.fromstring("<direction>" + body + mark + "</direction>"))


def fixed():
    xml, doc = specimen()

    def write(tree):
        bar = tree.find("part/measure")
        insert(
            bar,
            1,
            '<direction-type><metronome><beat-unit>quarter</beat-unit><per-minute>81</per-minute></metronome></direction-type><sound tempo="81"/>',
            False,
        )
        insert(bar, 2, "<direction-type><dynamics><p/></dynamics></direction-type>")
        insert(bar, 3, '<direction-type><wedge type="crescendo"/></direction-type>')
        first = list(bar).index(bar.find("note"))
        insert(bar, first + 1, "<direction-type><dynamics><mf/></dynamics></direction-type>")
        insert(bar, first + 3, '<direction-type><wedge type="stop"/></direction-type>')

    doc["singing"]["fromScore"] = ["tempo", "dynamics", "wedges"]
    return changed(xml, doc, write), doc


class SourceControls(unittest.TestCase):
    def test_turns_are_distinct_and_interior_levels_survive(self):
        xml, doc = fixed()
        out, s = authoring.expand(xml, doc)
        self.assertEqual(s["checked"], 4)
        for case in s["selections"]:
            self.assertEqual([x["levelAt"] for x in case["interiorLevels"]], [1, 5])
        controls = out["directions"]
        self.assertEqual(controls["tempos"], [dict(at=0, basis="score", quartersPerMinute=81)])
        self.assertEqual([r["at"] for r in controls["dynamics"]], [0, 0, 1, 4, 4, 5])
        self.assertEqual([r["until"] for r in controls["dynamics"] if "change" in r], [2, 6])

    def test_conflict_stops_other_categories_can_coexist(self):
        xml, doc = fixed()
        explicit = doc["singing"]["directions"] = dict(
            tempos=[dict(at=["1", 1, 1], quartersPerMinute=100, basis="directive")]
        )
        with self.assertRaisesRegex(ValueError, "tempo already"):
            authoring.expand(xml, doc)
        doc["singing"]["fromScore"].remove("tempo")
        result = authoring.expand(xml, doc)[0]["directions"]
        self.assertEqual(result["tempos"][0]["quartersPerMinute"], 100)
        self.assertEqual(len(result["dynamics"]), 6)
        explicit["dynamics"] = [dict(at=["1", 1, 1], level="mp", routes=["path"], basis="directive")]
        with self.assertRaisesRegex(ValueError, "D6"):
            authoring.expand(xml, doc)

    def test_no_unknown_or_missing_symbol_or_mismatched_metronome(self):
        xml, doc = fixed()
        for bad in (
            xml.replace(b"81</per-minute>", b"72</per-minute>"),
            xml.replace(b'type="stop"', b'type="continue"'),
            xml.replace(b'type="stop"', b'type="stop" number="3"'),
        ):
            draft = deepcopy(doc)
            draft["singing"]["score"]["scoreSha256"] = sha256(bad).hexdigest()
            with self.assertRaises(ValueError):
                authoring.expand(bad, draft)
        doc["singing"]["fromScore"] = ["guess"]
        with self.assertRaises(ValueError):
            authoring.expand(xml, doc)

    def test_skip_across_endings_is_reported_and_never_claimed_as_a_directive(self):
        doc = load(EX / "authoring.json")
        doc["singing"]["fromScore"] = ["wedges"]

        def write(tree):
            first, ending, _ = tree.find("part").findall("measure")
            insert(
                first,
                1,
                '<direction-type><words>cresc.</words></direction-type><direction-type><dashes type="start" number="2"/></direction-type>',
            )
            insert(ending, 2, '<direction-type><dashes type="stop" number="2"/></direction-type>')

        xml = changed((EX / "authoring.musicxml").read_bytes(), doc, write)
        outputs, s = authoring.expand(xml, doc)
        first, second = outputs["directions"]["dynamics"]
        self.assertEqual(first["basis"], "score")
        self.assertEqual(second["basis"], "practice")
        self.assertEqual(second["until"] - second["at"], first["until"] - first["at"])
        (skipped,) = s["selections"][0]["skippedEnds"]
        self.assertEqual((skipped["visit"], skipped["skippedMeasure"]), (2, 2))
        bad = xml.replace(b"cresc.", b"unknown")
        doc["singing"]["score"]["scoreSha256"] = sha256(bad).hexdigest()
        with self.assertRaises(ValueError):
            authoring.expand(bad, doc)

    def test_no_score_request_does_not_import_indications(self):
        xml, doc = fixed()
        del doc["singing"]["fromScore"]
        self.assertNotIn("directions", authoring.expand(xml, doc)[0])

    def test_from_score_clashing_assignments_are_checked_for_each_option(self):
        xml, doc = fixed()
        rule = dict(
            where=dict(part="P1", staff=1, measure="1", beat=1, kind="dynamics"),
            vocalParts=["A"],
            basis="directive",
        )
        doc["singing"]["staffInstructions"] = dict(staffMarks=["dynamics"], exceptions=[rule])
        with self.assertRaisesRegex(ValueError, "No active recipient|selection"):
            authoring.expand(xml, doc)

"""Measure spans are local to one part, independent of the order of voices."""
import unittest

from score_expansion import read_score
from score_traversal import main_order


def read(*parts, quarter=12):
    labels = "".join(f'<score-part id="P{i}"><part-name>Test</part-name></score-part>'
                     for i in range(len(parts)))
    body = "".join(f'<part id="P{i}">{s}</part>' for i, s in enumerate(parts))
    return read_score(f'<score-partwise><part-list>{labels}</part-list>{body}</score-partwise>'.encode(), quarter)


def measure(content, divisions=1):
    return (f'<measure number="1"><attributes><divisions>{divisions}</divisions>'
            '<time><beats>4</beats><beat-type>4</beat-type></time></attributes>'
            f'{content}</measure>')


def note(length, voice=1, chord=""):
    return (f'<note>{chord}<pitch><step>C</step><octave>4</octave></pitch>'
            f'<duration>{length}</duration><voice>{voice}</voice></note>')


def move(kind, length):
    return f'<{kind}><duration>{length}</duration></{kind}>'


class MeasureLength(unittest.TestCase):
    def test_longer_layer_can_come_first_or_last(self):
        for first, last in ((4, 2), (2, 4)):
            bar = measure(note(first) + move("backup", first) + note(last, 2))
            self.assertEqual(read(bar, measure(note(8), 2))["shape"][0]["ticks"], 48)

    def test_forward_extends_time_but_does_not_print_a_rest(self):
        score = read(measure(note(1) + move("forward", 3)))
        self.assertEqual(score["shape"][0]["ticks"], 48)
        self.assertEqual(list(score["present"].values()), [[(0, 12)]])

    def test_pickup_partial_final_and_inherited_divisions(self):
        first = measure(note(2), 2).replace('number="1"', 'number="0" implicit="yes"')
        final = '<measure number="1"><note><rest/><duration>6</duration></note></measure>'
        self.assertEqual([m["ticks"] for m in read(first + final)["shape"]], [12, 36])

    def test_grace_and_short_chord_do_not_advance(self):
        grace = '<note><grace/><pitch><step>B</step><octave>3</octave></pitch></note>'
        score = read(measure(grace + note(2) + note(1, chord="<chord/>") + note(1)))
        self.assertEqual(score["shape"][0]["ticks"], 36)
        self.assertEqual([h["at"] for h in score["parts"]["P0"]], [0, 0, 0, 24])

    def test_ambiguous_or_invalid_spans_fail_at_the_source(self):
        extra = note(2, chord="<chord/>")
        for content, message in [
            (move("backup", 1), "before the barline"),
            (extra, "without a starting note"),
            (note(1) + extra, "outlasts"),
            (note(3) + move("backup", 3) + extra, "without a starting note"),
            (note(3) + move("forward", 1) + extra, "without a starting note"),
        ]:
            with self.subTest(content=content), self.assertRaisesRegex(ValueError, message):
                read(measure(content))
        with self.assertRaisesRegex(ValueError, "positive measure length"):
            main_order(read(measure("")), {})
        with self.assertRaisesRegex(ValueError, "ticks in part"):
            read(measure(note(1)), measure(note(4)))
        with self.assertRaisesRegex(ValueError, "ticksPerQuarter"):
            read(measure(move("forward", 1), 5))

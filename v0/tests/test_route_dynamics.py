"""Instrument-independent evaluation of explicit dynamics on two fictional scores."""
from fractions import Fraction
from pathlib import Path
import unittest

from route_dynamics import RouteDynamics
from validate import load, validate

EX = Path(__file__).resolve().parents[1] / "examples"
SCALE = dict(p=40, mf=65, f=80)


def row(at, routes=("upper",), **kwargs):
    return dict(at=at, routes=list(routes), basis="score", **kwargs)


class Dynamics(unittest.TestCase):
    def setUp(self):
        self.score = load(EX/"branches.json")
        validate(self.score)

    def read(self, *rows):
        return RouteDynamics(dict(format="thaulian.directions/v0.4", dynamics=list(rows)), self.score)

    def test_open_wedge_does_not_guess_or_carry_a_level(self):
        doc = load(EX/"directions.json")
        score = load(EX/"round.json")
        validate(score)
        values = RouteDynamics(doc, score)
        self.assertEqual(values.at("solo", 0).value(0, SCALE), 40)
        self.assertEqual(values.at("solo", 1).change, "louder")
        for tick in (1, 4, 6):
            self.assertIsNone(values.at("solo", tick).value(tick, SCALE))

    def test_shared_level_independent_ramps_and_fractional_positions(self):
        values = self.read(row(8, level="p"), row(0, ("upper","lower"), level="f"),
                           row(2, change="softer", until=8), row(8, change="louder", until=12),
                           row(12, level="f"))
        at = values.at
        self.assertEqual(at("lower", 5).value(5, SCALE), 80)
        self.assertEqual(at("upper", 5).value(5, SCALE), 60)
        self.assertAlmostEqual(at("upper", 5).value(5, SCALE, curvature=.3, protraction=.5),
                               80 - 40 * .2428892982)
        self.assertEqual(at("upper", 8).value(Fraction(17,2), SCALE), 45)
        self.assertEqual(at("upper", 12).value(15, SCALE), 80)
        with self.assertRaises(ValueError):
            at("upper", 2).value(8, SCALE)
        for route, t in (("other", 1), ("lower", -1), ("upper", 16)):
            with self.assertRaises(ValueError):
                at(route, t)

    def test_interior_anchor_and_missing_start(self):
        values = self.read(row(0, change="louder", until=8), row(4, level="mf"), row(8, level="f"))
        self.assertIsNone(values.at("upper", 2).value(2, SCALE))
        self.assertEqual(values.at("upper", 6).value(6, SCALE), 72.5)
        for scale in (dict(mf=50), dict(mf=80, f=70), dict(mf=True, f=80)):
            with self.assertRaises(ValueError):
                values.at("upper", 6).value(6, scale)
        with self.assertRaisesRegex(ValueError, "D6"):
            self.read(row(0, change="louder", until=8), row(4, change="softer", until=12))

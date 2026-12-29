"""Independent numerical examples, including a stationary Bezier midpoint."""
import unittest
from fractions import Fraction
from performance_curves import (Tempo, TempoMap, articulated_duration, dynamics_progress,
                                dynamics_value, rubato_position, tempo_seconds)


class PerformanceCurves(unittest.TestCase):
    def test_quarter_bpm_and_practice_rate(self):
        for h, times in [
            (.25, (.6029131592, 1.3233804423, 2.1504908086, 3.0903548890)),
            (.5, (.5341255705, 1.1507282898, 1.8800145170, 2.7725887222)),
            (.7, (.5058620199, 1.0479858141, 1.6773966271, 2.5031470034)),
        ]:
            for n, expected in enumerate(times, 1):
                for rate in (.5, 1):
                    self.assertAlmostEqual(tempo_seconds(4,120,60,n/4,mean_at=h,rate=rate),
                                           expected/rate, delta=1e-6)
        self.assertEqual(tempo_seconds(4,120,120), 2)
        self.assertAlmostEqual(tempo_seconds(4,120,120.00000001), 2)
        self.assertAlmostEqual(tempo_seconds(4,60,120), 2.7725887222)
        for kw in [dict(rate=0), dict(mean_at=1), dict(mean_at=0), dict(x=-1)]:
            with self.assertRaises(ValueError):
                tempo_seconds(4,120,60,**kw)

    def test_shapes_are_not_gain_levels(self):
        for c,p,expected in [
            (0,0,(.25,.5,.75)),
            (.3,.5,(.0543875331,.2428892982,.6099035747)),
            (.3,-.5,(.3900964253,.7571107018,.9456124669)),
            (1,0,(.0297246055,.5,.9702753945)),
        ]:
            for x,y in zip((0,.25,.5,.75,1),(0,*expected,1)):
                self.assertAlmostEqual(dynamics_progress(x,curvature=c,protraction=p), y, delta=1e-8)
        self.assertEqual([rubato_position(x,intensity=2) for x in (0,.5,1)], [0,.25,1])
        for f, params in [(rubato_position,dict(intensity=0)), (dynamics_progress,dict(curvature=2)),
                          (dynamics_progress,dict(protraction=float("nan")))]:
            with self.assertRaises(ValueError):
                f(.5, **params)

    def test_tick_map_explicit_transitions_and_changes_of_beat(self):
        # 60 dotted quarters/min, then four quarters of ritardando, then an abrupt reset.
        clock = TempoMap(12, 72, [
            Tempo(0, 60, beat_length=Fraction(3, 8)),
            Tempo(12, 120, target=60, mean_at=.25),
            Tempo(60, 240, beat_length=.125),
        ])
        self.assertEqual(clock.seconds(12), Fraction(2, 3))
        self.assertAlmostEqual(clock.seconds(24), 2/3 + .6029131592)
        self.assertAlmostEqual(clock.seconds(60), 2/3 + 3.0903548890)
        self.assertAlmostEqual(clock.seconds(72), 2/3 + 3.0903548890 + .5)
        self.assertEqual(clock.seconds(72), clock.duration)

    def test_symbolic_articulation_across_tempo_change(self):
        clock = TempoMap(12, 24, [Tempo(0, 60), Tempo(12, 120)])
        self.assertEqual(clock.window(6, 18, relative=Fraction(2, 3)),
                         (Fraction(1, 2), Fraction(5, 4)))
        self.assertEqual(clock.window(5, 18, delay=1, change=-6),
                         (Fraction(1, 2), Fraction(5, 4)))
        self.assertEqual(clock.window(0, 7, relative=.5), (0, Fraction(7, 24)))
        self.assertEqual(TempoMap(12, 24, [Tempo(0, 72)]).window(0, 12, change=2),
                         (0, Fraction(35, 36)))
        for args in [dict(change=-6), dict(relative=0), dict(change=1, relative=.5),
                     dict(delay=-1), dict(delay=19)]:
            with self.assertRaises(ValueError):
                clock.window(0, 6, **args)
        with self.assertRaises(ValueError):
            articulated_duration(5, relative=False)

    def test_invalid_tempo_map(self):
        for rows in [[], [Tempo(1, 60)], [Tempo(False, 60)], [Tempo(0, 60), Tempo(0, 70)],
                     [Tempo(0, 60), Tempo(12, 70)], [Tempo(0, 60, beat_length=0)],
                     [Tempo(0, 60, target=0)], [Tempo(0, 60, target=80, mean_at=1)]]:
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                TempoMap(12, 12, rows)

    def test_explicit_levels_and_trimmed_rubato_frame(self):
        self.assertAlmostEqual(dynamics_value(.5, 80, 40, curvature=.3, protraction=.5),
                               80 - 40 * .2428892982)
        self.assertEqual(dynamics_value(.25, -3, 1), -2)
        with self.assertRaises(ValueError):
            dynamics_value(.5, 40, None)
        self.assertAlmostEqual(rubato_position(.5, intensity=2, late_start=.1, early_end=.9), .3)
        with self.assertRaises(ValueError):
            rubato_position(.5, intensity=1, late_start=.6, early_end=.6)

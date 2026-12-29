from copy import deepcopy
from pathlib import Path
import unittest

from routes import check, compile_lines, dag, load
from validate import parse, validate


class Routes(unittest.TestCase):
    def setUp(self):
        self.data = load(Path(__file__).resolve().parents[1] / "examples" / 'choices.json')
        self.blocks = self.data['routes']['lead']

    def test_integral_json_numbers(self):
        expected = dag(check(self.data))
        block = self.blocks[0]
        for raw in (b"4", b"4.0", b"4e0", b"40e-1"):
            with self.subTest(spelling=raw):
                block["ticks"] = parse(raw)
                block["line"]["notes"][0]["at"] = parse(b"0e1")
                block["line"]["syllables"][0]["notes"] = parse(b"1.0")
                self.assertEqual(dag(check(self.data)), expected)
        for invalid in (True, False, 3.99, "4", parse(b"4.0000000000000001")):
            block["ticks"] = invalid
            with self.assertRaises(ValueError):
                check(self.data)

    def test_complete_alternatives(self):
        self.assertEqual(len(dag(check(self.data))['nodes']), 4)
        line = compile_lines(self.data, {'middle':'late'})['vocalLines']['lead']
        self.assertEqual([n['at'] for n in line['notes']], [0,6,8,9,12])
        self.assertEqual([s['text'] for s in line['syllables']], 'we run and fly home'.split())
        graph = dag(compile_lines(self.data, {'middle':'rest'}))
        self.assertEqual(graph['edges'], [(0,1)])
        self.assertEqual(graph['nodes'][1]['at'], 12)

    def test_attack_after_rest_even_on_same_pitch_and_text(self):
        score = check(self.data)
        line = score['vocalLines']['lead']
        line['notes'][2]['pitch'] = line['notes'][1]['pitch']
        self.assertEqual([n['attack'] for n in dag(score)['nodes']], [True, True, False, True])
        line['notes'][1]['ticks'] -= 1
        with self.assertRaisesRegex(ValueError, 'syllable across rest'):
            dag(score)
        line['syllables'][1]['notes'] = 1
        line['syllables'].insert(2, line['syllables'][1].copy())
        self.assertTrue(all(n['attack'] for n in dag(score)['nodes']))

    def test_bad_selections(self):
        for picks in ({'missing':'late'}, {'middle':'missing'}):
            with self.assertRaises(ValueError):
                compile_lines(self.data, picks)
        self.data['routes']['copy'] = deepcopy(self.blocks)
        with self.assertRaisesRegex(ValueError, 'duplicate choice'):
            check(self.data)

    def test_fall_is_part_of_a_shared_performance(self):
        score = check(self.data)
        first = score['vocalLines']['lead']
        second = score['vocalLines']['second'] = deepcopy(first)
        second['notes'][0]['fall'] = dict(ticks=2)
        for check_score in (validate, dag):
            with self.assertRaisesRegex(ValueError, 'disagree'):
                check_score(score)
        first['notes'][0]['fall'] = dict(ticks=1)
        with self.assertRaisesRegex(ValueError, 'disagree'):
            validate(score)
        first['groups'].append(dict(at=2, group='separate'))
        graph = dag(score)
        for name, line in score['vocalLines'].items():
            node = graph['nodes'][graph['paths'][name][0]]
            self.assertEqual(node['fall']['ticks'], line['notes'][0]['fall']['ticks'])
        first['groups'].append(dict(at=3, group=first['groups'][0]['group']))
        with self.assertRaisesRegex(ValueError, 'disagree at 3'):
            validate(score)
        del first['groups'][1:]
        first['notes'][0]['fall'] = dict(ticks=2)
        graph = dag(score)
        self.assertEqual(graph['paths']['lead'], graph['paths']['second'])
        self.assertEqual(graph['nodes'][0]['fall']['ticks'], 2)

    def test_fall_depth(self):
        score = check(self.data)
        line = score['vocalLines']['lead']
        note = line['notes'][0]
        note['fall'] = dict(cents=375)
        validate(score)
        note['fall']['ticks'] = 2
        validate(score)
        other = score['vocalLines']['copy'] = deepcopy(line)
        del other['notes'][0]['fall']['cents']
        with self.assertRaisesRegex(ValueError, 'disagree'):
            validate(score)
        note['fall']['cents'] = 200
        with self.assertRaisesRegex(ValueError, 'disagree'):
            validate(score)
        note['fall']['cents'] = 100*note['pitch'] + 1
        with self.assertRaisesRegex(ValueError, 'MIDI'):
            validate(score)

    def test_unselected_invalid_fragment(self):
        line = self.blocks[1]['options']['late']['line']
        line['notes'][-1]['ticks'] = 4
        with self.assertRaisesRegex(ValueError, 'outside fragment'):
            check(self.data)
        line['notes'][-1]['ticks'] = 2
        line['syllables'].pop()
        with self.assertRaisesRegex(ValueError, 'coverage'):
            check(self.data)

    def test_paths_preserve_identity_across_shared_middle(self):
        other = self.data['routes']['copy'] = deepcopy(self.blocks)
        other[1]['id'] = 'other'
        for block in (other[0],other[2]):
            block['line']['groups'][0]['group'] = 'solo'
        graph = dag(compile_lines(self.data, {}))
        a,b = graph['paths'].values()
        self.assertNotEqual(a[0],b[0])
        self.assertEqual(a[1:-1],b[1:-1])
        self.assertNotEqual(a[-1],b[-1])
        self.assertNotIn(a[:-1]+b[-1:], graph['paths'].values())
        for x,y in graph['edges']:
            self.assertLess(graph['nodes'][x]['at'], graph['nodes'][y]['at'])

    def test_two_nondefault_options_conflict(self):
        other = self.data['routes']['copy'] = deepcopy(self.blocks)
        other[1]['id'] = 'other'
        for option in ('held','rest'):
            other[1]['options'][option]['line']['groups'][0]['group'] = 'solo'
        other[1]['options']['late']['line']['notes'][0]['pitch'] += 1
        with self.assertRaisesRegex(ValueError,'disagree'):
            check(self.data)

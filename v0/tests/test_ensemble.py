from pathlib import Path
import unittest
from ensemble import build, synthesis, load, packets, point


def music():
    def line(group):
        return dict(groups=[dict(at=0,group=group)],
                    notes=[dict(at=i,ticks=2,pitch=59) for i in (0,4,8)],
                    syllables=[dict(text='a',lang='it',notes=1) for _ in range(3)])
    return dict(format='thaulian.vocal-lines/v0.1',ticksPerQuarter=4,
                measures=[dict(source='a',visit=1,ticks=12)],
                vocalLines={k:line(k) for k in ('north','south')})


class Ensemble(unittest.TestCase):
    def test_indices_and_grouping(self):
        data = music()
        expected = build(data)
        data["vocalLines"]["north"]["syllables"][0]["notes"] = 1.0
        self.assertEqual(build(data), expected)
        self.assertEqual(point(data, ["a", 1.0, 2.0]), 2)
        self.assertEqual(packets(expected, 2, together=[[0.0,1.0]]),
                         packets(expected, 2, together=[[0,1]]))
        for bad in (True, 0.1, "1"):
            with self.assertRaises(ValueError):
                point(data, ["a", 1, bad])
            with self.assertRaises(ValueError):
                point(data, ["a", bad, 1])
            with self.assertRaises(ValueError):
                packets(expected, 2, together=[[0,bad]])

    def test_keep_declared_partners_across_phrases(self):
        routes = [dict(base=b,duty=None) for b in 'abcde']
        plan = dict(routes=routes,buses=[[i] for i in range(len(routes))])
        # Change only the score's groupings. No ordering or lane is prescribed.
        for groups in ([(0,2),(2,4),(1,3)], [(1,0),(1,4),(2,3)]):
            files = packets(plan,4,together=groups)
            self.assertCountEqual([i for p in files for i in p['routes']], range(len(routes)))
            for group in groups:
                packet, = [p for p in files if set(group)<=set(p['routes'])]
                self.assertLessEqual(len(packet['voices']),4)
                for i in group:
                    lane, = [v for v in packet['voices'] if i in v['buses']]
                    self.assertEqual(lane['focus'],[i])

    def test_capacity_counts_distinct_listener_sets_including_background(self):
        routes = [dict(base=b,duty=None) for b in 'abcd']
        together = [(0,2),(2,1)]
        shared = dict(routes=routes,buses=[[0,1],[2],[3]])
        packet, = [p for p in packets(shared,3,together=together)
                   if {0,1,2}<=set(p['routes'])]
        self.assertEqual(len(packet['voices']),3)
        independent = dict(routes=routes,buses=[[i] for i in range(len(routes))])
        with self.assertWarns(UserWarning):
            files = packets(independent,3,together=together)
        self.assertCountEqual([i for p in files for i in p['routes']],range(len(routes)))
        for packet in files:
            self.assertLessEqual(len(packet['voices']),3)
            self.assertCountEqual([i for lane in packet['voices'] for i in lane['buses']],
                                  range(len(routes)))

    def test_single_channel_requires_the_same_listeners(self):
        routes = [dict(base=b,duty=None) for b in 'ab']
        self.assertTrue(packets(dict(routes=routes,buses=[[0,1]]),1))
        with self.assertRaises(ValueError):
            packets(dict(routes=routes,buses=[[0],[1]]),1,together=[(0,1)])

    def test_resting_for_the_whole_song_has_no_selectable_voice(self):
        d = music()
        d['vocalLines']['south'].update(notes=[],syllables=[])
        plan = build(d)
        self.assertEqual(plan["format"], "thaulian.ensemble/v0")
        with self.assertRaises(ValueError):
            packets(plan,3)

    def test_shared_only_while_same_group_and_condition(self):
        d=music()
        x,y=d['vocalLines'].values()
        y['groups']=[dict(at=0,group='north'),dict(at=5,group='south'),
                     dict(at=6,group='north')]
        plan=build(d)
        self.assertEqual(sorted(len(t['phrases']) for t in plan['tracks']),[1,1,2])
        self.assertEqual(sum(len(x['notes']) for x in synthesis(plan)['vocalLines'].values()),4)
        plan=build(d,dict(bases=list(d['vocalLines']),duties={},conditions={'north':'light'}))
        self.assertTrue(all(len(t['vocalLines'])==1 for t in plan['tracks']))

    def test_role_independent_of_home(self):
        d=music()
        d['vocalLines']['guest']=dict(groups=[dict(at=0,group='guest')],
            notes=[dict(at=3,ticks=1,pitch=65),dict(at=4,ticks=3,pitch=60)],
            syllables=[dict(text='lo',lang='es',notes=2)])
        rules=dict(bases=['north','south'],duties={'guest':dict(span=[['a',1,2],['a',1,8]])})
        plan=build(d,rules)
        self.assertEqual(len(plan['routes']),4)
        guests=[r for r in plan['routes'] if r['duty']]
        self.assertEqual(guests[0]['nodes'][1:-1],guests[1]['nodes'][1:-1])
        for r in guests:
            self.assertEqual([s['line'] for s in r['segments']],[r['base'],'guest',r['base']])
            self.assertEqual([plan['nodes'][n]['attack'] for n in r['nodes']],[True,True,False,True])
        for start in [1,4]:
            rules['duties']['guest']['span'][0][-1]=start
            with self.assertRaises(ValueError):
                build(d,rules)

    def test_variable_words_and_rest(self):
        d=load(Path(__file__).resolve().parents[1] / "examples"/'choices.json')
        for option in ['held','late','rest']:
            p=build(d,picks={'middle':option})
            notes=synthesis(p)['vocalLines']
            self.assertEqual(sum(len(l['notes']) for l in notes.values()),len(p['nodes']))

    def test_same_group_diverges_mid_phrase(self):
        d=music()
        for x in d['vocalLines'].values():
            x['notes'][1]['at']=2
            x['groups'].insert(0,dict(at=0,group='together'))
            x['groups'][1]['at']=2
        plan=build(d)
        self.assertEqual(len(plan['tracks']),2)
        self.assertEqual(sum(len(t['phrases'][0]['notes']) for t in plan['tracks']),4)

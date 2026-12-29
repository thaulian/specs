"""Compile one ensemble take and all independent personal duties, without audio I/O."""
import argparse
from collections import defaultdict
from itertools import groupby
import json
from pathlib import Path
import warnings
from validate import duration, head_marks, is_integer, validate

from routes import check, compile_lines, dag, load, note_key, require


def phrases(line, path):
    """Rest-delimited whole phrases. Never split a syllable or a sustained note."""
    start = index = first = 0
    notes = line['notes']
    for i, syllable in enumerate(line['syllables']):
        index += int(syllable['notes'])
        end = notes[index-1]['at'] + duration(notes[index-1])
        if index == len(notes) or end < notes[index]['at']:
            yield (notes[start]['at'],end,tuple(path[start:index]),notes[start:index],
                   line['syllables'][first:i+1])
            start, first = index, i+1


def voices(score, graph, conditions):
    """Group complete performances by their fixed set of listening lines."""
    shared = {}
    for name,line in score['vocalLines'].items():
        for a,b,path,notes,words in phrases(line,graph['paths'][name]):
            key = (path, conditions.get(name))
            item = shared.setdefault(key,dict(start=a,end=b,nodes=path,notes=notes,
                                               syllables=words,vocalLines=[]))
            require(list(map(note_key, item['notes'])) == list(map(note_key, notes))
                    and item['syllables']==words,
                    'conflicting interpretation of shared phrase')
            item['vocalLines'].append(name)
    tracks = defaultdict(list)
    for item in shared.values():
        tracks[tuple(item.pop('vocalLines'))].append(item)
    result = []
    for names, items in tracks.items():
        result.append(dict(vocalLines=list(names),condition=conditions.get(names[0]),
                           phrases=sorted(items,key=lambda p:p['start'])))
    for name,path in graph['paths'].items():
        rows = sorted((p for t in result if name in t['vocalLines'] for p in t['phrases']),
                      key=lambda p:p['start'])
        require([v for p in rows for v in p['nodes']]==path,'incomplete or duplicate singing')
    return result


def point(score, ref):
    source,visit,offset = ref
    require(is_integer(visit) and visit>0,'invalid measure visit')
    at = 0
    for m in score['measures']:
        if (m['source'],m['visit'])==(source,visit):
            require(is_integer(offset) and 0<=offset<=m['ticks'],'invalid duty offset')
            return at+int(offset)
        at += m['ticks']
    raise ValueError('missing measure visit')


def build(data, assignments=None, picks=None):
    if data['format'] in ('thaulian.routes/v0', 'thaulian.routes/v0.1'):
        check(data)
        score = compile_lines(data, picks or {})
    else:
        require(not picks,'choices require route input')
        score = data
    graph = dag(score)
    lines = score['vocalLines']
    end = sum(m['ticks'] for m in score['measures'])
    if assignments is None:
        assignments = dict(bases=list(lines), duties={})
    bases = assignments['bases']
    duties = assignments['duties']
    require(bases and len(set(bases))==len(bases) and not set(bases)&set(duties)
            and set(bases)|set(duties)==set(lines),'declare every line once')
    conditions = assignments.get('conditions',{})
    require(set(conditions)<=set(lines) and all(isinstance(c,str) and c.strip()
            for c in conditions.values()),'invalid performance condition ids')
    tracks = voices(score, graph, conditions)
    selectors = {n:[i for i,t in enumerate(tracks) if n in t['vocalLines']] for n in lines}
    routes = []

    def add(base, duty, spans):
        segments, path = [], []
        for a,b,name in spans:
            if a==b:
                continue
            own = selectors[name]
            entries = []
            for ch in own:
                for p in tracks[ch]['phrases']:
                    if p['end']<=a or p['start']>=b:
                        continue
                    require(a<=p['start'] and p['end']<=b,
                            f'{name}: duty cuts a phrase at {a} or {b}')
                    entries.append(p)
            entries.sort(key=lambda p:p['start'])
            ids = [n for p in entries for n in p['nodes']]
            expected = [n for n in graph['paths'][name] if a<=graph['nodes'][n]['at']<b]
            require(ids==expected,'wrong focus')
            path.extend(ids)
            segments.append(dict(start=a,end=b,line=name,focus=own))
        routes.append(dict(base=base,duty=duty,segments=segments,nodes=path))

    for base in bases:
        add(base,None,[(0,end,base)])
    for name, duty in duties.items():
        a,b = (point(score,ref) for ref in duty['span'])
        eligible = duty.get('eligible',bases)
        require(eligible and len(set(eligible))==len(eligible) and set(eligible)<=set(bases),
                'invalid eligible bases')
        require(a<b and lines[name]['notes'] and all(
            a<=n['at'] and n['at']+duration(n)<=b for n in lines[name]['notes']),
            'duty does not cover its music')
        for base in eligible:
            add(base,name,[(0,a,base),(a,b,name),(b,end,base)])
    edges = set(graph['edges'])
    for r in routes:
        edges.update(zip(r['nodes'],r['nodes'][1:]))
    require(all(graph['nodes'][u]['at']+duration(graph['nodes'][u])<=graph['nodes'][v]['at']
                for u,v in edges),'overlapping personal line')
    # Each complete phrase belongs to one fixed set of personal routes. This
    # remains valid when a previous note's release overlaps the next entrance.
    buses = {}
    for track in tracks:
        for phrase in track['phrases']:
            audience = tuple(i for i,r in enumerate(routes) if any(
                seg['line'] in track['vocalLines'] and seg['start']<=phrase['start']
                and phrase['end']<=seg['end'] for seg in r['segments']))
            require(audience,'unassigned phrase')
            phrase['bus'] = buses.setdefault(audience,len(buses))
    for i,r in enumerate(routes):
        r['own'] = [slot for listeners,slot in buses.items() if i in listeners]
        selected = sorted((p for t in tracks for p in t['phrases'] if p['bus'] in r['own']),
                          key=lambda p:p['start'])
        require([n for p in selected for n in p['nodes']]==r['nodes'],'mix does not recover route')
    # A single inference window must not span a change of listeners. Keep
    # adjacent phrases together where possible, including short breath gaps.
    units = []
    for i,track in enumerate(tracks):
        first = 0
        for bus,items in groupby(track['phrases'], key=lambda p:p['bus']):
            stop = first + sum(1 for _ in items)
            units.append(dict(track=i,first=first,stop=stop,bus=bus))
            first = stop
    return dict(format='thaulian.ensemble/v0',ticksPerQuarter=score['ticksPerQuarter'],
                measures=score['measures'],nodes=graph['nodes'],edges=sorted(edges),
                tracks=tracks,units=units,buses=list(buses),routes=routes)


def synthesis(plan):
    """Produce single-copy lines for rendering. The transport groups are isolated."""
    lines = {}
    for i,unit in enumerate(plan['units']):
        phrases = plan['tracks'][unit['track']]['phrases'][unit['first']:unit['stop']]
        for phrase in phrases:
            for note in phrase['notes']:
                for offset, mark in head_marks(note):
                    raise ValueError(f"unit {i} at {note['at'] + offset}: unresolved vocal mark {mark!r}")
                if 'fall' in note:
                    missing = sorted({'ticks', 'cents'} - note['fall'].keys())
                    require(not missing,
                            f"unit {i} at {note['at']}: unresolved fall needs {', '.join(missing)}")
        key = f'unit-{i}'
        lines[key] = dict(groups=[dict(at=0,group=key)],
                          notes=[n for p in phrases for n in p['notes']],
                          syllables=[s for p in phrases for s in p['syllables']])
    result = dict(format='thaulian.vocal-lines/v0.1',ticksPerQuarter=plan['ticksPerQuarter'],
                  measures=plan['measures'],vocalLines=lines)
    validate(result)
    return result


def packets(plan, slots, *, together=()):
    """Keep all requested sets of routes addressable in the same file if possible.

    A background-only vocal channel has an empty focus set, never piano.
    The requested capacity excludes instrument channels.
    """
    require(is_integer(slots) and slots>0,'invalid voice capacity')

    def project(indices):
        lanes = defaultdict(list)
        for bus, audience in enumerate(plan['buses']):
            lanes[tuple(i for i in indices if i in audience)].append(bus)
        return [dict(focus=list(key),buses=value) for key,value in lanes.items()]

    # One packet per route makes co-location transitive, even across phrases.
    routes = plan['routes']
    named = {i for audience in plan['buses'] for i in audience}
    for i,r in enumerate(routes):
        require(i in named,f"No vocal channel for route {r['base']} / {r['duty']}")
    links = [set() for _ in routes]
    for group in together:
        group = tuple(group)
        require(group and all(is_integer(i) and 0<=i<len(routes) for i in group),
                'invalid singing partners')
        first, *others = map(int, group)
        for i in others:
            links[first].add(i)
            links[i].add(first)

    def pieces():
        seen = set()
        for start in range(len(routes)):
            if start in seen:
                continue
            component = {start}
            pending = [start]
            while pending:
                for peer in links[pending.pop()] - component:
                    component.add(peer)
                    pending.append(peer)
            seen.update(component)
            ids = sorted(component)
            # Adding routes can separate listeners but can never merge two
            # distinct projections. No larger file can rescue an oversized set.
            width = len(project(ids))
            if width<=slots:
                yield ids
                continue
            require(all(len(project([i]))<=slots for i in ids),
                    'not enough slots for one mix')
            names = [(routes[i]['base'],routes[i]['duty']) for i in ids]
            warnings.warn(f'Singing partners {names} need {width} vocal channels, '
                          f'only {slots} available. Split groups mute all voices during recall.')
            yield from ([i] for i in ids)

    files = []
    indices = []
    for piece in pieces():
        if indices and len(project(indices+piece))>slots:
            files.append(dict(routes=indices,voices=project(indices)))
            indices = []
        indices.extend(piece)
    files.append(dict(routes=indices,voices=project(indices)))
    return files


def write_plan(folder, plan, slots=None, *, together=()):
    folder = Path(folder)
    payloads = {'ensemble':plan,'synthesis':synthesis(plan)}
    if slots is not None:
        payloads['ensemble']=dict(plan,packets=packets(plan,slots,together=together))
    folder.mkdir(parents=True,exist_ok=True)
    for name,data in payloads.items():
        (folder/(name+'.json')).write_text(json.dumps(data,ensure_ascii=False,allow_nan=False)+'\n')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('music')
    parser.add_argument('--assignments')
    parser.add_argument('--picks',type=json.loads)
    parser.add_argument('--out',type=Path)
    parser.add_argument('--voice-slots',type=int)
    args=parser.parse_args()
    plan=build(load(args.music),load(args.assignments) if args.assignments else None,args.picks)
    if args.out:
        write_plan(args.out,plan,args.voice_slots)
    else:
        if args.voice_slots is not None:
            plan["packets"]=packets(plan,args.voice_slots)
        print(json.dumps(plan,ensure_ascii=False,allow_nan=False))

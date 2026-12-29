"""Experimental route source -> existing expanded lines -> a derived note DAG."""
import argparse
from collections import Counter
from bisect import bisect_right
from itertools import combinations, product
import json
from validate import duration, head_marks, is_integer, load, validate


def require(condition,message):
    if not condition:
        raise ValueError(message)


def identifier(x):
    return isinstance(x,str) and x.strip()


def variants(block):
    if 'line' in block:
        require(set(block)=={'ticks','line'},'invalid fixed fragment')
        return [(None,block['line'])]
    require(set(block)=={'ticks','id','default','options'} and identifier(block['id']),
            'invalid choice')
    options=block['options']
    require(isinstance(options,dict) and len(options)>1 and block['default'] in options,
            'missing options or default')
    for key,opt in options.items():
        require(identifier(key) and set(opt)=={'label','line'} and identifier(opt['label']),
                'invalid option')
    return [(k,v['line']) for k,v in options.items()]


def compile_lines(data,picks):
    require(set(data)=={'format','ticksPerQuarter','measures','routes'}
            and data['format'] in ('thaulian.routes/v0', 'thaulian.routes/v0.1'),'unexpected route format')
    total=sum(m['ticks'] for m in data['measures'])
    lines={}
    seen=set()
    for name,blocks in data['routes'].items():
        line=lines[name]=dict(notes=[],syllables=[],groups=[])
        offset=0
        for block in blocks:
            choices=dict(variants(block))
            selected=None
            if 'id' in block:
                key=block['id']
                require(key not in seen,'duplicate choice id')
                seen.add(key)
                selected=picks.get(key,block['default'])
                require(selected in choices,f'unknown option for {key}')
            fragment=choices[selected]
            length=block['ticks']
            require(is_integer(length) and length>0,'invalid length')
            length=int(length)
            require(set(fragment)==set(line) and fragment['groups'] and fragment['groups'][0]['at']==0,
                    'fragment needs notes, syllables and an initial group')
            require(sum(s['notes'] for s in fragment['syllables'])==len(fragment['notes']),
                    'incomplete syllable coverage inside fragment')
            for lane in ('groups','notes'):
                for event in fragment[lane]:
                    at=event['at']
                    require(is_integer(at) and 0<=at<length and
                            (lane!='notes' or at+duration(event)<=length),'event outside fragment')
                    line[lane].append(dict(event,at=offset+int(at)))
            line['syllables'].extend(fragment['syllables'])
            offset+=length
        require(offset==total,f'{name}: wrong route duration')
    require(not set(picks)-seen,'unknown choice id')
    version = 'v0' if data['format']=='thaulian.routes/v0' else 'v0.1'
    result=dict(format='thaulian.vocal-lines/'+version,ticksPerQuarter=data['ticksPerQuarter'],
                measures=data['measures'],vocalLines=lines)
    validate(result)
    for line in lines.values():
        changes=line['groups']
        line['groups']=[g for i,g in enumerate(changes)
                        if not i or g['group']!=changes[i-1]['group']]
    return result


def check(data):
    """Group conflicts are pairwise and local in time. No full Cartesian product."""
    default=compile_lines(data,{})
    regions=[]
    for name,blocks in data['routes'].items():
        at=0
        for block in blocks:
            end=at+block['ticks']
            if 'options' in block:
                picks=[{block['id']:k} for k in block['options'] if k!=block['default']]
                for pick in picks:
                    compile_lines(data,pick)
                regions.append((name,at,end,picks))
            at=end
    for (a,s,t,x),(b,u,v,y) in combinations(regions,2):
        if a!=b and max(s,u)<min(t,v):
            for left,right in product(x,y):
                compile_lines(data,left|right)
    return default


def note_key(note):
    """Compare the performance. Unmarked tie boundaries do not create attacks."""
    fall = tuple(sorted(note['fall'].items())) if 'fall' in note else None
    return note['at'], note['pitch'], duration(note), frozenset(Counter(head_marks(note)).items()), fall


def dag(score):
    """Only share identical whole note events with identical explicit group histories."""
    validate(score)
    nodes=[]
    index={}
    paths={}
    edges=set()
    for name,line in score['vocalLines'].items():
        path=paths[name]=[]
        change=line['groups']
        times=[g['at'] for g in change]
        notes=iter(line['notes'])
        for syllable in line['syllables']:
            word={k:v for k,v in syllable.items() if k!='notes'}
            for i in range(int(syllable['notes'])):
                note=next(notes)
                start=note['at']
                end=start+duration(note)
                group=bisect_right(times,start)-1
                history=[(start,change[group]['group'])]
                for j in range(group+1,len(change)):
                    if times[j]>=end:
                        break
                    if change[j]['group']!=history[-1][1]:
                        history.append((times[j],change[j]['group']))
                key=(tuple(history),note_key(note),tuple(sorted(word.items())),i==0)
                if key not in index:
                    index[key]=len(nodes)
                    nodes.append(dict(note,syllable=word,attack=i==0))
                current=index[key]
                if path:
                    edges.add((path[-1],current))
                path.append(current)
    return dict(nodes=nodes,edges=sorted(edges),paths=paths,
                groups={k:v['groups'] for k,v in score['vocalLines'].items()})


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source')
    parser.add_argument('--pick',action='append',default=[])
    parser.add_argument('--graph',action='store_true')
    args=parser.parse_args()
    data=load(args.source)
    picks=dict(s.split('=',1) for s in args.pick)
    require(len(picks)==len(args.pick),'ambiguous selection')
    score=check(data)
    if picks:
        score=compile_lines(data,picks)
    print(json.dumps(dag(score) if args.graph else score,ensure_ascii=False,indent=2))

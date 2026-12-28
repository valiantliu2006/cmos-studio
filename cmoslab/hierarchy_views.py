"""Per-definition presentation views; exact child formal-pin mapping.

These.svg files are descriptive, not native OA/Xschem cells. Placement sides
for bidirectional signals are geometric only; keep exact I/O/B in metadata.
"""
from pathlib import Path
import json
from .stage_render import plan


def local_specs(frozen):
    graph=frozen['hierarchy'];cells=graph['cells'];top_ports=frozen['source']['ports']
    for name,c in cells.items():
        if name==graph['top']:ports={k:v[:] for k,v in top_ports.items()}
        else:
            ports={k:[] for k in ('inputs','outputs','power','ground')}
            calls=[q for q in graph['calls'] if q['cell']==name]
            for n in c['ports']:
                actual={q['port_map'][n] for q in calls}
                # Rail role only when every invocation exactly binds to a
                # declared top rail. No guessed net aliases or spelling rule.
                if c['directions'][n]=='B' and actual<=set(top_ports['power']):role='power'
                elif c['directions'][n]=='B' and actual<=set(top_ports['ground']+['0']):role='ground'
                elif c['directions'][n]=='O':role='outputs'
                elif c['directions'][n]=='I':role='inputs'
                else:
                    # B signals remain B in metadata; A/B are common TG port
                    # position conventions, not statements of signal direction.
                    role='outputs' if n.lower()=='b' else 'inputs'
                ports[role].append(n)
        ds=[]
        for row in c['rows']:
            if row['kind']=='x':
                target=cells[row['target']]
                ds.append({'name':row['name'],'kind':'subckt','pins':dict(zip(target['ports'],row['nodes'])),'target_cell':row['target'],'parameters':row['parameters'],'port_directions':target['directions']})
            else:ds.append(row)
        stages=[{'id':'cell','devices':[d['name'] for d in ds],'inputs':ports['inputs'],'outputs':ports['outputs']}]
        # The exact known TG latch topology has a unique forward path; derive
        # stage groups rather than requiring a caller's layout annotation.
        if all(d['kind']=='subckt' for d in ds) and len(ds) in (4,8):
            def p(d):return {k.lower():v for k,v in d['pins'].items()}
            tgs=[d for d in ds if set(p(d))=={'a','b','en','enb','vdd','vss'}]
            inv=[d for d in ds if set(p(d))=={'a','y','vdd','vss'}]
            if len(tgs)==len(inv)==len(ds)//2:
                possible=[]
                def walk(data,ts,ins,path):
                    if not ts and not ins:
                        if data in ports['outputs']:possible.append(path)
                        return
                    for f in ts:
                        a=p(f)
                        if a['a']!=data:continue
                        for i in ins:
                            b=p(i)
                            if b['a']!=a['b']:continue
                            for j in ins:
                                q=p(j)
                                if i==j or q['a']!=b['y']:continue
                                for fb in ts:
                                    z=p(fb)
                                    if fb==f or z['a']!=q['y'] or z['b']!=a['b'] or (z['en'],z['enb'])!=(a['enb'],a['en']):continue
                                    walk(q['y'],[d for d in ts if d not in (f,fb)],[d for d in ins if d not in (i,j)],path+[(f,i,j,fb)])
                for n in ports['inputs']:walk(n,tgs,inv,[])
                if len(possible)==1:
                    stages=[]
                    for k,(f,i,j,fb) in enumerate(possible[0]):
                        stages.append({'id':f'latch_{k+1}','devices':[d['name'] for d in (f,i,j,fb)],'inputs':list(dict.fromkeys(p(f)[r] for r in ('a','en','enb'))),'outputs':list(dict.fromkeys([p(j)['y'],*([p(i)['y']] if p(i)['y'] in ports['outputs'] else []) ]))})
        yield name,{'devices':ds,'ports':ports,'stages':stages,'native_port_directions':c['directions'],'native_ordered_ports':c['ports'],'scope':'GEOMETRIC_ONLY_NOT_NATIVE'}


def export_cell_views(frozen,dst):
    dst=Path(dst);dst.mkdir(exist_ok=False);index={}
    for name,spec in local_specs(frozen):
        expected_templates={
            frozenset(('a','y','vdd','vss')):{'conventional_inverter'},
            frozenset(('a','b','en','enb','vdd','vss')):{'conventional_transmission_gate'},
            frozenset(('d','ck','ckn','q','qbar','vdd','vss')):{'conventional_hierarchical_latches'},
            frozenset(('vinp','vinn','vout','vb','vdd','vss')):{'conventional_miller_differential'},
            frozenset(('vinp','vinn','out','vb','vdd','vss')):{'conventional_miller_differential'},
            frozenset(('clk','out','vdd','vss')):{'conventional_flat_divider_core'},
        }
        # A pin name signature alone does NOT justify an inverter/TG/opamp
        # symbol. Require recognized topology of the child's actual definition.
        compatible=all(index[d['target_cell']]['template'] in expected_templates.get(frozenset(k.lower() for k in d['pins']),set()) for d in spec['devices'] if d['kind']=='subckt')
        result,svg=plan(spec) if compatible else plan(spec,presentation=False)
        expected={(d['name'],k):n for d in spec['devices'] for k,n in d['pins'].items()}
        actual={(p['device'],p['role']):p['net'] for p in result['source_terminals']}
        # The renderer normalizes passive pin names, but formal child port
        # names must still be exact. No partial or silently disconnected view.
        if expected!=actual or len(actual)!=len(result['source_terminals']):raise ValueError('Per-cell view changed source terminal identity: '+name)
        folder=dst/name;folder.mkdir(exist_ok=False)
        (folder/'schematic.svg').write_text(svg,encoding='utf-8');(folder/'source.json').write_text(json.dumps(spec,indent=2),encoding='utf-8');(folder/'plan.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
        index[name]={'file':str(folder/'schematic.svg'),'template':result['presentation_template'],'conventional_audit':result.get('conventional_audit'),'source_terminals':len(actual),'native_port_directions':spec['native_port_directions'],'native_virtuoso':'NOT_RUN'}
    return index

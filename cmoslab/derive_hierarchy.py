"""Prove a hierarchy of the internally confirmed generated DFF/divider.

Recognize complete complementary pairs and unique signal/feedback paths from
actual connectivity, not device names or row order. A successful derivation
is a separate representation of the original flat deck, with a bijection on
every primitive and net. No transistor dimensions are invented or changed.
"""
from __future__ import annotations
from pathlib import Path
import json
import math
from . import confirmed_draw as F, hierarchical_draw as H
from .units import parse_value


class UnsupportedTopology(ValueError):
    """No unique supported hierarchy: preserve the confirmed flat candidate."""


def _only(items, description):
    items=list(items)
    if len(items)!=1:raise UnsupportedTopology(f'{description}: expected one, found {len(items)}')
    return items[0]


def _pair_graph(spec):
    ps=spec['ports'];vdd=_only(ps['power'],'power');vss=_only(ps['ground'],'ground')
    if vss=='0':raise UnsupportedTopology('Explicit reusable subcircuit ground required')
    ds=spec['devices'];rails={vdd,vss};matched=[]
    if any('0' in d['pins'].values() for d in ds):raise UnsupportedTopology('Global 0 cannot be converted to a local rail or signal')
    for d in ds:
        if d['kind'] not in ('pmos','nmos') or set(d['parameters'])!={'w','l'}:
            raise UnsupportedTopology('Only confirmed four-terminal W/L CMOS pairs are supported')
        try:
            if not all(math.isfinite(parse_value(x)) and parse_value(x)>0 for x in d['parameters'].values()):raise ValueError('nonpositive')
        except ValueError as exc:raise UnsupportedTopology('Unresolved or nonpositive device size') from exc
        if d['pins']['b']!=(vdd if d['kind']=='pmos' else vss):raise UnsupportedTopology('Body rail differs from supported CMOS pair')
    pp=[d for d in ds if d['kind']=='pmos'];nn=[d for d in ds if d['kind']=='nmos']
    if len(pp)!=len(nn):raise UnsupportedTopology('Unpaired complementary MOS')
    for p in pp:
        a=p['pins'];matches=[]
        for n in nn:
            b=n['pins'];kind=None
            if a['d']==b['d'] and a['g']==b['g'] and a['s']==vdd and b['s']==vss and len({a['d'],a['g']})==2 and not {a['d'],a['g']}&rails:
                kind='inv';pins={'a':a['g'],'y':a['d']}
            elif a['d']==b['d'] and a['s']==b['s'] and len({a['d'],a['s'],a['g'],b['g']})==4 and not {a['d'],a['s'],a['g'],b['g']}&rails:
                # Never transpose D/S, even for a nominally symmetric TG.
                kind='tg';pins={'a':a['s'],'b':a['d'],'en':b['g'],'enb':a['g']}
            if kind:matches.append(dict(kind=kind,p=p,n=n,pins=pins))
        matched.append(_only(matches,'complementary partner for '+p['name']))
    if len({m['n']['name'] for m in matched})!=len(nn):raise UnsupportedTopology('Ambiguous complementary pairing')
    # The selected design currently has one P and N model for each pair kind.
    for kind in ('inv','tg'):
        if len({(q['p']['model'],q['n']['model']) for q in matched if q['kind']==kind})!=1:
            raise UnsupportedTopology('Unexpected model variants or missing pair kind')
    return matched,vdd,vss


def _match(spec,family):
    ps=spec['ports'];pairs,vdd,vss=_pair_graph(spec);clock=[]
    expected=(3,2,8) if family=='dff' else (1,1,12)
    if (len(ps['inputs']),len(ps['outputs']),len(pairs))!=expected:raise UnsupportedTopology('Boundary or pair count does not match family')
    ins=[q for q in pairs if q['kind']=='inv'];tgs=[q for q in pairs if q['kind']=='tg']
    if len(tgs)!=4 or len(ins)!=(4 if family=='dff' else 8):raise UnsupportedTopology('Unexpected inverter/TG counts')
    if family=='div2':
        net=ps['inputs'][0];seen={net}
        for i in range(4):
            q=_only((z for z in ins if z['pins']['a']==net),'clock chain stage '+str(i+1));ins.remove(q);clock.append(q)
            net=q['pins']['y']
            if net in seen:raise UnsupportedTopology('Clock buffer loops')
            seen.add(net)
        ckn=clock[2]['pins']['y'];ck=clock[3]['pins']['y'];data=None
    else:data,ck,ckn=ps['inputs']
    def latch_candidates(start,clk,clkb,available_i,available_t):
        for f in available_t:
            a=f['pins']
            if (start is not None and a['a']!=start) or (a['en'],a['enb'])!=(clk,clkb):continue
            for i in available_i:
                if i['pins']['a']!=a['b']:continue
                for j in available_i:
                    if j==i or j['pins']['a']!=i['pins']['y']:continue
                    for fb in available_t:
                        z=fb['pins']
                        if fb!=f and (z['a'],z['b'],z['en'],z['enb'])==(j['pins']['y'],a['b'],clkb,clk):
                            yield (f,i,j,fb)
    solutions=[]
    for m in latch_candidates(data,ck,ckn,ins,tgs):
        ii=[q for q in ins if q not in m];tt=[q for q in tgs if q not in m]
        for s in latch_candidates(m[2]['pins']['y'],ckn,ck,ii,tt):
            out=s[2]['pins']['y'];qb=s[1]['pins']['y'];d=m[0]['pins']['a']
            if family=='div2':
                if ps['outputs']!=[out] or d!=qb:continue
            elif ps['outputs']!=[out,qb]:continue
            # Require distinct real internal nets and no clock/data shorts.
            internal=[m[0]['pins']['b'],m[1]['pins']['y'],m[2]['pins']['y'],s[0]['pins']['b'],qb,out]
            if len(set(internal))!=len(internal) or set(internal)&{ck,ckn,vdd,vss}:continue
            if family=='dff' and d in internal:continue
            solutions.append((m,s))
    m,s=_only(solutions,'unique falling-edge master/slave chain and feedback')
    return clock,m,s,vdd,vss


def compare_flat_to_hierarchy(flat,hierarchy,paths):
    """Independent expanded primitive and network bijection, with all roles.

    paths contains original device identities keyed by semantic instance path
    of the derived source. Reject missing/extra and aliased networks. The
    scope-local generated names need not equal original labels, but the map
    must be bijective and every real top port keeps its original identity.
    """
    if flat!=F.prepare(**flat['source']) or hierarchy!=H.prepare(**hierarchy['source']):raise ValueError('Frozen source or hierarchy changed')
    if hierarchy['source']['ports']!=flat['source']['ports'] or hierarchy['source']['model_types']!=flat['source']['model_types']:
        raise ValueError('Source roles or model mapping changed')
    g=hierarchy['hierarchy'];orig=flat['stage_spec'];other=F.parse_flat(g['flat_netlist'],flat['source']['model_types'],flat['source']['ports'])
    if orig['port_order']!=other['port_order'] or g['unresolved_symbols_referenced']:raise ValueError('Hierarchy boundary or parameter scope changed')
    actual={d['name']:d for d in other['devices']};expected={d['name']:d for d in orig['devices']}
    if len(paths)!=len(expected) or set(paths.values())!=set(expected):raise ValueError('Original device bijection failed')
    seen=set();forward={};reverse={};records=[];terms=0
    for m in g['flat_mapping']:
        path=tuple(m['path'])
        if path in seen or path not in paths:raise ValueError('Unmapped or duplicate hierarchical path')
        seen.add(path);d=actual[m['instance']];o=expected[paths[path]]
        if {k:v for k,v in d.items() if k not in ('name','pins')}!={k:v for k,v in o.items() if k not in ('name','pins')}:
            raise ValueError('Primitive model, size or value changed: '+o['name'])
        if set(d['pins'])!=set(o['pins']):raise ValueError('Primitive terminal roles changed')
        for role,n in d['pins'].items():
            src=o['pins'][role];terms+=1
            if (n in forward and forward[n]!=src) or (src in reverse and reverse[src]!=n):raise ValueError('Derived hierarchy merges or splits a source net')
            forward[n]=src;reverse[src]=n
        records.append({'source_instance':o['name'],'hierarchy_path':list(path),'expanded_instance':d['name'],'source_pins':o['pins'],'expanded_pins':d['pins'],'model':o.get('model'),'parameters':o['parameters']})
    if seen!=set(paths) or len(actual)!=len(expected) or any(forward.get(n)!=n for n in orig['port_order']):raise ValueError('Complete device/port mapping differs')
    return {'schema':'cmos-flat-to-hierarchy-proof-v1','comparison':'EXACT_ORIGINAL_FLAT_GRAPH','flat_source_sha256':flat['source_sha256'],
            'hierarchy_source_sha256':hierarchy['source_sha256'],'hierarchy_sha256':hierarchy['hierarchy_sha256'],'source_primitive_count':len(expected),
            'terminal_count':terms,'source_net_count':len(reverse),'port_order':orig['port_order'],
            'source_to_expanded_net':reverse,'expanded_to_source_net':forward,'instances':records,'native_virtuoso':'NOT_RUN','performance':'NOT_RUN'}


def derive(flat,family):
    if family not in ('dff','div2'):raise UnsupportedTopology('Hierarchy only for the generated DFF/divider families')
    if flat!=F.prepare(**flat['source']):raise ValueError('Confirmed flat source changed')
    spec=flat['stage_spec'];ports=flat['source']['ports'];top=spec['subckt_name']
    if not top:raise UnsupportedTopology('Explicit source subcircuit required')
    clock,master,slave,vdd,vss=_match(spec,family)
    definitions=[];directions={};paths={}
    names=dict(inv='CMOS13_INV',tg='CMOS13_TG',clk='CMOS13_CLKBUF',dff='CMOS13_DFF')
    if top.lower() in {n.lower() for n in names.values()}:raise UnsupportedTopology('Generated cell name collides with source top')
    def define(name,io,lines,defaults=None):
        directions[name]=dict(io);p=' '.join(n for n,_ in io)
        if defaults:p+=' PARAMS: '+' '.join(k+'='+v for k,v in defaults.items())
        definitions.extend(['.SUBCKT '+name+' '+p,'*.PININFO '+' '.join(n+':'+d for n,d in io),*lines,'.ENDS '+name])
    def size(q):return {k+s:q[dev]['parameters'][k] for dev,s in [('p','p'),('n','n')] for k in ('w','l')}
    def leaf(q):
        kind=q['kind'];params=size(q)
        name=names[kind];p=q['p']['model'];n=q['n']['model']
        rail=[('VDD','B'),('VSS','B')]
        if kind=='inv':
            define(name,[('A','I'),('Y','O'),*rail],[f'MP Y A VDD VDD {p} w=wp l=lp',f'MN Y A VSS VSS {n} w=wn l=ln'],params)
        else:define(name,[('A','B'),('B','B'),('EN','I'),('ENB','I'),*rail],[f'MP B ENB A VDD {p} w=wp l=lp',f'MN B EN A VSS {n} w=wn l=ln'],params)
    leaf(clock[0] if clock else master[1]);leaf(master[0])
    def call(q,label,ns,prefix):
        for pol,device in [('p','MP'),('n','MN')]:
            path=tuple([*prefix,label,device])
            if path in paths:raise ValueError('Internal duplicate derivation path')
            paths[path]=q[pol]['name']
        return ' '.join([label,*ns,names[q['kind']],*(k+'='+v for k,v in size(q).items())])
    if family=='div2':
        clk_rows=[]
        for i,q in enumerate(clock):
            clk_rows.append(call(q,'XC'+str(i+1),([['CLK','C1'],['C1','C2'],['C2','CKN'],['CKN','CK']][i])+['VDD','VSS'],['XCLK']))
        define(names['clk'],[('CLK','I'),('CK','O'),('CKN','O'),('VDD','B'),('VSS','B')],clk_rows)
    # Map each abstract semantic signal to its original actual source net.
    actual={'D':master[0]['pins']['a'],'CK':master[0]['pins']['en'],'CKN':master[0]['pins']['enb'],
            'XM':master[0]['pins']['b'],'QMB':master[1]['pins']['y'],'QM':master[2]['pins']['y'],
            'XS':slave[0]['pins']['b'],'QBAR':slave[1]['pins']['y'],'Q':slave[2]['pins']['y'],'VDD':vdd,'VSS':vss}
    layout=[(master[0],'XT1',['D','XM','CK','CKN']), (master[1],'XI1',['XM','QMB']),
            (master[2],'XI2',['QMB','QM']), (master[3],'XT2',['QM','XM','CKN','CK']),
            (slave[0],'XT3',['QM','XS','CKN','CK']), (slave[1],'XI3',['XS','QBAR']),
            (slave[2],'XI4',['QBAR','Q']), (slave[3],'XT4',['Q','XS','CK','CKN'])]
    prefix=['XDFF'] if family=='div2' else []
    dff_rows=[call(q,label,[actual[n] if family=='dff' else n for n in (*ns,'VDD','VSS')],prefix) for q,label,ns in layout]
    top_modes={n:'I' if k=='inputs' else 'O' if k=='outputs' else 'B' for k,ns in ports.items() for n in ns}
    top_io=[(n,top_modes[n]) for n in spec['port_order']]
    if family=='div2':
        define(names['dff'],[('D','I'),('CK','I'),('CKN','I'),('Q','O'),('QBAR','O'),('VDD','B'),('VSS','B')],dff_rows)
        define(top,top_io,[' '.join(['XCLK',ports['inputs'][0],actual['CK'],actual['CKN'],vdd,vss,names['clk']]),
                           ' '.join(['XDFF',actual['D'],actual['CK'],actual['CKN'],actual['Q'],actual['QBAR'],vdd,vss,names['dff']])])
    else:define(top,top_io,dff_rows)
    derived='\n'.join(['* Derived from confirmed generated flat CMOS; no new device values.',*definitions,'.END'])+'\n'
    frozen=H.prepare(derived,flat['source']['model_types'],ports,top,directions)
    proof=compare_flat_to_hierarchy(flat,frozen,paths);proof['family']=family
    return frozen,proof


def export_design_hierarchy(flat,family,destination):
    """Build the sidecar only for verified supported topology. Existing flat
    deck/drawing and simulation are unchanged. Native failure is explicit.
    """
    try:frozen,proof=derive(flat,family)
    except UnsupportedTopology as exc:return {'status':'UNSUPPORTED_TOPOLOGY','reason':str(exc),'files':{}}
    root=Path(destination).resolve()
    result=H.build(**frozen['source'],expected_source_sha256=frozen['source_sha256'],destination=root)
    # H.build re-parses the same source. Verify the exported frozen source and
    # selected deck exactly, independently of presentation and native results.
    saved=json.loads(Path(result['files']['source']).read_text(encoding='utf-8'))
    if saved!=frozen or Path(result['files']['selected']).read_text(encoding='utf-8')!=frozen['hierarchy']['native_netlist']:
        raise ValueError('Derived hierarchy export changed frozen source')
    equivalent=root/'original_flat_equivalence.json';equivalent.write_text(json.dumps(proof,indent=2),encoding='utf-8')
    native=result['native_xschem_hierarchy'];flat_rb=result['expanded_preview']['verification']['xschem_netlist']
    if flat_rb=='FAILED' or native['comparison']=='FAILED':status='READBACK_FAILED'
    elif native['comparison']=='EXACT_REAL_XSCHEM_HIERARCHY' and flat_rb=='EXACT':status='EXACT_NATIVE_XSCHEM_HIERARCHY'
    else:status='EXACT_FLAT_GRAPH_NATIVE_NOT_RUN'
    files={'hierarchy_equivalence.json':str(equivalent),'hierarchy_source.json':result['files']['source'],
           'hierarchy.sp':result['files']['selected'],'hierarchy_mapping_request.json':result['files']['mapping_request'],
           'hierarchy_cell_views.json':result['files']['cell_views_index']}
    if 'native_hierarchy_receipt' in result['files']:files['hierarchy_native_receipt.json']=result['files']['native_hierarchy_receipt']
    if status=='EXACT_NATIVE_XSCHEM_HIERARCHY':
        files['hierarchy_top.sch']=result['files']['native_xschem_top'];files['hierarchy_readback.spice']=result['files']['native_xschem_readback']
    return {'status':status,'proof':{k:v for k,v in proof.items() if k not in ('instances','source_to_expanded_net','expanded_to_source_net')},
            'expanded_xschem_netlist':flat_rb,'native_xschem_hierarchy':native,'files':files}


def load_design_hierarchy(output_root,directory,expected_flat_sha256,expected_hierarchy_source_sha256):
    """Read only artifacts from one generated design inside the configured
    output root. Re-derive both hashes and complete proof before any staging.
    Never accept a caller-selected arbitrary or symlinked SPICE file.
    """
    base=Path(output_root).resolve();requested=Path(directory)
    if not requested.is_absolute():requested=base/requested
    dst=requested.resolve()
    if not dst.is_relative_to(base) or dst==base or dst.parent.name!='designs' or not dst.is_dir():
        raise ValueError('Expected a generated designs directory within the configured output root')
    # Requiring every path component to be nonsymlinked also prevents a local
    # handoff from silently pointing at another project or original OA data.
    try:relative=requested.absolute().relative_to(base)
    except ValueError as exc:raise ValueError('Unsafe design path') from exc
    cursor=base
    for part in relative.parts:
        if part in ('.','..'):raise ValueError('Unsafe relative design path')
        cursor/=part
        if cursor.is_symlink():raise ValueError('Symlinked design path')
    def file(rel):
        p=dst/rel;cursor=dst
        for part in Path(rel).parts:
            cursor/=part
            if cursor.is_symlink():raise ValueError('Symlinked frozen design artifact: '+rel)
        if not p.is_file() or not p.resolve().is_relative_to(dst):raise ValueError('Missing or unsafe frozen design artifact: '+rel)
        return p
    f=file('confirmed/confirmed_source.json');saved=json.loads(f.read_text(encoding='utf-8'))
    flat=F.prepare(**saved['source'])
    if flat!=saved or flat['source_sha256']!=expected_flat_sha256:raise ValueError('Confirmed flat digest changed')
    if any(file(p).read_text(encoding='utf-8')!=flat['source']['netlist'] for p in ('core.sp','confirmed/confirmed.sp')):raise ValueError('Saved flat netlist changed')
    rdir=dst/'derived_hierarchy';proof_saved=json.loads(file('derived_hierarchy/original_flat_equivalence.json').read_text(encoding='utf-8'))
    hierarchy,proof=derive(flat,proof_saved['family'])
    saved_h=json.loads(file('derived_hierarchy/confirmed_hierarchy.json').read_text(encoding='utf-8'))
    if hierarchy!=saved_h or proof_saved!=proof or hierarchy['source_sha256']!=expected_hierarchy_source_sha256:
        raise ValueError('Derived hierarchy or original-flat equivalence proof changed')
    if file('derived_hierarchy/selected_hierarchy.sp').read_text(encoding='utf-8')!=hierarchy['hierarchy']['native_netlist']:
        raise ValueError('Derived hierarchy source text changed')
    saved_mapping=json.loads(file('derived_hierarchy/mapping_request.json').read_text(encoding='utf-8'))
    if H.handoff_report(hierarchy)!=saved_mapping:raise ValueError('Derived hierarchy native mapping request changed')
    if json.loads(file('derived_hierarchy/expanded_preview/xschem_receipt.json').read_text(encoding='utf-8'))['verification']['xschem_netlist']=='FAILED':
        raise ValueError('Independent expanded readback failed; repair before importing')
    native_receipt=rdir/'native_xschem/native_hierarchy_receipt.json'
    if native_receipt.exists() or native_receipt.is_symlink():
        n=json.loads(file('derived_hierarchy/native_xschem/native_hierarchy_receipt.json').read_text(encoding='utf-8'))
        if n.get('comparison')!='EXACT_REAL_XSCHEM_HIERARCHY' or n.get('source_sha256')!=expected_hierarchy_source_sha256:raise ValueError('Independent native hierarchy readback failed or receipt changed')
    return rdir,hierarchy

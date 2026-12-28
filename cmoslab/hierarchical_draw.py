"""Bounded hierarchical SPICE compiler. Exact scope, no implicit globals.

Native handoff keeps the selected hierarchy. Independent drawing expands only
an explicit, resolved instance tree, with reversible source-path mappings.
A symbolic reference may be drawn, but is not eligible for native staging.
"""
from __future__ import annotations
from pathlib import Path
import json
import re
from .confirmed_draw import atom, value, parse_flat, prepare as flat_prepare, build as flat_build, MAX_BYTES, MAX_DEVICES
from .native_schematic import digest

IDENT = re.compile(r'[A-Za-z_][A-Za-z0-9_]*\Z')
MAX_DEPTH=16
MAX_CELLS=64
MAX_INSTANCES=512

def assign(tokens):
    result={}
    for s in tokens:
        if s.count('=')!=1:raise ValueError('Expected parameter assignment: '+s)
        k,v=s.split('=');value(v)
        if not IDENT.fullmatch(k) or k.lower() in result:raise ValueError('Duplicate or invalid parameter: '+k)
        result[k.lower()]=v
    return result

def split_args(tokens):
    i=next((i for i,t in enumerate(tokens) if '=' in t or t.lower()=='params:'),len(tokens))
    tail=tokens[i:]
    if tail and tail[0].lower()=='params:':tail=tail[1:]
    return tokens[:i],assign(tail)

def parse_library(source):
    if not isinstance(source,str) or len(source.encode())>MAX_BYTES:raise ValueError('Invalid source size')
    logical=[]
    for no,raw in enumerate(source.splitlines(),1):
        s=raw.strip()
        if not s or s.startswith('*'):continue
        # SPICE semicolon comments (only after whitespace); retain the exact
        # original source separately, never interpret comment text.
        s=re.split(r'\s+;',s,maxsplit=1)[0].rstrip()
        if ';' in s:raise ValueError(f'Line {no}: unsupported inline syntax')
        if s.startswith('+'):
            if not logical:raise ValueError('Orphan continuation')
            logical[-1][1]+=' '+s[1:].strip()
        else:logical.append([no,s])
    cells={}; current=None;ended=False
    for no,line in logical:
        t=line.split(); cmd=t[0].lower()
        if ended:raise ValueError('Content after .end')
        if cmd=='.subckt':
            if current or len(t)<2:raise ValueError('Nested or missing subcircuit')
            name=atom(t[1],'subcircuit'); ports,default=split_args(t[2:]);
            if name.lower() in {n.lower() for n in cells}:raise ValueError('Duplicate subcircuit identity')
            if len({p.lower() for p in ports})!=len(ports):raise ValueError('Duplicate formal pin')
            for n in [name,*ports]:
                atom(n,'formal name')
                if '/' in n:raise ValueError('Slash name not supported in hierarchy')
            current={'name':name,'ports':ports,'defaults':default,'rows':[]};cells[name]=current
        elif cmd=='.ends':
            if not current or len(t)>2 or (len(t)==2 and t[1]!=current['name']):raise ValueError('Mismatching .ends')
            current=None
        elif cmd=='.end' and len(t)==1 and current is None:ended=True
        elif current and not cmd.startswith('.'):
            current['rows'].append([no,t])
        else:raise ValueError(f'Line {no}: unsupported global/directive or element outside .subckt')
    if current or not cells or len(cells)>MAX_CELLS:raise ValueError('Missing closure or invalid cell count')
    return cells

def compile_source(netlist,model_types,ports,top,port_directions,unresolved_symbols=()):
    if not isinstance(unresolved_symbols,(list,tuple)) or any(not isinstance(x,str) or not IDENT.fullmatch(x) for x in unresolved_symbols):raise ValueError('Invalid explicit unresolved symbols')
    unresolved={s.lower():s for s in unresolved_symbols}
    if len(unresolved)!=len(unresolved_symbols):raise ValueError('Duplicate unresolved symbol')
    cells=parse_library(netlist)
    if top not in cells:raise ValueError('Explicit top subcircuit required')
    if not isinstance(port_directions,dict):raise ValueError('Explicit per-cell I/O/B pin directions required')
    reached={};active=set();total=0;unresolved_referenced=set()
    def inspect(name,depth):
        nonlocal total
        if depth>MAX_DEPTH or name in active:raise ValueError('Recursive or overdeep hierarchy')
        if name in reached:return
        if name not in cells:raise ValueError('Unknown subcircuit: '+name)
        active.add(name);c=cells[name];modes=port_directions.get(name)
        if not isinstance(modes,dict) or set(modes)!=set(c['ports']) or any(v not in ('I','O','B') for v in modes.values()):raise ValueError('Exact ordered interface directions required for '+name)
        declared=c['defaults'];rows=[];seen=set();nets=set(c['ports']);actual_nets=set()
        def check_value(v):
            if IDENT.fullmatch(v) and v.lower() not in declared:
                if v.lower() not in unresolved:raise ValueError(f'{name}: undeclared scoped parameter {v}')
                unresolved_referenced.add(unresolved[v.lower()])
        for v in declared.values():check_value(v)
        for no,t in c['rows']:
            i=atom(t[0],'instance')
            if '/' in i or i.lower() in seen:raise ValueError(f'{name}: invalid or duplicate instance {i}')
            seen.add(i.lower());total+=1
            if total>MAX_INSTANCES:raise ValueError('Hierarchy definition budget exceeded')
            if i[0].upper()=='X':
                p,args=split_args(t[1:]);
                if not p or p[-1] not in cells:raise ValueError(f'{name}: unknown subcircuit call {i}')
                child=p[-1];ns=p[:-1];d=cells[child]
                if len(ns)!=len(d['ports']) or not set(args)<=set(d['defaults']):raise ValueError(f'{name}: wrong port arity or unknown parameter on {i}')
                for v in args.values():check_value(v)
                row={'name':i,'kind':'x','nodes':ns,'target':child,'parameters':args}
                inspect(child,depth+1)
            else:
                spec=parse_flat(' '.join(t),model_types,{k:[] for k in ('inputs','outputs','power','ground')});row=spec['devices'][0]
                ns=list(row['pins'].values())
                for v in [*row['parameters'].values(),*([row['value']] if 'value' in row else [])]:check_value(v)
            for n in ns:
                atom(n,'net')
                if '/' in n:raise ValueError('Slash net name not supported in native hierarchy')
            nets.update(ns);actual_nets.update(ns);rows.append(row)
        if not rows or not set(c['ports'])<=actual_nets or len({n.lower() for n in nets})!=len(nets):raise ValueError(f'{name}: empty cell, unconnected boundary, or ambiguous case')
        active.remove(name);reached[name]={'name':name,'ports':c['ports'],'directions':modes,'defaults':declared,'rows':rows}
    inspect(top,1)
    if set(port_directions)!=set(reached):raise ValueError('Direction map must describe exactly reachable cells')
    # Top drawing roles and actual ordered interface must match exactly.
    modes={n:'I' if k=='inputs' else 'O' if k=='outputs' else 'B' for k,ns in ports.items() for n in ns}
    if modes!=port_directions[top]:raise ValueError('Top drawing roles conflict with declared interface')
    # 0 is truly global in SPICE; preserve it, never map it to an ordinary
    # local VSS. Passing 0 through formal pins is not ambiguous.
    if any('0' in c['ports'] for c in reached.values()):raise ValueError('Global ground 0 cannot be a formal pin')
    dev=[];mapping=[];internal={};calls=[];unresolved_used=set();root_nets=set(reached[top]['ports'])|{'0'}
    for row in reached[top]['rows']:
        root_nets.update(row['nodes'] if row['kind']=='x' else row['pins'].values())
    def resolve_env(defaults,overrides):
        resolved=dict(overrides);visiting=set()
        def get(k):
            if k in resolved:return resolved[k]
            if k in visiting:raise ValueError('Cyclic parameter default: '+k)
            if k not in defaults:raise ValueError('Unbound parameter: '+k)
            visiting.add(k);v=defaults[k];l=v.lower()
            if IDENT.fullmatch(v):
                if l in defaults:v=get(l)
                elif l in unresolved:v=unresolved[l];unresolved_used.add(v)
                else:raise ValueError('Unbound parameter: '+v)
            visiting.remove(k);resolved[k]=v;return v
        for k in defaults:get(k)
        return resolved
    def val(v,env):
        if not IDENT.fullmatch(v):return v
        if v.lower() in env:return env[v.lower()]
        if v.lower() in unresolved:unresolved_used.add(unresolved[v.lower()]);return unresolved[v.lower()]
        raise ValueError('Unbound parameter: '+v)
    used_net={n.lower() for n in root_nets};used_name=set()
    def unique(preferred,used):
        n=preferred;i=1
        while n.lower() in used:n=f'{preferred}_{i}';i+=1
        used.add(n.lower());return n
    def expand(name,path,bind,overrides,depth):
        if depth>MAX_DEPTH or len(calls)>=MAX_INSTANCES:raise ValueError('Expanded hierarchy budget exceeded')
        c=reached[name];env=resolve_env(c['defaults'],overrides)
        calls.append({'path':path,'cell':name,'port_map':bind,'resolved_parameters':env})
        def node(n):
            if n=='0':return '0'
            if n in bind:return bind[n]
            if not path:return n
            key=tuple(path)+(n,)
            if key not in internal:
                # Prefer short local label when available, keep full path in
                # reversible map; identical local names in other instances
                # are explicitly disambiguated, not electrically merged.
                preferred=n if n.lower() not in used_net else '/'.join(key)
                internal[key]=unique(preferred,used_net)
            return internal[key]
        for row in c['rows']:
            p=path+[row['name']]
            if row['kind']=='x':
                child=reached[row['target']]
                expand(row['target'],p,dict(zip(child['ports'],map(node,row['nodes']))),{k:val(v,env) for k,v in row['parameters'].items()},depth+1)
            else:
                if len(dev)>=MAX_DEVICES:raise ValueError('Expanded device budget exceeded')
                d={**row,'name':unique(row['name'] if not path else row['name'][0].upper()+'/'.join([*(x[1:] for x in path),row['name']]),used_name),'pins':{r:node(n) for r,n in row['pins'].items()},'parameters':{k:val(v,env) for k,v in row['parameters'].items()}}
                if 'value' in d:d['value']=val(d['value'],env)
                dev.append(d);mapping.append({'path':p,'cell':name,'instance':d['name'],'source_pins':row['pins'],'flat_pins':d['pins']})
    expand(top,[],{n:n for n in reached[top]['ports']},{},1)
    def row_text(d):
        if d['kind']=='x':parts=[d['name'],*d['nodes'],d['target']]
        elif d['kind'] in ('nmos','pmos'):parts=[d['name'],*(d['pins'][r] for r in ('d','g','s','b')),d['model']]
        else:parts=[d['name'],d['pins']['a'],d['pins']['b'],d['value']]
        return ' '.join(parts+[k+'='+v for k,v in d['parameters'].items()])
    flat='\n'.join(['.SUBCKT CMOS_FLAT '+' '.join(reached[top]['ports']),*(row_text(d) for d in dev),'.ENDS CMOS_FLAT','.END'])+'\n'
    spec=flat_prepare(flat,model_types,ports)['stage_spec']
    if spec['devices']!=dev:raise ValueError('Flattening changed primitive map')
    # Re-serialize only the reachable hierarchy; all top and child names and
    # port orders remain intact. Nonselected definitions are recorded.
    lines=['* Verified selected hierarchy; native mapping still required.']
    for c in reached.values():
        tail=' PARAMS: '+' '.join(k+'='+v for k,v in c['defaults'].items()) if c['defaults'] else ''
        lines.append('.SUBCKT '+c['name']+' '+ ' '.join(c['ports'])+tail)
        if c['ports']:lines.append('*.PININFO '+' '.join(n+':'+c['directions'][n] for n in c['ports']))
        lines.extend(row_text(r) for r in c['rows']);lines.append('.ENDS '+c['name'])
    lines.append('.END');native='\n'.join(lines)+'\n'
    return {'top':top,'cells':reached,'excluded_cells':sorted(set(cells)-set(reached)),'flat_netlist':flat,'flat_mapping':mapping,'net_mapping':[{'path':list(p[:-1]),'source_net':p[-1],'flat_net':v} for p,v in internal.items()], 'calls':calls,'unresolved_symbols_used':sorted(unresolved_used),'unresolved_symbols_referenced':sorted(unresolved_referenced),'native_netlist':native}

def prepare(netlist,model_types,ports,top,port_directions,unresolved_symbols=()):
    source={'netlist':netlist,'model_types':model_types,'ports':ports,'top':top,'port_directions':port_directions,'unresolved_symbols':list(unresolved_symbols)}
    graph=compile_source(**source)
    # Verify canonical hierarchical serialization via a completely fresh
    # parse and expansion; do not conflate selected hierarchy with whole file.
    again=compile_source(**{**source,'netlist':graph['native_netlist']})
    for k in ('cells','flat_netlist','flat_mapping','net_mapping','calls','unresolved_symbols_used','unresolved_symbols_referenced'):
        if graph[k]!=again[k]:raise ValueError('Hierarchy roundtrip differs: '+k)
    return {'schema':'cmos-confirmed-hierarchical-spice-v1','source':source,'source_sha256':digest(source),'hierarchy':graph,'hierarchy_sha256':digest(graph),'verification':{'hierarchical_text_roundtrip':'EXACT','native_virtuoso':'NOT_RUN','circuit_performance':'NOT_RUN'}}

def build(netlist,model_types,ports,top,port_directions,expected_source_sha256,destination,unresolved_symbols=(),verify_xschem=True):
    frozen=prepare(netlist,model_types,ports,top,port_directions,unresolved_symbols)
    if frozen['source_sha256']!=expected_source_sha256:raise ValueError('Confirmed hierarchy digest mismatch')
    root=Path(destination).resolve();root.mkdir(parents=True,exist_ok=False)
    g=frozen['hierarchy'];flat=flat_prepare(g['flat_netlist'],model_types,ports)
    result=flat_build(g['flat_netlist'],model_types,ports,flat['source_sha256'],root/'expanded_preview',verify_xschem)
    # The separate flattened view must not be mistaken for the native
    # import source. Its generated flat SpiceIn files are not accepted here.
    for k in ('spicein','spicein_mapping'):
        if k in result['files']:Path(result['files'].pop(k)).unlink()
    result['spicein_handoff']={'scope':'EXPANDED_PREVIEW_ONLY','native_virtuoso':'NOT_RUN'}
    files={'source':root/'confirmed_hierarchy.json','original':root/'original.sp','selected':root/'selected_hierarchy.sp','mapping':root/'source_instance_map.json'}
    files['source'].write_text(json.dumps(frozen,indent=2),encoding='utf-8');files['original'].write_text(netlist,encoding='utf-8');files['selected'].write_text(g['native_netlist'],encoding='utf-8')
    files['mapping'].write_text(json.dumps({'instances':g['flat_mapping'],'nets':g['net_mapping'],'calls':g['calls']},indent=2),encoding='utf-8')
    from .hierarchy_views import export_cell_views
    views=export_cell_views(frozen,root/'cell_views')
    files['cell_views_index']=root/'cell_views_index.json';files['cell_views_index'].write_text(json.dumps(views,indent=2),encoding='utf-8')
    from .xschem_hierarchy import export_native_hierarchy
    native=export_native_hierarchy(frozen,root/'native_xschem',root/'cell_views') if verify_xschem else {'comparison':'NOT_RUN','reason':'Verification disabled','native_virtuoso':'NOT_RUN'}
    if (root/'native_xschem'/'native_hierarchy_receipt.json').is_file():files['native_hierarchy_receipt']=root/'native_xschem'/'native_hierarchy_receipt.json'
    if native.get('comparison')=='EXACT_REAL_XSCHEM_HIERARCHY':
        files['native_xschem_top']=root/'native_xschem'/(top+'.sch')
        files['native_xschem_readback']=root/'native_xschem'/(native['wrapper']+'.spice')
    report=handoff_report(frozen)
    files['mapping_request']=root/'mapping_request.json';files['mapping_request'].write_text(json.dumps(report,indent=2),encoding='utf-8')
    return {'files':{k:str(p) for k,p in files.items()},'expanded_preview':result,'cell_views':views,'native_xschem_hierarchy':native,'hierarchy_handoff':report,'verification':frozen['verification']}


def handoff_report(frozen):
    g=frozen['hierarchy'];top=g['top']
    report={'source_sha256':frozen['source_sha256'],'top_cell':top,'scope':'REFERENCE_ONLY_UNRESOLVED' if g['unresolved_symbols_referenced'] else 'SELECTED_HIERARCHY_MAPPING_REQUIRED','selected_cells':list(g['cells']), 'excluded_cells':g['excluded_cells'],'unresolved_symbols':g['unresolved_symbols_referenced'],'native_virtuoso':'NOT_RUN','native_write':False,'native_netlist_sha256':digest(g['native_netlist']),'ordered_interfaces':{n:{'ports':c['ports'],'directions':c['directions'],'parameters':c['defaults']} for n,c in g['cells'].items()},'required':'Use actual native SpiceIn with fresh library; verify PDK mapping, all interfaces and native readback. Do not import the expanded preview instead.'}
    selectors={}
    for name,c in g['cells'].items():
        for d in c['rows']:
            if d['kind']=='x':continue
            key=d.get('model',d['kind']);q=selectors.setdefault(key,{'kind':d['kind'],'instances':[],'roles':list(d['pins']),'parameter_keys':[]})
            if q['kind']!=d['kind']:raise ValueError('Native mapping selector collision')
            q['instances'].append([name,d['name']]);q['parameter_keys']=sorted(set(q['parameter_keys'])|set(d['parameters'])|({'value'} if 'value'in d else set()))
    report['source_selectors']=selectors
    return report

def stage_guest(vm,frozen,source_path,mapping_path):
    report=handoff_report(frozen)
    if report['unresolved_symbols']:raise ValueError('Unresolved symbolic reference cannot be staged for native import')
    from .spicein_handoff import stage_exact_files
    return stage_exact_files(vm,report,frozen['hierarchy']['native_netlist'],source_path,mapping_path)

def compare_native_spice(frozen,readback):
    """Strict comparator for caller-provided SPICE export; not live OA proof.

    Require actual PININFO on every cell (never use expected directions as
    evidence), original names, ordered formal pin lists, instance identities,
    mapped models, parameters and exact D/G/S/B. Other dialects fail closed.
    """
    if frozen['hierarchy']['unresolved_symbols_referenced']:raise ValueError('Unresolved reference cannot be native-accepted')
    observed={};cell=None
    for line in readback.splitlines():
        t=line.strip().split()
        if not t:continue
        if t[0].lower()=='.subckt':cell=t[1] if len(t)>1 else None
        elif t[0].lower()=='.ends':cell=None
        elif t[0].lower()=='*.pininfo':
            if not cell or cell in observed:raise ValueError('Missing scope or duplicate readback PININFO')
            directions={}
            for p in t[1:]:
                if p.count(':')!=1:raise ValueError('Invalid readback PININFO')
                n,m=p.split(':')
                if n in directions or m not in ('I','O','B'):raise ValueError('Invalid readback direction')
                directions[n]=m
            observed[cell]=directions
    source=frozen['source'];actual=compile_source(**{**source,'netlist':readback,'port_directions':observed})
    expected=frozen['hierarchy']
    if actual['excluded_cells'] or set(actual['cells'])!=set(expected['cells']):raise ValueError('Native readback cell set differs')
    for n,e in expected['cells'].items():
        a=actual['cells'][n]
        for k in ('ports','directions','defaults'):
            if a[k]!=e[k]:raise ValueError(f'Native readback {n} {k} differs')
        if {r['name']:r for r in a['rows']}!={r['name']:r for r in e['rows']}:raise ValueError(f'Native readback {n} instance connectivity or values differ')
    return {'comparison':'EXACT_HIERARCHICAL_SPICE','cells':len(actual['cells']),'primitive_instances':len(actual['flat_mapping']),'source_sha256':frozen['source_sha256'],'native_virtuoso':'NOT_RUN','qualification':'Caller-supplied SPICE text comparison only; actual import, PDK mapping and schCheck require native evidence.'}

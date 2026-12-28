import asyncio
import json
import os
from pathlib import Path
import random
import tempfile
import unittest
from unittest.mock import patch
from cmoslab import confirmed_draw as F,hierarchical_draw as H,design as D
from cmoslab.synthesis import requirements
from cmoslab.derive_hierarchy import derive,compare_flat_to_hierarchy,UnsupportedTopology,load_design_hierarchy


def flat(family):
    req=requirements(family,family,1.8,None,None,None,None)
    candidate=D._candidate(req,family,'off',24,None)
    core=D.spice_core(candidate['spec'],family)
    ports={k:['vss' if n=='0' else n for n in ns] for k,ns in candidate['spec']['ports'].items()}
    return F.prepare(core,{'pmos':'pmos','nmos':'nmos'},ports)


class DeriveHierarchy(unittest.TestCase):
    def test_bijection_both_families(self):
        for family,n in [('dff',16),('div2',24)]:
            f=flat(family);h,p=derive(f,family)
            self.assertEqual(p['comparison'],'EXACT_ORIGINAL_FLAT_GRAPH');self.assertEqual(p['source_primitive_count'],n)
            self.assertEqual(p['terminal_count'],4*n);self.assertEqual(h['hierarchy']['unresolved_symbols_referenced'],[])
            self.assertEqual(set(p['expanded_to_source_net'].values()),set(p['source_to_expanded_net']))
            self.assertEqual({r['source_instance'] for r in p['instances']},{r['name'] for r in f['stage_spec']['devices']})
            self.assertEqual(H.compare_native_spice(h,h['hierarchy']['native_netlist'])['comparison'],'EXACT_HIERARCHICAL_SPICE')
            if family=='div2':
                self.assertEqual(set(h['hierarchy']['cells']),{'CMOS13_INV','CMOS13_TG','CMOS13_DFF','CMOS13_CLKBUF','cs_div2'})
                top=h['hierarchy']['cells']['cs_div2'];row=next(r for r in top['rows'] if r['name']=='XDFF')
                self.assertEqual(row['nodes'][0],row['nodes'][4])
    def test_independent_of_row_order_and_device_name(self):
        f=flat('div2');s=f['source'];rows=s['netlist'].splitlines();dev=[l for l in rows if l.startswith('M')]
        a=['Mrenamed_'+str(i)+' '+l.split(' ',1)[1] for i,l in enumerate(dev)];random.Random(17).shuffle(a)
        text='\n'.join([rows[0],rows[1],*a,rows[-1]])+'\n'
        renamed=F.prepare(text,s['model_types'],s['ports']);orig_h,orig_p=derive(f,'div2');h,p=derive(renamed,'div2')
        self.assertEqual(h,orig_h);self.assertEqual(p['source_primitive_count'],24)
        self.assertEqual(set(p['expanded_to_source_net'].values()),set(orig_p['expanded_to_source_net'].values()))
        self.assertNotEqual(p['flat_source_sha256'],orig_p['flat_source_sha256'])
    def test_reject_changed_polarity_ambiguous_pair_or_ground(self):
        f=flat('div2');s=f['source'];text=s['netlist']
        for bad in (text.replace('MT1N xm ck qb vss','MT1N xm ckn qb vss'),text.replace('MT1P xm ckn qb vdd','MT1P qb ckn xm vdd'),text.replace('MT1P xm ckn qb vdd','MT1P xm ckn qb vss'),text.replace('MT1P xm ckn qb vdd','MT1P xm ckn qb 0')):
            self.assertNotEqual(text,bad)
            with self.subTest(bad=bad):
                with self.assertRaises(UnsupportedTopology):derive(F.prepare(bad,s['model_types'],s['ports']),'div2')
        with self.assertRaises(UnsupportedTopology):derive(f,'dff')
    def test_parameter_change_same_topology_preserved(self):
        f=flat('div2');s=f['source'];rows=s['netlist'].splitlines();i=next(i for i,l in enumerate(rows) if l.startswith('MC3P '));rows[i]=rows[i].rsplit(' W=',1)[0]+' W=35u L=220n'
        changed=F.prepare('\n'.join(rows)+'\n',s['model_types'],s['ports']);h,p=derive(changed,'div2')
        r=next(x for x in p['instances'] if x['source_instance']=='MC3P');self.assertEqual(r['parameters'],{'w':'35u','l':'220n'})
        self.assertEqual(r['hierarchy_path'],['XCLK','XC3','MP'])
    def test_proof_rejects_tampered_source_and_mapping(self):
        f=flat('div2');h,p=derive(f,'div2');paths={tuple(x['hierarchy_path']):x['source_instance'] for x in p['instances']}
        bad=dict(paths);keys=list(bad);bad[keys[0]],bad[keys[1]]=bad[keys[1]],bad[keys[0]]
        with self.assertRaises(ValueError):compare_flat_to_hierarchy(f,h,bad)
        s=h['source'];wrong=H.prepare(**{**s,'netlist':s['netlist'].replace('XDFF qb ck ckn out qb','XDFF qb ck ckn qb out')})
        with self.assertRaises(ValueError):compare_flat_to_hierarchy(f,wrong,paths)
    def test_actual_generated_design_stage_proof_loader(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);d=D.design('dff',family='dff',search='off',output=root)
            p=d['hierarchy']['proof'];directory=Path(d['files']['core.sp']).parent
            hdir,h=load_design_hierarchy(root,directory,p['flat_source_sha256'],p['hierarchy_source_sha256'])
            self.assertEqual(hdir,directory/'derived_hierarchy')
            self.assertEqual(h['hierarchy']['top'],'cs_dff')
            if os.environ.get('CMOSLAB_TEST_XSCHEM'):
                self.assertEqual(d['hierarchy']['status'],'EXACT_NATIVE_XSCHEM_HIERARCHY')
                self.assertTrue(Path(d['files']['hierarchy_top.sch']).is_file())
            else:self.assertIn(d['hierarchy']['status'],('EXACT_FLAT_GRAPH_NATIVE_NOT_RUN','EXACT_NATIVE_XSCHEM_HIERARCHY'))
            with self.assertRaises(ValueError):load_design_hierarchy(root,'../outside',p['flat_source_sha256'],p['hierarchy_source_sha256'])
            with self.assertRaises(ValueError):load_design_hierarchy(root,directory,'wrong',p['hierarchy_source_sha256'])
            # An edit to the externally visible core source is never silently ignored.
            core=directory/'core.sp';original=core.read_text();core.write_text(original+'* edited\n')
            with self.assertRaisesRegex(ValueError,'Saved flat netlist changed'):load_design_hierarchy(root,directory,p['flat_source_sha256'],p['hierarchy_source_sha256'])
            core.write_text(original);proof_path=hdir/'original_flat_equivalence.json';data=json.loads(proof_path.read_text());data['instances'][0]['source_instance']='tampered';proof_path.write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError,'proof changed'):load_design_hierarchy(root,directory,p['flat_source_sha256'],p['hierarchy_source_sha256'])

import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from cmoslab.hierarchical_draw import prepare,build,compare_native_spice,stage_guest
from test_spicein_handoff import FakeGuest
from mcp import ClientSession,StdioServerParameters
from mcp.client.stdio import stdio_client
ROOT=Path(__file__).resolve().parents[1]
SOURCE='''* independently authored hierarchical two-inverter test
.SUBCKT inv A Y VDD VSS PARAMS: wp=2u wn=1u lch=180n
MP Y A VDD VDD pch w=wp l=lch
MN Y A VSS VSS nch w=wn l=lch
.ENDS inv
.SUBCKT top A Y VDD VSS PARAMS: width=3u
X1 A X VDD VSS inv wp=width wn=1u
X2 X Y VDD VSS inv wp=4u wn=2u
.ENDS top
.END
'''
MODELS={'pch':'pmos','nch':'nmos'}
PORTS={'inputs':['A'],'outputs':['Y'],'power':['VDD'],'ground':['VSS']}
DIRECTIONS={k:{'A':'I','Y':'O','VDD':'B','VSS':'B'} for k in ('top','inv')}
ARGS={'netlist':SOURCE,'model_types':MODELS,'ports':PORTS,'top':'top','port_directions':DIRECTIONS}

class Hierarchy(unittest.TestCase):
    def test_scope_and_order(self):
        f=prepare(**ARGS);g=f['hierarchy']
        self.assertEqual(len(g['flat_mapping']),4)
        self.assertEqual([x['resolved_parameters']['wp'] for x in g['calls'][1:]],['3u','4u'])
        self.assertEqual(g['flat_mapping'][0]['flat_pins']['d'],'X')
        self.assertEqual(g['flat_mapping'][2]['flat_pins']['g'],'X')
        self.assertEqual(g['cells']['inv']['ports'],['A','Y','VDD','VSS'])
        self.assertEqual(compare_native_spice(f,g['native_netlist'])['comparison'],'EXACT_HIERARCHICAL_SPICE')
    def test_strict_rejections(self):
        for wrong in (SOURCE.replace('inv wp=width','unknown wp=width'),SOURCE.replace('X1 A X VDD VSS','X1 A X VDD'),SOURCE.replace('wp=width','extra=3u'),SOURCE.replace('wp=width','wp=unbound'),SOURCE.replace('width=3u','width=width'),SOURCE.replace('X2 X Y VDD VSS inv wp=4u wn=2u','X2 X Y VDD VSS top width=4u'),SOURCE.replace('MN Y A','MN y A'),SOURCE.replace('X2 X Y','x1 X Y'),SOURCE+'.global VDD\n',SOURCE.replace('w=wn','w={wn+1}'),SOURCE.replace('VDD VSS inv wp=width','VDD VSS inv wp=width wp=4u')):
            with self.subTest(source=wrong):
                with self.assertRaises(ValueError):prepare(**{**ARGS,'netlist':wrong})
        with self.assertRaises(ValueError):prepare(**{**ARGS,'port_directions':{'top':DIRECTIONS['top']}})
    def test_readback_negative(self):
        f=prepare(**ARGS);s=f['hierarchy']['native_netlist']
        for wrong in (s.replace('*.PININFO A:I','*.PININFO A:O'),s.replace('*.PININFO A:I Y:O VDD:B VSS:B',''),s.replace('X1 A X VDD VSS','X1 X A VDD VSS'),s.replace('MP Y A VDD VDD','MP VDD A Y VDD'),s.replace('wp=width','wp=4u'),s.replace('.SUBCKT inv A Y','.SUBCKT inv Y A'),s.replace('MN','MN2')):
            with self.subTest(text=wrong):
                with self.assertRaises(ValueError):compare_native_spice(f,wrong)
    def test_local_nets_are_scoped(self):
        src=SOURCE.replace('MP Y A VDD VDD','MP Z A VDD VDD').replace('MN Y A VSS VSS nch w=wn l=lch','MN Z A VSS VSS nch w=wn l=lch\nR1 Z Y 5k')
        g=prepare(**{**ARGS,'netlist':src})['hierarchy']
        self.assertEqual({n['flat_net'] for n in g['net_mapping']},{'Z','X2/Z'})
    def test_ground_not_aliased(self):
        src=SOURCE.replace('MN Y A VSS VSS nch w=wn l=lch','MN Y A VSS VSS nch w=wn l=lch\nR1 VSS 0 5k')
        g=prepare(**{**ARGS,'netlist':src})['hierarchy'];self.assertIn(' VSS 0 5k',g['flat_netlist'])
    def test_symbolic_reference_refuses_native_staging(self):
        a={**ARGS,'netlist':SOURCE.replace('width=3u','width=REF_W'),'unresolved_symbols':['REF_W']};f=prepare(**a)
        self.assertEqual(f['hierarchy']['unresolved_symbols_used'],['REF_W'])
        vm=FakeGuest()
        with self.assertRaisesRegex(ValueError,'Unresolved'):stage_guest(vm,f,'no-file','no-map')
        self.assertFalse(vm.calls)
    def test_actual_draw_and_stage(self):
        f=prepare(**ARGS)
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)/'draw';r=build(**ARGS,expected_source_sha256=f['source_sha256'],destination=root)
            self.assertEqual(r['hierarchy_handoff']['selected_cells'],['inv','top'])
            self.assertEqual(r['cell_views']['inv']['template'],'conventional_inverter')
            self.assertEqual(r['cell_views']['top']['template'],'conventional_clock_chain')
            self.assertEqual(r['expanded_preview']['spicein_handoff']['scope'],'EXPANDED_PREVIEW_ONLY')
            self.assertNotIn('spicein',r['expanded_preview']['files'])
            if os.environ.get('CMOSLAB_TEST_XSCHEM'):
                self.assertEqual(r['expanded_preview']['verification']['xschem_netlist'],'EXACT')
                self.assertEqual(r['native_xschem_hierarchy']['comparison'],'EXACT_REAL_XSCHEM_HIERARCHY')
                self.assertTrue(Path(r['files']['native_xschem_top']).is_file())
            vm=FakeGuest();self.assertEqual(stage_guest(vm,f,r['files']['selected'],r['files']['mapping_request'])['guest_file_readback'],'EXACT_BYTES')
            Path(r['files']['selected']).write_text('tampered')
            with self.assertRaises(ValueError):stage_guest(FakeGuest(),f,r['files']['selected'],r['files']['mapping_request'])
            with self.assertRaises(ValueError):build(**ARGS,expected_source_sha256='wrong',destination=Path(td)/'bad')
    def test_no_false_logic_symbol_from_port_names(self):
        from cmoslab.hierarchy_views import export_cell_views
        a={**ARGS,'netlist':SOURCE.replace('MP Y A VDD VDD','MP Y Y VDD VDD')}
        f=prepare(**a)
        with tempfile.TemporaryDirectory() as td:
            result=export_cell_views(f,Path(td)/'views')
            self.assertEqual(result['inv']['template'],'generic')
            self.assertEqual(result['top']['template'],'generic')
    def test_overridden_unresolved_default_still_blocks_native(self):
        a={**ARGS,'netlist':SOURCE.replace('wp=2u','wp=REF_DEFAULT'),'unresolved_symbols':['REF_DEFAULT']};f=prepare(**a)
        self.assertFalse(f['hierarchy']['unresolved_symbols_used'])
        self.assertEqual(f['hierarchy']['unresolved_symbols_referenced'],['REF_DEFAULT'])
        with self.assertRaisesRegex(ValueError,'Unresolved'):stage_guest(FakeGuest(),f,'no-file','no-map')
    def test_actual_mcp(self):
        async def run():
            with tempfile.TemporaryDirectory() as td:
                params=StdioServerParameters(command=sys.executable,args=[str(ROOT/'server/serve_mcp.py')],env={**os.environ,'CMOSLAB_OUT':td})
                async with stdio_client(params) as (r,w):
                    async with ClientSession(r,w) as s:
                        await s.initialize()
                        f=json.loads((await s.call_tool('cmos_hierarchy_prepare',ARGS)).content[0].text)
                        ctx={'expected_source_sha256':f['source_sha256'],'output_name':'test'}
                        d=json.loads((await s.call_tool('cmos_hierarchy_draw',{**ARGS,**ctx})).content[0].text)
                        self.assertTrue(Path(d['files']['selected']).is_file())
                        if os.environ.get('CMOSLAB_TEST_XSCHEM'):
                            self.assertEqual(d['expanded_preview']['verification']['xschem_netlist'],'EXACT')
                            self.assertEqual(d['native_xschem_hierarchy']['comparison'],'EXACT_REAL_XSCHEM_HIERARCHY')
                        result=json.loads((await s.call_tool('cmos_hierarchy_compare_spice',{**ctx,'readback':f['hierarchy']['native_netlist']})).content[0].text)
                        self.assertEqual(result['comparison'],'EXACT_HIERARCHICAL_SPICE')
                        bad=(await s.call_tool('cmos_hierarchy_compare_spice',{**ctx,'readback':'not a netlist'})).content[0].text
                        self.assertIn('rejected',bad)
        asyncio.run(run())

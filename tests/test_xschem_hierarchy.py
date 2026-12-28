import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from cmoslab.hierarchical_draw import prepare
from cmoslab.hierarchy_views import export_cell_views
from cmoslab.xschem_hierarchy import export_native_hierarchy,_normalize_readback,_read_symbol
from test_hierarchical_draw import ARGS

# Independent example as emitted by the strict native hierarchy interface.
NATIVE='''**.subckt H A Y VDD VSS
*.ipin A
*.opin Y
*.iopin VDD
*.iopin VSS
XCMOS_ROOT A Y VDD VSS top
**.ends
.subckt top A Y VDD VSS width=3u
*.ipin A
*.opin Y
*.iopin VDD
*.iopin VSS
X1 A X VDD VSS inv wp=width wn=1u
X2 X Y VDD VSS inv wp=4u wn=2u
.ends
.subckt inv A Y VDD VSS wp=2u wn=1u lch=180n
*.ipin A
*.opin Y
*.iopin VDD
*.iopin VSS
MP Y A VDD VDD pch w=wp l=lch m=1
MN Y A VSS VSS nch w=wn l=lch m=1
.ends
.end
'''

class NativeHierarchy(unittest.TestCase):
    def test_strict_actual_netlist_compare(self):
        f=prepare(**ARGS);r=_normalize_readback(f,NATIVE,'H')
        self.assertEqual(r['comparison'],'EXACT_REAL_XSCHEM_HIERARCHY');self.assertEqual(r['cells'],2)
        for changed in (NATIVE.replace('wp=2u','wp=3u'),NATIVE.replace('X1 A X','X1 X A'),
                        NATIVE.replace('MP Y A VDD VDD','MP Y A VDD VSS'),NATIVE.replace('*.iopin VDD','*.ipin VDD'),
                        NATIVE.replace('.subckt inv A Y','.subckt inv Y A'),NATIVE.replace('wn=2u','wn=1u'),
                        NATIVE.replace('XCMOS_ROOT A Y','XCMOS_ROOT Y A'),NATIVE.replace('m=1','m=1 m=1'),
                        NATIVE.replace('MN Y A VSS VSS nch w=wn l=lch m=1','* MN IS MISSING !!!!'),
                        NATIVE+'.subckt extra Q\n.ends\n'):
            with self.subTest(changed=changed):
                with self.assertRaises(ValueError):_normalize_readback(f,changed,'H')
    def test_actual_symbol_order_and_directions(self):
        cell={'ports':['B','A'],'directions':{'B':'B','A':'I'}}
        data='B 5 -22.5 -2.5 -17.5 2.5 {name=A dir=in sim_pinnumber=2}\nB 5 17.5 -2.5 22.5 2.5 {name=B dir=inout sim_pinnumber=1}'
        pins,_=_read_symbol(data,cell);self.assertEqual(pins,{'A':(-20,0),'B':(20,0)})
        for wrong in (data.replace('dir=inout','dir=out'),data.replace('sim_pinnumber=1','sim_pinnumber=2'),data.replace('name=B','name=A')):
            with self.assertRaises(ValueError):_read_symbol(wrong,cell)
    def test_missing_xschem_never_claim_success(self):
        with tempfile.TemporaryDirectory() as td,patch('cmoslab.xschem_hierarchy.shutil.which',return_value=None):
            dst=Path(td)/'native';r=export_native_hierarchy(prepare(**ARGS),dst,Path(td)/'views')
            self.assertEqual(r['comparison'],'NOT_RUN');self.assertFalse(dst.exists())
    @unittest.skipUnless(os.environ.get('CMOSLAB_TEST_XSCHEM'),'real Xschem not configured')
    def test_real_hierarchical_symbol_and_port_readback(self):
        # Unusual ordered interface plus true B pin, two calls with different
        # actual bindings. A local resistor ensures repeated scope does not
        # collapse. This is not a synthetic native readback.
        source='''.subckt pass B A VDD VSS EN ENB params: wp=2u wn=1u lch=180n
MP B ENB A VDD pch w=wp l=lch
MN B EN A VSS nch w=wn l=lch
.ends pass
.subckt top OUT IN VDD VSS CK CKN
X1 X IN VDD VSS CK CKN pass wp=4u
X2 OUT X VDD VSS CKN CK pass wn=2u
.ends top
'''
        a={'netlist':source,'model_types':ARGS['model_types'],'ports':{'inputs':['IN','CK','CKN'],'outputs':['OUT'],'power':['VDD'],'ground':['VSS']},'top':'top','port_directions':{'pass':{'B':'B','A':'B','VDD':'B','VSS':'B','EN':'I','ENB':'I'},'top':{'OUT':'O','IN':'I','VDD':'B','VSS':'B','CK':'I','CKN':'I'}}}
        f=prepare(**a)
        with tempfile.TemporaryDirectory() as td:
            dst=Path(td);export_cell_views(f,dst/'views');r=export_native_hierarchy(f,dst/'native',dst/'views',executable=os.environ['CMOSLAB_TEST_XSCHEM'])
            self.assertEqual(r['comparison'],'EXACT_REAL_XSCHEM_HIERARCHY',r)
            self.assertTrue((dst/'native/pass.generated.sym.txt').is_file())
            self.assertIn('.subckt pass B A VDD VSS EN ENB',(dst/'native'/f"{r['wrapper']}.spice").read_text())
            self.assertEqual(r['expanded_primitives'],4)

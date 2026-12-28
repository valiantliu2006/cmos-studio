"""Check the packaged entry point with resolved template and literal fallback."""
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from mcp import ClientSession,StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT=Path(__file__).resolve().parents[1]

class ReleasePreview(unittest.TestCase):
    def test_built_marketplace_entrypoint_both_configurations(self):
        def resolve(value,replacements):
            for k,v in replacements.items():value=value.replace(k,v)
            self.assertNotIn("${",value)
            return value
        async def run():
            with tempfile.TemporaryDirectory() as tmp:
                for literal in (False,True):
                    dest=Path(tmp)/("literal" if literal else "template")
                    out=Path(tmp)/f"out{literal}"
                    cmd=[sys.executable,str(ROOT/"scripts/build_marketplace.py"),str(dest)]
                    if literal:cmd+=["--python-path",sys.executable]
                    subprocess.run(cmd,check=True,capture_output=True)
                    market=json.loads((dest/"marketplace.json").read_text())
                    plugin=dest/market["plugins"][0]["source"]
                    manifest=json.loads((plugin/".zcode-plugin/plugin.json").read_text())
                    self.assertEqual(market["plugins"][0]["version"],manifest["version"])
                    mcp=json.loads((plugin/manifest["mcpServers"]).read_text())["mcpServers"]["cmos-studio"]
                    self.assertEqual(mcp["command"],sys.executable if literal else "${user_config.python_path}")
                    replacements={"${user_config.python_path}":sys.executable,"${ZCODE_PLUGIN_ROOT}":str(plugin),
                                  "${ZCODE_PROJECT_DIR}":tmp,"${user_config.auto_expand}":"true"}
                    env={k:resolve(v,replacements) for k,v in mcp["env"].items()}
                    params=StdioServerParameters(command=resolve(mcp["command"],replacements),
                               args=[resolve(a,replacements) for a in mcp["args"]],
                               cwd=resolve(mcp["cwd"],replacements),env={**os.environ,**env,"CMOSLAB_OUT":str(out)})
                    async with stdio_client(params) as (read,write):
                        async with ClientSession(read,write) as session:
                            await session.initialize()
                            tools={t.name for t in (await session.list_tools()).tools}
                            self.assertIn("cmos_layout_plan",tools)
                            self.assertIn("cmos_native_schematic_dry_run",tools)
                            self.assertIn("cmos_gui_observe",tools)
                            self.assertNotIn("cmos_auto_physical_preview",tools)
                            self.assertNotIn("cmos_cursor_wire_step",tools)
                            self.assertIn("cmos_status",tools)
                            self.assertIn("cmos_design",tools)
                            self.assertIn("cmos_course",tools)
                            self.assertIn("cmos_divider_measure",tools)
                            self.assertIn("cmos_opamp_measure",tools)
                            self.assertIn("cmos_amplifier_measure",tools)
                            self.assertIn("cmos_divider_power_compare",tools)
                            self.assertTrue((plugin/"commands/course.md").is_file())
                            info=await session.call_tool("cmos_help",{"topic":"course"})
                            self.assertIn("cmos_course",info.content[0].text)
                            batch=await session.call_tool("cmos_course",{"experiment":"exp2","search":"off"})
                            self.assertFalse(batch.isError,batch.content[0].text)
                            lab=json.JSONDecoder().raw_decode(batch.content[0].text)[0]
                            self.assertEqual(lab["version"],manifest["version"])
                            self.assertTrue(Path(lab["review"]).exists())
                            self.assertFalse(lab["course_complete"])
                            self.assertEqual(lab["cases"][0]["family"],"miller")
                            self.assertIn(lab["cases"][0]["status"],("MODEL_TARGETS_MET","CANDIDATE_UNMET"))
                            details=json.loads(Path(lab["manifest"]).read_text())
                            case=details["cases"][0]
                            self.assertEqual(case["opamp_benches"]["status"],"TEMPLATES_PREPARED_NOT_SIMULATED")
                            self.assertEqual(case["fixture_views"]["closed"]["top_template"],"conventional_opamp_feedback")
                            if os.environ.get("CMOSLAB_TEST_XSCHEM"):
                                self.assertEqual(case["fixture_views"]["closed"]["native_xschem_hierarchy"],"EXACT_REAL_XSCHEM_HIERARCHY")
                            opamp=details["cases"][0]["check"]
                            self.assertEqual(opamp["sizing_profile"],"extended")
                            self.assertEqual(opamp["status"],"MODEL_TARGETS_MET")
                            self.assertEqual(opamp["model_crosscheck"]["status"],"CANDIDATE_UNMET")
                            self.assertEqual(opamp["model_crosscheck"]["model_card"]["name"],"smic018_tt")
                            self.assertFalse(opamp["model_crosscheck"]["check"]["metrics"]["open_bw_hz"]["met"])

                            quick=await session.call_tool("cmos_design",{"request":"共源放大器，负载5kΩ，增益>16dB","search":"off"})
                            self.assertFalse(quick.isError,quick.content[0].text)
                            fresh=json.JSONDecoder().raw_decode(quick.content[0].text)[0]
                            self.assertTrue(Path(fresh["files"]["index.html"]).exists())
                            self.assertEqual(fresh["verification"]["source_terminals"],16)
                            self.assertEqual(fresh["course_benches"]["status"],"TEMPLATES_PREPARED_NOT_SIMULATED")
                            self.assertTrue(Path(fresh["files"]["course_bench_output_z.sp"]).is_file())
                            status=await session.call_tool("cmos_status",{})
                            self.assertFalse(status.isError)
                            self.assertTrue(status.content[0].text.strip())
                            self.assertIn("mcp==1.29.0",(plugin/"requirements.txt").read_text())
                            spec=json.loads((plugin/"viewer/fixtures/exp1_common_source.json").read_text())
                            result=await session.call_tool("cmos_layout_plan",{"spec":spec,"output_name":"package"})
                            self.assertFalse(result.isError)
                            payload=json.loads(result.content[0].text)
                            self.assertEqual(payload["verification"]["source_terminal_map"],"EXACT")
                            self.assertTrue(Path(payload["review"]).exists())
                            self.assertIn("wired_rail_ports",payload["metrics"])
                            # The pre-existing marketplace fixture has a different
                            # stage partition. Verify the compact reference template
                            # through the same actual packaged stdio entrypoint.
                            from stage_fixtures import amp
                            compact=await session.call_tool("cmos_layout_plan",{"spec":amp("cs"),"output_name":"compact"})
                            self.assertFalse(compact.isError)
                            result2=json.loads(compact.content[0].text)
                            self.assertEqual(result2["verification"]["source_terminal_map"],"EXACT")
                            self.assertEqual(result2["metrics"]["wired_rail_ports"],2)
                            from test_confirmed_draw import INV,MODELS,PORTS
                            args={"netlist":INV,"model_types":MODELS,"ports":PORTS}
                            frozen=await session.call_tool("cmos_netlist_drawing_prepare",args)
                            data=json.loads(frozen.content[0].text)
                            drawing=await session.call_tool("cmos_confirmed_netlist_draw",{**args,
                                 "expected_source_sha256":data["source_sha256"],"output_name":"netlist_first"})
                            r3=json.loads(drawing.content[0].text)
                            self.assertTrue(Path(r3["files"]["xschem"]).is_file())
                            self.assertTrue(Path(r3["files"]["spicein"]).is_file())
                            self.assertEqual(r3["verification"]["native_virtuoso"],"NOT_RUN")
                            self.assertIn(r3["verification"]["xschem_netlist"],("EXACT","NOT_RUN"))
                            if os.environ.get("CMOSLAB_TEST_XSCHEM"):
                                self.assertEqual(r3["verification"]["xschem_netlist"],"EXACT")
                            from test_hierarchical_draw import ARGS
                            frozen=json.loads((await session.call_tool('cmos_hierarchy_prepare',ARGS)).content[0].text)
                            ctx={'expected_source_sha256':frozen['source_sha256'],'output_name':'hierarchy'}
                            drawn=json.loads((await session.call_tool('cmos_hierarchy_draw',{**ARGS,**ctx})).content[0].text)
                            self.assertEqual(drawn['cell_views']['top']['template'],'conventional_clock_chain')
                            self.assertTrue(Path(drawn['files']['selected']).is_file())
                            if os.environ.get('CMOSLAB_TEST_XSCHEM'):
                                self.assertEqual(drawn['expanded_preview']['verification']['xschem_netlist'],'EXACT')
                                self.assertEqual(drawn['native_xschem_hierarchy']['comparison'],'EXACT_REAL_XSCHEM_HIERARCHY')
                                self.assertTrue(Path(drawn['files']['native_xschem_top']).is_file())
                            checked=json.loads((await session.call_tool('cmos_hierarchy_compare_spice',{**ctx,'readback':frozen['hierarchy']['native_netlist']})).content[0].text)
                            self.assertEqual(checked['comparison'],'EXACT_HIERARCHICAL_SPICE')
                            self.assertIn("cmos_design_hierarchy_stage_guest",tools)
                            self.assertIn("cmos_design_hierarchy_compare_spice",tools)
                            # Exercise the actual *requirement* entrypoint to
                            # derive a hierarchy without manually authored coordinates.
                            generated=await session.call_tool('cmos_design',{'request':'下降沿 D 触发器','family':'dff','search':'off'})
                            self.assertFalse(generated.isError,generated.content[0].text)
                            gd=json.JSONDecoder().raw_decode(generated.content[0].text)[0]
                            proof=gd['hierarchy']['proof'];self.assertEqual(proof['comparison'],'EXACT_ORIGINAL_FLAT_GRAPH')
                            self.assertEqual(proof['terminal_count'],64)
                            if os.environ.get('CMOSLAB_TEST_XSCHEM'):
                                self.assertEqual(gd['hierarchy']['status'],'EXACT_NATIVE_XSCHEM_HIERARCHY')
                            self.assertTrue(Path(gd['files']['hierarchy.sp']).is_file())
                            args={'directory':str(Path(gd['files']['core.sp']).parent),'expected_flat_sha256':proof['flat_source_sha256'],'expected_hierarchy_source_sha256':proof['hierarchy_source_sha256']}
                            got=json.loads((await session.call_tool('cmos_design_hierarchy_compare_spice',{**args,'readback':Path(gd['files']['hierarchy.sp']).read_text()})).content[0].text)
                            self.assertEqual(got['comparison'],'EXACT_HIERARCHICAL_SPICE')
                            denied=(await session.call_tool('cmos_design_hierarchy_stage_guest',{**args,'expected_flat_sha256':'wrong'})).content[0].text
                            self.assertIn('Confirmed flat digest changed',denied)
                            self.assertTrue(result2["conventional_audit"]["all_boundary_ports_wired"])
        asyncio.run(run())

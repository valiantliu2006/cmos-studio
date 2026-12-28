"""Reproduce independently authored synthetic auto-placement cases and previews."""
from pathlib import Path
import sys
import argparse
import json
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/"tests")]
from test_physical_auto import inputs
from stage_fixtures import chain,spec,tg,amp,div
from cmoslab.physical_place import plan,audit_auto
from cmoslab.physical_plan import svg,review_html

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,required=True,help="new output directory (must not exist)")
    args=parser.parse_args();p=args.out;p.mkdir(parents=True,exist_ok=False)
    cases={"INV":chain(1),"TG":spec([("tg",tg("T","A","B","EN","ENB"),
                ["A","EN","ENB"],["B"])],["A","EN","ENB"],["B"]),
           **{"EXP1_"+k:amp(k) for k in ("cs","cg","sf","cascode")},
           "EXP2":json.loads((ROOT/"viewer/fixtures/exp2_two_stage_opamp.json").read_text()),
           "EXP3":div(),"CHAIN24":chain(24),"FEEDBACK8":chain(8,True)}
    metrics={}
    for name,s in cases.items():
        t,c,l=inputs(s);start=time.monotonic()
        budget=2 if name in ("CHAIN24","FEEDBACK8") else 5
        r=plan(s,t,c,l,budget);q=r["physical"]
        assert audit_auto(s,t,c,l,r)==q["verification"]
        item={"input":s,"technology":t,"master_choices":c,"port_layers":l,"result":r}
        f=p/(name+".json");f.write_text(json.dumps(item,indent=2))
        x=json.loads(f.read_text())
        assert audit_auto(x["input"],x["technology"],x["master_choices"],x["port_layers"],x["result"])==q["verification"]
        drawing=svg(s,t,r["placement"],r["ports"],r["bounds"],q,r["rail_trunks"])
        f.with_suffix(".svg").write_text(drawing)
        f.with_suffix(".html").write_text(review_html(drawing,q,t))
        metrics[name]={**q["verification"],"devices":len(s["devices"]),"bounds_dbu":r["bounds"],
                      "placement_optimization":r["placement_optimization"],"seconds":round(time.monotonic()-start,3)}
        print(name,metrics[name],flush=True)
    (p/"measurements.json").write_text(json.dumps(metrics,indent=2))
    (p/"index.html").write_text("<!doctype html><meta charset=utf-8><title>CMOS Studio synthetic automatic placement</title>"
        "<h1>Synthetic automatic placement — not a PDK</h1><p>DRC/LVS/PEX not run. Each link shows actual audited metal, not a label-only schematic.</p><ul>"+
        "".join(f'<li><a href="{name}.html">{name}</a> · <a href="{name}.json">JSON evidence</a></li>' for name in cases)+"</ul>")

if __name__=="__main__":main()

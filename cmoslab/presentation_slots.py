"""Topological small-circuit presentation layouts.

Exact role/net matching is required before a template is selected.
Coordinates are logical grid positions only; no native symbol or PDK claims.
"""
from __future__ import annotations

def port_sides(pins):
    """Recognize only explicit complete conventional interface signatures.
    This is a drawing-side hint, not a claim about a native CDF pin direction.
    Unrecognized signatures fall back to explicitly supplied stage ports.
    """
    roles={r.lower():r for r in pins}
    if len(roles)!=len(pins):return {}
    signatures=[
      ({"a","y","vdd","vss"},{"a"},{"y"},{"vdd"},{"vss"}),
      ({"a","b","en","enb","vdd","vss"},{"a","en","enb"},{"b"},{"vdd"},{"vss"}),
      ({"d","ck","ckn","q","qbar","vdd","vss"},{"d","ck","ckn"},{"q","qbar"},{"vdd"},{"vss"}),
      ({"clk_bias","out","vdd","vss"},{"clk_bias"},{"out"},{"vdd"},{"vss"}),
      ({"clk","out","vdd","vss"},{"clk"},{"out"},{"vdd"},{"vss"}),
      ({"vinp","vinn","vout","vb","vdd","vss"},{"vinp","vinn"},{"vout","vb"},{"vdd"},{"vss"}),
      ({"vinp","vinn","out","vb","vdd","vss"},{"vinp","vinn"},{"out","vb"},{"vdd"},{"vss"}),
      ({"vin_p","vin_n","vout","vspply_p","vspply_n","vref"},{"vin_p","vin_n","vref"},{"vout"},{"vspply_p"},{"vspply_n"}),
      ({"in","out","outb","vdd","vss"},{"in"},{"out","outb"},{"vdd"},{"vss"}),
    ]
    for sig,l,r,t,b in signatures:
        if set(roles)==sig:
            return {roles[k]:side for side,ks in (("left",l),("right",r),("top",t),("bottom",b)) for k in ks}
    return {}


def choose(devs,ports,owner,extent,stage_order=None):
    """Return exact recognized layout, otherwise None. No instance-name inference."""
    short=max((len(str(n)) for d in devs for n in d.ports.values()),default=0)
    if short>14 or any(len(d.name)>18 for d in devs) or len(ports["ground"])!=1:return None
    if len(ports["power"])>1:return None
    v=ports["power"][0] if ports["power"] else None
    g=ports["ground"][0]
    mos=[d for d in devs if d.kind in ("nmos","pmos")]
    r=[d for d in devs if d.kind=="R"];c=[d for d in devs if d.kind=="C"]
    def unique(xs):
        return xs[0] if len(xs)==1 else None
    def rbetween(a,b):
        return unique([d for d in r if d.ports=={"a":a,"b":b}])
    def horizontal(d,left="a"):
        if d is None:return None
        from dataclasses import replace
        return replace(d,source={**d.source,"_presentation_horizontal":left})
    def finish(name,entries,width,height):
        if any(d is None for d,x,y in entries) or len(entries)!=len(devs) or {d.name for d,x,y in entries}!={d.name for d in devs}:return None
        if len({(x,y) for d,x,y in entries})!=len(entries):return None
        return name,{d.name:(d,x,y) for d,x,y in entries},width,height
    # Divider RF testbench ports: preserve independent local bias and core
    # supplies as internal nets, never alias or add external supply ports.
    if v is None:
        def roles(d):return {k.lower():n for k,n in d.ports.items()}
        block=unique([d for d in devs if d.kind=="subckt" and set(roles(d))=={"clk_bias","out","vdd","vss"}])
        rf=unique([d for d in devs if d.kind=="subckt" and set(roles(d))=={"plus","minus"}])
        if block is None or rf is None or len(devs)!=9 or len(r)!=3 or len(c)!=2:return None
        op,rp=roles(block),roles(rf)
        clk,out,core=op["clk_bias"],op["out"],op["vdd"]
        if op["vss"]!=g or rp["minus"]!=g or ports["outputs"]!=[out]:return None
        ci=unique([d for d in c if d.ports=={"a":rp["plus"],"b":clk}])
        cl=unique([d for d in c if d.ports=={"a":out,"b":g}])
        up=unique([d for d in r if d.ports["b"]==clk])
        down=rbetween(clk,g)
        rr=unique([d for d in r if d.ports["b"]==core])
        if None in (ci,cl,up,down,rr):return None
        vb=unique([d for d in devs if d.kind=="V" and d.ports=={"a":up.ports["a"],"b":g}])
        vc=unique([d for d in devs if d.kind=="V" and d.ports=={"a":rr.ports["a"],"b":g}])
        return finish("rf_divider_bench",[(rf,15,30),(horizontal(ci),31,30),(up,47,15),(down,47,45),
               (vb,26,46),(vc,64,15),(horizontal(rr),82,15),(block,80,33),(cl,104,45)],119,60)

    # A transmission-gate latch is detected from its two real TGs and
    # inverter chain; repeated names or a similar drawing alone don't qualify.
    if all(d.kind=="subckt" for d in devs) and len(devs) in (4,8):
        def roles(d):return {k.lower():n for k,n in d.ports.items()}
        entries=[];valid=True
        stage_order=stage_order or sorted(set(owner.values()))
        for j,sid in enumerate(stage_order):
            group=[d for d in devs if owner[d.name]==sid]
            tg=[d for d in group if set(roles(d))=={"a","b","en","enb","vdd","vss"}]
            inv=[d for d in group if set(roles(d))=={"a","y","vdd","vss"}]
            if len(tg)!=2 or len(inv)!=2 or any(roles(d)["vdd"]!=v or roles(d)["vss"]!=g for d in group):
                valid=False;break
            node=roles(tg[0])["b"]
            if roles(tg[1])["b"]!=node:valid=False;break
            i1=unique([d for d in inv if roles(d)["a"]==node])
            if i1 is None:valid=False;break
            i2=unique([d for d in inv if d!=i1 and roles(d)["a"]==roles(i1)["y"]])
            if i2 is None:valid=False;break
            fb=unique([d for d in tg if roles(d)["a"]==roles(i2)["y"]])
            if fb is None:valid=False;break
            forward=next(d for d in tg if d!=fb)
            if roles(forward)["en"]!=roles(fb)["enb"] or roles(forward)["enb"]!=roles(fb)["en"]:
                valid=False;break
            x=20+j*62
            entries.extend([(forward,x,25),(i1,x+18,25),(i2,x+36,25),(fb,x+18,44)])
        if valid:
            match=finish("tg_latches",entries,20+(len(stage_order)-1)*62+51,61)
            if match:return match

    # Single-ended, AC-coupled resistor-biased common-source, common-gate,
    # source follower, or stacked cascode. All named rails remain distinct.
    if (len(mos) in (1,2) and all(d.kind=="nmos" and d.ports["b"]==g for d in mos)
            and len(c)==2 and len(devs)==len(mos)+len(r)+2
            and len(ports["inputs"])==len(ports["outputs"])==1):
        vin,vout=ports["inputs"][0],ports["outputs"][0]
        cin=unique([d for d in c if d.ports["a"]==vin])
        cout=unique([d for d in c if d.ports["b"]==vout])
        if cin is None or cout is None or cin==cout:return None
        out=cout.ports["a"];inn=cin.ports["b"];load=rbetween(vout,g)
        if load is None:return None
        if len(mos)==1:
            m=mos[0];gate,drain,source=(m.ports[k] for k in ("g","d","s"))
            rb1,rb2=rbetween(v,gate),rbetween(gate,g)
            if None in (rb1,rb2):return None
            rd=None if drain==v else rbetween(v,drain)
            rs=None if source==g else rbetween(source,g)
            if drain!=v and rd is None or source!=g and rs is None:return None
            if inn==gate and out==drain and rd and source==g:kind="common_source"
            elif inn==gate and out==source and drain==v and rs:kind="source_follower"
            elif inn==source and out==drain and rd and rs:kind="common_gate"
            else:return None
            # Signal paths left-to-right; align bias-divider midpoint with
            # gate, drain load above MOS, source load below MOS.
            x0,xb,xm,xc,xl=14,29,46,63,78
            y=29;oy=21 if out==drain else 37;iy=29 if inn==gate else 37
            e=[(cin,x0,iy),(rb1,xb,15),(rb2,xb,43),(m,xm,y),(cout,xc,oy),(load,xl,43)]
            if rd:e.append((rd,xm,14))
            if rs:e.append((rs,xm,44))
            return finish(kind,e,92,58)
        bottom=unique([d for d in mos if d.ports["s"]==g])
        if bottom is None:return None
        top=unique([d for d in mos if d!=bottom and d.ports["s"]==bottom.ports["d"]])
        if top is None or inn!=bottom.ports["g"] or out!=top.ports["d"]:return None
        b1,b2=rbetween(v,bottom.ports["g"]),rbetween(bottom.ports["g"],g)
        t1,t2=rbetween(v,top.ports["g"]),rbetween(top.ports["g"],g)
        rd=rbetween(v,out)
        return finish("cascode",[(cin,13,45),(b1,29,29),(b2,29,58),
            (t1,45,15),(t2,45,40),(rd,63,14),(top,63,29),(bottom,63,45),
            (cout,79,21),(load,94,55)],108,72)
    # NMOS differential pair with PMOS active mirror, NMOS tail and bias,
    # and complementary second-stage branch with explicit R-C compensation.
    if len(mos)==8 and len(r)==len(c)==1 and len(devs)==10 and len(ports["outputs"])==1:
        out=ports["outputs"][0]
        ns=[d for d in mos if d.kind=="nmos" and d.ports["b"]==g]
        ps=[d for d in mos if d.kind=="pmos" and d.ports["b"]==v and d.ports["s"]==v]
        if len(ns)!=5 or len(ps)!=3:return None
        no=unique([d for d in ns if d.ports["d"]==out and d.ports["s"]==g])
        po=unique([d for d in ps if d.ports["d"]==out])
        if no is None or po is None:return None
        vb=no.ports["g"];n2=po.ports["g"]
        bias=unique([d for d in ns if d!=no and d.ports["d"]==d.ports["g"]==vb and d.ports["s"]==g])
        right=unique([d for d in ns if d.ports["d"]==n2 and d.ports["g"] in ports["inputs"]])
        if bias is None or right is None:return None
        tailnet=right.ports["s"]
        left=unique([d for d in ns if d!=right and d.ports["s"]==tailnet and d.ports["g"] in ports["inputs"]])
        tail=unique([d for d in ns if d.ports["d"]==tailnet and d.ports["g"]==vb and d.ports["s"]==g])
        if left is None or tail is None or tailnet==g:return None
        n1=left.ports["d"]
        pl=unique([d for d in ps if d.ports["d"]==d.ports["g"]==n1])
        pr=unique([d for d in ps if d.ports["d"]==n2 and d.ports["g"]==n1])
        rz,cc=r[0],c[0]
        if rz.ports["a"]!=n2 or rz.ports["b"]!=cc.ports["a"] or cc.ports["b"]!=out:return None
        return finish("miller_differential",[(bias,15,50),(pl,36,17),(pr,55,17),
               (left,36,34),(right,55,34),(tail,45,50),(po,77,17),(no,77,50),
               (rz,96,26),(cc,96,41)],113,64)
    # Op-amp testbenches: exact full pin-set plus explicit external
    # feedback resistances and optional current bias/load. Left input,
    # right output, physical upper/lower supply, no inferred electrical pins.
    u=unique([d for d in devs if d.kind=="subckt"])
    if u and port_sides(u.ports) and len(mos)==0:
        pp={k.lower():n for k,n in u.ports.items()}
        if "vinp" in pp: vp,vn,vo=pp["vinp"],pp["vinn"],pp["vout"] if "vout" in pp else pp["out"]
        elif "vin_p" in pp:vp,vn,vo=pp["vin_p"],pp["vin_n"],pp["vout"]
        else:return None
        if "vb" in pp:
            bias_i=unique([d for d in devs if d.kind=="I" and d.ports=={"a":v,"b":pp["vb"]}])
            load_c=unique([d for d in c if d.ports=={"a":vo,"b":g}])
            if bias_i is None or load_c is None:return None
        else:bias_i=load_c=None
        if len(r)==3:
            rp=unique([d for d in r if d.ports["b"]==vp and d.ports["a"] in ports["inputs"]])
            rn=unique([d for d in r if d.ports["b"]==vn and d.ports["a"] in ports["inputs"]])
            rf=rbetween(vo,vn)
            if None in (rp,rn,rf):return None
            entries=[(horizontal(rp),26,35),(horizontal(rn),26,25),(horizontal(rf,"b"),53,14),(u,57,32)]
            if bias_i:entries.extend([(bias_i,76,18),(load_c,82,44)])
            return finish("opamp_feedback",entries,99,58)
        if not r and bias_i and load_c and vp in ports["inputs"] and vn in ports["inputs"]:
            return finish("opamp_open_test",[(u,40,29),(bias_i,62,15),(load_c,70,43)],85,56)
    return None

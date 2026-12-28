"""Parse non-executable OA/SKILL capture records, compile exact schematic snapshot.

No CAD or SKILL evaluator; source authenticity and live CAD checks remain NOT_RUN.
The parser is intentionally scalar-only. Reject unsupported data rather than
repair, infer electrical identity, or claim a faithful redraw.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path

from .native_schematic import SCHEMA, canonical, digest, source_spec

MAX_BYTES = 16 * 1024 * 1024
MAX_ELEMENTS = 1_000_000
ORIENT = {
    "R0": (1,0,0,1), "R90": (0,-1,1,0), "R180": (-1,0,0,-1),
    "R270": (0,1,-1,0), "MX": (1,0,0,-1), "MY": (-1,0,0,1),
    "MXR90": (0,1,1,0), "MYR90": (0,-1,-1,0),
}


class CaptureError(ValueError):
    pass


def need(condition, msg):
    if not condition:
        raise CaptureError(msg)


def read_literals(raw: bytes):
    """A tiny, bounded parser for lists, quoted strings, integers, nil/t only.

    No symbols, quote expressions, reader macros, eval, file references,
    callable forms, or permissive recovery. An incomplete stream cannot pass.
    """
    need(isinstance(raw,bytes) and 0<len(raw)<=MAX_BYTES,"Capture size outside bound")
    try: text=raw.decode("utf-8",errors="strict")
    except UnicodeError as exc: raise CaptureError("Capture must be valid UTF-8") from exc
    i=0; tokens=0
    def ws():
        nonlocal i
        while i<len(text) and text[i] in " \t\r\n": i+=1
    def item(depth=0):
        nonlocal i,tokens
        ws(); tokens+=1
        need(tokens<=MAX_ELEMENTS and depth<=24,"Capture nesting or element limit")
        need(i<len(text),"Truncated capture")
        c=text[i];i+=1
        if c=='(':
            vals=[]
            while True:
                ws();need(i<len(text),"Unclosed list")
                if text[i]==')':
                    i+=1;return vals
                vals.append(item(depth+1))
        if c=='"':
            chars=[]
            while i<len(text):
                c=text[i];i+=1
                if c=='"': return "".join(chars)
                if c=='\\':
                    need(i<len(text),"Unfinished string escape")
                    esc=text[i];i+=1
                    escapes={'"':'"','\\':'\\','n':'\n','r':'\r','t':'\t'}
                    need(esc in escapes,"Unsupported string escape")
                    c=escapes[esc]
                need(c!='\x00',"NUL in capture")
                chars.append(c)
            raise CaptureError("Unclosed string")
        start=i-1
        while i<len(text) and text[i] not in " ()\t\r\n": i+=1
        atom=text[start:i]
        if atom=="nil": return None
        if atom=="t": return True
        if re.fullmatch(r"[+-]?[0-9]{1,20}",atom):return int(atom)
        raise CaptureError("Unsupported unquoted atom")
    records=[]
    while True:
        ws()
        if i==len(text): break
        record=item()
        need(isinstance(record,list) and bool(record),"Expected literal record list")
        records.append(record)
    return records


def seq(x,field):
    # SKILL prints the empty list as nil.
    if x is None:return []
    need(isinstance(x,list),f"{field}: expected list")
    return x


def fixed(x,n,field):
    need(isinstance(x,list) and len(x)==n,f"{field}: wrong record width")
    return x


def name(x,field):
    need(isinstance(x,str) and bool(x) and x==x.strip() and
         all(ord(c)>=32 and ord(c)!=127 for c in x),f"{field}: invalid exact name")
    return x


def integer(x,field,positive=False):
    need(type(x) is int and abs(x)<10**12 and (not positive or x>0),f"{field}: invalid integer")
    return x


def point(x,field):
    return [integer(v,field) for v in fixed(x,2,field)]


def bbox(x,field,optional=False):
    if x is None and optional:return None
    a,b=map(lambda p:point(p,field),fixed(x,2,field))
    need(a[0]<=b[0] and a[1]<=b[1],f"{field}: reversed bbox")
    return [a,b]


def transform_bbox(rect,orient,origin,master_dbu,source_dbu):
    """Exact rational DBU conversion and OA orthogonal transform.

    Orientation is applied before translation, including mirror then rotate.
    Fractional source DBU is refused; never snap a pin onto a different net.
    """
    need(orient in ORIENT,"Unknown orientation")
    a,b,c,d=ORIENT[orient]
    ratio=Fraction(source_dbu,master_dbu)
    coords=[]
    for x in (rect[0][0],rect[1][0]):
        for y in (rect[0][1],rect[1][1]):
            u=(a*x+b*y)*ratio+origin[0]
            v=(c*x+d*y)*ratio+origin[1]
            need(u.denominator==v.denominator==1,"Transformed pin off source DBU grid")
            coords.append((int(u),int(v)))
    return [[min(p[i] for p in coords) for i in (0,1)],
            [max(p[i] for p in coords) for i in (0,1)]]


def scalar(record,field):
    kind,v=fixed(record,2,field)
    if kind=="nil":need(v is None,f"{field}: invalid nil")
    elif kind=="true":need(v is True,f"{field}: invalid true")
    elif kind=="string":need(isinstance(v,str),f"{field}: invalid string")
    elif kind=="integer":
        need(isinstance(v,str) and re.fullmatch(r"[+-]?\d{1,20}",v),f"{field}: invalid integer literal")
        v=str(int(v))
    elif kind=="float":
        need(isinstance(v,str) and len(v)<=40 and
             re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?",v),
             f"{field}: bad float literal")
        try:
            f=Decimal(v)
            need(f.is_finite() and abs(f.adjusted())<=324,f"{field}: out of range float")
        except InvalidOperation as exc:raise CaptureError(f"{field}: bad float") from exc
        # Preserve the precise decimal string supplied (17 digits); not evaluated.
    elif kind=="unsupported":
        raise CaptureError(f"{field}: native type unsupported ({v})")
    else:raise CaptureError(f"{field}: unknown scalar kind")
    return {"kind":kind,"value":v}


def properties(rows,field,cdf=False):
    out={}
    for r in seq(rows,field):
        r=fixed(r,4 if cdf else 3,field)
        n=name(r[0],field+" property")
        need(n not in out,f"{field}: duplicate property {n}")
        declared=name(r[1],field+" declared type")
        need(declared.lower() not in ("netset","netexpr") and n.lower()!="netexpr",
             f"{field}: inherited netSet/netExpr unsupported")
        data={"declared_type":declared,
              "stored":scalar(r[2],field+" "+n)}
        if cdf:data["default"]=scalar(r[3],field+" "+n+" default")
        out[n]=data
    return out


def figures(rows,field,transform=None):
    out=[]
    for typ,local,transformed in (fixed(r,3,field) for r in seq(rows,field)):
        figure={"object_type":name(typ,field+" object"),
                "local_bbox":bbox(local,field+" local bbox")}
        if transform is None:
            need(transformed is None,f"{field}: unexpected transformed bbox")
        else:
            figure["source_bbox"]=bbox(transformed,field+" source bbox")
            need(transform_bbox(figure["local_bbox"],*transform)==figure["source_bbox"],
                 f"{field}: OA and independent bbox transform mismatch")
        out.append(figure)
    return sorted(out,key=canonical)


def parse_capture(raw):
    records=read_literals(raw)
    need(len(records)>=2,"Missing start/end records")
    head=fixed(records[0],12,"header")
    magic,version,lib,cell,view,typ,mode,modified,unit,dbu,counts,props=head
    need(magic=="CMOS_OA_CAPTURE" and type(version)is int and version==1,"Unknown capture version")
    need(view=="schematic" and typ=="schematic" and mode=="r" and modified is None,
         "Source must be saved read-only schematic")
    source={"library":name(lib,"library"),"cell":name(cell,"cell"),"view":view}
    unit=name(unit,"source user units");dbu=integer(dbu,"source DBU/UU",True)
    counts=[integer(c,"count") for c in fixed(counts,3,"counts")]
    need(all(c>=0 for c in counts),"Invalid counts")
    need(records[-1]==["END",counts],"Missing or mismatched complete END record")
    nets={};ports={};instances={}
    for r in records[1:-1]:
        tag=r[0]
        if tag=="NET":
            _,n,signal,bits,pr=fixed(r,5,"net")
            n=name(n,"net");need(n not in nets,"Duplicate net")
            need(type(bits)is int and bits==1,f"{n}: bus/bundle not supported")
            nets[n]={"signal_type":name(signal,"net signal type"),"properties":properties(pr,n+" net properties")}
        elif tag=="PORT":
            _,n,direction,net,figs,expr,pr=fixed(r,7,"port")
            n=name(n,"port");need(n not in ports,"Duplicate port")
            need(expr is None,f"{n}: inherited port expression unsupported")
            ports[n]={"name":n,"direction":name(direction,"port direction"),
                      "net":name(net,n+" port net"),"figures":figures(figs,n+" port geometry"),
                      "properties":properties(pr,n+" port properties") }
            need(bool(ports[n]["figures"]),f"{n}: missing port figure")
        elif tag=="INSTANCE":
            (_,n,purpose,master,mu,md,mb,origin,orient,mag,ib,pin_term,pin_net,
             mts,its,pr,cdf,mp,bits)=fixed(r,19,"instance")
            n=name(n,"instance");need(n not in instances,"Duplicate instance")
            need(type(bits)is int and bits==1,f"{n}: iterated instance unsupported")
            ml,mc,mv,mt=fixed(master,4,n+" master")
            master={"library":name(ml,"master library"),"cell":name(mc,"master cell"),
                    "view":name(mv,"master view"),"type":name(mt,"master type")}
            mu=name(mu,"master user units");md=integer(md,"master DBU/UU",True)
            need(mu==unit,f"{n}: master/source unit mismatch")
            origin=point(origin,n+" origin");name(orient,n+" orientation")
            need(orient in ORIENT,f"{n}: unsupported orientation")
            mag=scalar(mag,n+" magnification")
            need(mag["kind"] in ("integer","float") and Decimal(mag["value"])==1,
                 f"{n}: nonunit magnification unsupported")
            terms={};conns={}
            for tm,d,f,expr,prmt in (fixed(x,5,n+" master term") for x in seq(mts,n+" master terminals")):
                tm=name(tm,"native terminal");need(tm not in terms,f"{n}: duplicate master term")
                need(expr is None,f"{n}.{tm}: inherited terminal expression unsupported")
                terms[tm]={"direction":name(d,"terminal direction"),
                           "figures":figures(f,n+"."+tm,(orient,origin,md,dbu)),
                           "properties":properties(prmt,n+"."+tm+" master terminal properties")}
                need(bool(terms[tm]["figures"]),f"{n}.{tm}: missing pin figure")
            for it,tm,net in (fixed(x,3,n+" instance term") for x in seq(its,n+" instance terms")):
                it=name(it,"instance term");tm=name(tm,"master term")
                need(it==tm and it in terms and it not in conns,f"{n}: mismatch/duplicate instance terminal")
                conns[it]=name(net,n+"."+it+" net (unconnected rejected)")
            purpose=name(purpose,n+" purpose") if purpose is not None else None
            is_pin=pin_term is not None or pin_net is not None or purpose=="pin"
            if is_pin:
                need(pin_term is not None and pin_net is not None,
                     f"{n}: inconsistent native pin instance")
                pin_term=name(pin_term,n+" port identity");pin_net=name(pin_net,n+" port net")
                need(all(v==pin_net for v in conns.values()),f"{n}: pin instance net differs")
            else:
                need(bool(terms) and set(terms)==set(conns),f"{n}: missing master/instance terminal")
            cs,cp=fixed(cdf,2,n+" CDF")
            need(cs in ("present","absent"),f"{n}: unknown CDF status")
            need(cs=="present" or not cp,f"{n}: inconsistent CDF absence")
            instances[n]={"name":n,"purpose":purpose,"master":master,
                "master_user_units":mu,"master_dbu_per_uu":md,
                "master_bbox":bbox(mb,n+" master bbox",optional=True),
                "origin":origin,"orientation":orient,"magnification":mag,
                "instance_bbox":bbox(ib,n+" instance bbox",optional=True),
                "pin_term":pin_term,"pin_net":pin_net,
                "master_terms":terms,"connections":conns,
                "stored_properties":properties(pr,n+" stored properties"),
                "cdf_status":cs,"cdf_properties":properties(cp,n+" CDF properties",True),
                "master_properties":properties(mp,n+" master properties")}
        else:raise CaptureError("Unknown record type")
    need([len(instances),len(ports),len(nets)]==counts,"Capture record counts mismatch")
    need(bool(instances),"Empty instance set")
    all_referenced=set()
    for p in ports.values():
        need(p["net"] in nets,f"{p['name']}: port references unknown net")
        all_referenced.add(p["net"])
    for i in instances.values():
        all_referenced.update(i["connections"].values())
        if i["pin_term"] is not None:
            need(i["pin_term"] in ports and ports[i["pin_term"]]["net"]==i["pin_net"],
                 f"{i['name']}: native pin does not match declared port")
            all_referenced.add(i["pin_net"])
        need(all(v in nets for v in i["connections"].values()),f"{i['name']}: unknown net")
    need(set(nets)==all_referenced,"Unreferenced/floating native net; do not silently drop")
    data={"schema":"cmos-oa-readonly-capture-v1","source":source,
          "units":{"user_units":unit,"dbu_per_uu":dbu},"source_properties":properties(props,"cellview properties"),
          "nets":nets,"ports":ports,"instances":instances,"counts":counts}
    return data


def raw_sha(raw):return hashlib.sha256(raw).hexdigest()


def master_key(m): return (m["library"],m["cell"],m["view"])


def mapping_template(data):
    """One explicit master mapping per exact library/cell/view, no name guessing."""
    masters={}
    for i in data["instances"].values():
        if i["pin_term"] is not None:continue
        k=master_key(i["master"])
        terms=set(i["master_terms"])
        if k in masters:
            need(set(masters[k]["roles"])==terms,f"Master {k}: variant terminal change unsupported")
        else:
            masters[k]={"master":dict(zip(("library","cell","view"),k)), "kind":None,
                        "roles":{n:None for n in sorted(terms)}}
    return {"capture_sha256":digest(data),"masters":[masters[k] for k in sorted(masters)],
            "ports":{n:None for n in sorted(data["ports"])}}


def compile_snapshot(data,mapping):
    template=mapping_template(data)
    need(isinstance(mapping,dict) and set(mapping)==set(template),"Mapping fields mismatch")
    need(mapping["capture_sha256"]==template["capture_sha256"],"Mapping capture digest mismatch")
    supplied={}
    for m in seq(mapping["masters"],"master mappings"):
        need(isinstance(m,dict) and set(m)=={"master","kind","roles"},"Invalid master mapping")
        need(isinstance(m["master"],dict) and set(m["master"])=={"library","cell","view"},"Invalid master ref")
        k=master_key(m["master"])
        need(k not in supplied,"Duplicate master mapping")
        supplied[k]=m
    expect={master_key(x["master"]):x for x in template["masters"]}
    need(set(supplied)==set(expect),"Master mapping coverage mismatch")
    for k,m in supplied.items():
        need(isinstance(m["roles"],dict) and set(m["roles"])==set(expect[k]["roles"]),
             "Native terminal mapping coverage mismatch")
        name(m["kind"],"explicit device kind")
        for role in m["roles"].values():name(role,"explicit canonical role")
        need(len(set(m["roles"].values()))==len(m["roles"]),"Duplicate canonical role")
    need(isinstance(mapping["ports"],dict) and set(mapping["ports"])==set(data["ports"]),
         "Exact native port mapping coverage mismatch")
    ports={k:[] for k in ("inputs","outputs","power","ground")}
    for n,p in sorted(data["ports"].items()):
        side=mapping["ports"][n]
        need(isinstance(side,str) and side in ports,f"{n}: missing/invalid port category")
        # For signal ports, do not map an input as an output (or vice versa).
        if data["nets"][p["net"]]["signal_type"] in ("supply","ground"):
            need(side==("power" if data["nets"][p["net"]]["signal_type"]=="supply" else "ground"),
                 f"{n}: native power/ground type conflicts")
        if side in ("inputs","outputs"):
            need(p["direction"]==("input" if side=="inputs" else "output"),
                 f"{n}: signal direction mismatch; bidirectional staging unsupported")
        ports[side].append({"name":n,"net":p["net"]})
    instances=[]
    for n,i in sorted(data["instances"].items()):
        if i["pin_term"] is not None:continue
        m=supplied[master_key(i["master"])]
        instances.append({"name":n,"kind":m["kind"],"master":m["master"],
            "terminals":[{"name":t,"role":m["roles"][t],"net":net}
                         for t,net in sorted(i["connections"].items())],
            "parameters":{"stored_properties":i["stored_properties"],"cdf_status":i["cdf_status"],
                          "cdf_properties":i["cdf_properties"],"master_properties":i["master_properties"]}})
    snapshot={"schema":SCHEMA,"source":data["source"],"instances":instances,"ports":ports}
    # Validate v1 electrical schema and exact supported kind in actual renderer
    # on the caller's eventual stages. We validate shape here independently:
    from .stage_render import validate
    # A temporary single group avoids guessing the user's signal hierarchy.
    # Does not generate a diagram or write any native cell.
    spec,_=source_spec(snapshot,[{"id":"source","devices":[i["name"] for i in instances],
                                   "inputs":[],"outputs":[]}])
    validate(spec)
    return snapshot


def electrical_identity(data):
    """Native visible identities, ignoring only source cell ref and placement.

    Same master, original port/pin names, direction, net names, all captured
    stored/CDF/master/cellview properties required. Master-local geometry retained.
    Source-coordinate geometry and orientation intentionally change in redraw.
    """
    inst={}
    for n,i in data["instances"].items():
        terms={k:{"direction":t["direction"],"properties":t["properties"],
                  "figures":sorted([{a:b for a,b in f.items() if a!="source_bbox"}
                                   for f in t["figures"]],key=canonical)}
               for k,t in i["master_terms"].items()}
        inst[n]={k:v for k,v in i.items() if k not in ("origin","orientation","instance_bbox","master_terms")}
        inst[n]["master_terms"]=terms
    return {"units":data["units"],"source_properties":data["source_properties"],"nets":data["nets"],
            "ports":{n:{k:v for k,v in p.items() if k!="figures"} for n,p in data["ports"].items()},
            "instances":inst,"counts":data["counts"]}


def compare(source,target,expected_source_sha,expected_target):
    need(digest(source)==expected_source_sha,"Source capture digest mismatch")
    need(target["source"]==expected_target,"Target cell identity mismatch")
    need(source["source"]!=target["source"],"Target cannot be original source")
    a,b=electrical_identity(source),electrical_identity(target)
    diffs=[k for k in a if a[k]!=b[k]]
    return {"status":"MATCH_CAPTURED_IDENTITIES" if not diffs else "MISMATCH",
            "different_fields":diffs,"source_capture_sha256":digest(source),
            "target_capture_sha256":digest(target),"source_identity_sha256":digest(a),
            "target_identity_sha256":digest(b),"source":source["source"],"target":target["source"],
            "native_write":False,"schCheck":"NOT_RUN","spectre":"NOT_RUN","drc":"NOT_RUN",
            "lvs":"NOT_RUN","pex":"NOT_RUN","hierarchical_switch_binding":"NOT_RUN","live_source_verified":False}


def inspect(raw):
    data=parse_capture(raw)
    return {"capture":data,"capture_sha256":digest(data),"raw_sha256":raw_sha(raw),
            "mapping_template":mapping_template(data),"scope":"CALLER_SUPPLIED_NOT_LIVE_VERIFIED",
            "native_write":False,"hierarchical_switch_binding":"NOT_RUN","native_exporter_execution":"NOT_RUN"}


def _load_json(path):
    def pairs(rows):
        data={}
        for k,v in rows:
            need(k not in data,"Duplicate JSON key")
            data[k]=v
        return data
    return json.loads(Path(path).read_text(encoding="utf-8"),object_pairs_hook=pairs,
                      parse_constant=lambda v:(_ for _ in ()).throw(CaptureError("Nonfinite JSON")))


def _write_new(path,payload):
    with Path(path).open("xb") as stream:
        stream.write(canonical(payload)+b"\n")


def main(argv=None):
    cli=argparse.ArgumentParser(description=__doc__)
    sub=cli.add_subparsers(dest="command",required=True)
    p=sub.add_parser("inspect");p.add_argument("capture");p.add_argument("--out",required=True)
    p=sub.add_parser("compile");p.add_argument("capture");p.add_argument("mapping");p.add_argument("--out",required=True)
    p=sub.add_parser("compare");p.add_argument("source");p.add_argument("target")
    p.add_argument("--source-sha256",required=True);p.add_argument("--target-ref",required=True)
    p.add_argument("--out",required=True)
    args=cli.parse_args(argv)
    try:
        def raw(path):
            with Path(path).open("rb") as stream:return stream.read(MAX_BYTES+1)
        if args.command=="inspect":payload=inspect(raw(args.capture))
        elif args.command=="compile":
            data=parse_capture(raw(args.capture));snap=compile_snapshot(data,_load_json(args.mapping))
            payload={"source_snapshot":snap,"source_sha256":digest(snap),"capture_sha256":digest(data)}
        else:
            payload=compare(parse_capture(raw(args.source)),parse_capture(raw(args.target)),
                            args.source_sha256,_load_json(args.target_ref))
        _write_new(args.out,payload)
        if payload.get("status")=="MISMATCH":return 2
        return 0
    except (ValueError,OSError,TypeError,KeyError) as exc:
        print(f"Native capture rejected: {exc}")
        return 1


if __name__=="__main__":raise SystemExit(main())

"""Topology-proven, textbook-style schematic skeletons.

Only exact role/net signatures qualify. The authoring grammar binds every
route to actual source terminals (including D/S and body); it does not infer
or rewrite any electrical connection. Geometry is a read-only preview.
"""
from collections import defaultdict
from dataclasses import replace

from .presentation_slots import choose


class Skeleton:
    def __init__(self, name, devs, width, height):
        self.name, self.devs, self.width, self.height = name, devs, width, height
        self.slots, self.boundaries, self.paths = {}, {}, []
        self.named_nets=set()
    def put(self, d, x, y, orientation=None):
        if orientation:
            d=replace(d,source={**d.source,"_conventional_orientation":orientation})
        self.slots[d.name]=(d,x,y)
    def port(self, role, net, x, y):
        self.boundaries[role,net]=(x,y)
    def path(self, net, *points):
        self.paths.append((net,points))
    def complete(self):
        return set(self.slots)=={d.name for d in self.devs}


def build(devs, ports, owner, order):
    if len(ports["power"])==2 and len(ports["ground"])==1:
        return rf_network_fixture(devs,ports)
    if not ports["power"] and len(ports["ground"])==1:
        old=choose(devs,ports,owner,45,order)
        if old and old[0]=="rf_divider_bench":
            return rf_bench(devs,ports)
    if len(ports["power"])!=1 or len(ports["ground"])!=1:
        return None
    v,g=ports["power"][0],ports["ground"][0]
    p=[d for d in devs if d.kind=="pmos"]
    n=[d for d in devs if d.kind=="nmos"]
    def one(xs):
        return xs[0] if len(xs)==1 else None
    def get(kind,a,b):
        return one([d for d in devs if d.kind==kind and d.ports=={"a":a,"b":b}])
    # Standalone complementary inverter, same gate and joined drain.
    if len(devs)==len(p)+len(n)==2 and len(p)==len(n)==1:
        mp,mn=p[0],n[0]
        if (mp.ports["b"],mn.ports["b"])!=(v,g):return None
        if (mp.ports["s"],mn.ports["s"])==(v,g) and mp.ports["g"]==mn.ports["g"] and mp.ports["d"]==mn.ports["d"] and ports["inputs"]==[mp.ports["g"]] and ports["outputs"]==[mp.ports["d"]]:
            a,y=mp.ports["g"],mp.ports["d"]
            s=Skeleton("conventional_inverter",devs,44,46)
            s.put(mp,23,13);s.put(mn,23,33)
            s.port("inputs",a,5,23);s.port("outputs",y,38,23)
            s.port("power",v,10,4);s.port("ground",g,10,42)
            s.path(v,(10,4),(23,4),(23,9));s.path(v,(27,13),(31,13),(31,4),(23,4))
            s.path(g,(10,42),(23,42),(23,37));s.path(g,(27,33),(31,33),(31,42),(23,42))
            s.path(a,(5,23),(13,23),(13,13),(19,13));s.path(a,(13,23),(13,33),(19,33))
            s.path(y,(23,17),(23,29));s.path(y,(23,23),(38,23))
            return s
        # TG: both actual source/drain channel endpoints must be the same
        # unordered pair. Orient each independently, never swap pin roles.
        if len(ports["outputs"])==1 and len(ports["inputs"])==3:
            b=ports["outputs"][0]
            channels={mp.ports["s"],mp.ports["d"]}
            if channels=={mn.ports["s"],mn.ports["d"]} and b in channels and len(channels)==2:
                a=next(iter(channels-{b}))
                ep,en=mp.ports["g"],mn.ports["g"]
                if set(ports["inputs"])!={a,ep,en}:return None
                s=Skeleton("conventional_transmission_gate",devs,57,53)
                # Upper PMOS: gate upward; lower NMOS: gate downward.
                s.put(mp,28,18,("horizontal",a,"up"))
                s.put(mn,28,34,("horizontal",a,"down"))
                s.port("inputs",a,5,26);s.port("outputs",b,51,26)
                s.port("inputs",ep,12,5);s.port("inputs",en,12,47)
                s.port("power",v,33,22);s.port("ground",g,33,30)
                s.path(a,(5,26),(17,26),(17,18),(24,18));s.path(a,(17,26),(17,34),(24,34))
                s.path(b,(51,26),(39,26),(39,18),(32,18));s.path(b,(39,26),(39,34),(32,34))
                s.path(ep,(12,5),(28,5),(28,14));s.path(en,(12,47),(28,47),(28,38))
                # Real, short body-port connections inside the parallel pair.
                s.path(v,(28,22),(33,22));s.path(g,(28,30),(33,30))
                return s
    if all(d.kind=="subckt" for d in devs):
        divider=divider_blocks(devs,ports,v,g)
        if divider is not None:return divider
    chain=clock_chain(devs,ports,p,n,v,g)
    if chain is not None:return chain
    if len(devs)==24 and len(p)==len(n)==12:
        core=flat_divider_core(devs,ports,p,n,v,g)
        if core is not None:return core
    if len(devs) in (8,16) and len(p)==len(n)==len(devs)//2:
        flat=flat_latches(devs,ports,p,n,v,g)
        if flat is not None:return flat
    old=choose(devs,ports,owner,45,order)
    if old is None:return None
    family,slots,_,_=old
    if family in ("opamp_feedback","opamp_open_test"):
        return opamp_bench(devs,ports,v,g,family)
    if family=="tg_latches":
        return hierarchical_latches(devs,ports,owner,order,v,g)
    if family in ("common_source","common_gate","source_follower"):
        m=n[0];gate,drain,source=(m.ports[k] for k in ("g","d","s"))
        vin,vout=ports["inputs"][0],ports["outputs"][0]
        inn=source if family=="common_gate" else gate
        out=source if family=="source_follower" else drain
        cin,cout=get("C",vin,inn),get("C",out,vout)
        rb1,rb2=get("R",v,gate),get("R",gate,g)
        rd,rs=get("R",v,drain),get("R",source,g)
        load=get("R",vout,g)
        s=Skeleton("conventional_"+family,devs,100,61)
        xg,xm,xl=23,51,84
        if family=="common_gate":xg=15
        s.put(rb1,xg,13);s.put(rb2,xg,45)
        s.put(m,xm,28)
        if rd:s.put(rd,xm,13)
        if rs:s.put(rs,xm,45)
        oy=36 if out==source else 20
        iy=36 if inn==source else 28
        icx=34 if family=="common_gate" else 10
        ix=26 if family=="common_gate" else 4
        s.put(cin,icx,iy,("horizontal","a"))
        s.put(cout,66,oy,("horizontal","a"))
        s.put(load,xl,45)
        s.port("power",v,xg,4);s.port("ground",g,xg,56)
        s.port("inputs",vin,ix,iy);s.port("outputs",vout,95,oy)
        s.path(v,(xg,4),(xm,4),(xm,9 if rd else 24));s.path(v,(xg,4),(xg,9))
        s.path(g,(xg,56),(xl,56),(xl,49));s.path(g,(xg,49),(xg,56))
        s.path(g,(xm,49 if rs else 32),(xm,56))
        # Current divider's tap is physically connected to the insulated gate.
        s.path(gate,(xg,17),(xg,41));s.path(gate,(xg,28),(xm-4,28))
        s.path(vin,(ix,iy),(icx-4,iy))
        s.path(inn,(icx+4,iy),(xg if inn==gate else xm,iy))
        if rd:s.path(drain,(xm,17),(xm,24))
        if rs:s.path(source,(xm,32),(xm,41))
        s.path(out,(xm,oy),(62,oy))
        s.path(vout,(70,oy),(95,oy));s.path(vout,(xl,oy),(xl,41))
        if source==g:s.path(g,(xm+4,28),(xm+7,28),(xm+7,36),(xm,36))
        return s if s.complete() else None
    if family=="cascode":
        m1=one([d for d in n if d.ports["s"]==g])
        m2=one([d for d in n if d!=m1 and d.ports["s"]==m1.ports["d"]])
        vg,vb=m1.ports["g"],m2.ports["g"]
        vd,vx=m2.ports["d"],m1.ports["d"]
        vi,vo=ports["inputs"][0],ports["outputs"][0]
        s=Skeleton("conventional_cascode",devs,109,82)
        for d,x,y in [(get("R",v,vg),22,29),(get("R",vg,g),22,64),
                      (get("R",v,vb),40,13),(get("R",vb,g),40,40),
                      (get("R",v,vd),62,13),(m2,62,29),(m1,62,49),
                      (get("R",vo,g),96,61)]:
            s.put(d,x,y)
        s.put(get("C",vi,vg),10,49,("horizontal","a"))
        s.put(get("C",vd,vo),79,20,("horizontal","a"))
        s.port("inputs",vi,4,49);s.port("outputs",vo,104,20)
        s.port("power",v,22,4);s.port("ground",g,22,75)
        s.path(v,(22,25),(22,4),(62,4),(62,9));s.path(v,(40,4),(40,9))
        s.path(g,(22,68),(22,75),(96,75),(96,65));s.path(g,(62,53),(62,75))
        s.path(vi,(4,49),(6,49));s.path(vg,(14,49),(58,49));s.path(vg,(22,33),(22,60))
        s.path(vb,(40,17),(40,36));s.path(vb,(40,29),(58,29))
        s.path(vd,(62,17),(62,25));s.path(vd,(62,20),(75,20))
        s.path(vx,(62,33),(62,45));s.path(vo,(83,20),(104,20));s.path(vo,(96,20),(96,57))
        s.path(g,(66,49),(69,49),(69,58),(62,58))
        # Upper bulk & lower upper-bias-divider endpoint use explicit VSS
        # labels to avoid crossing the independently wired lower gate.
        return s
    if family=="miller_differential":
        # The prior topology matcher proved the exact mirror/tail/second
        # stage signature. Identify each branch by its actual terminal nets.
        out=ports["outputs"][0]
        no=one([d for d in n if d.ports["d"]==out]);po=one([d for d in p if d.ports["d"]==out])
        vb,n2=no.ports["g"],po.ports["g"]
        right=one([d for d in n if d.ports["d"]==n2 and d.ports["g"] in ports["inputs"]])
        tailnet=right.ports["s"]
        left=one([d for d in n if d!=right and d.ports["s"]==tailnet])
        n1=left.ports["d"]
        pl=one([d for d in p if d.ports["d"]==n1]);pr=one([d for d in p if d.ports["d"]==n2])
        tail=one([d for d in n if d.ports["d"]==tailnet])
        bias=one([d for d in n if d.ports["g"]==d.ports["d"]==vb])
        rz=one([d for d in devs if d.kind=="R"]);cc=one([d for d in devs if d.kind=="C"])
        s=Skeleton("conventional_miller_differential",devs,116,75)
        s.named_nets.add(vb)
        for d,x,y,o in [(bias,15,56,None),(pl,36,20,("mirror",)),(pr,60,20,None),
                        (left,36,38,None),(right,60,38,("mirror",)),(tail,48,56,None),
                        (po,91,20,None),(no,91,56,None),(rz,80,30,None),(cc,80,45,None)]:
            s.put(d,x,y,o)
        s.port("power",v,15,5);s.port("ground",g,15,68)
        s.port("inputs",vb,4,48);s.port("inputs",left.ports["g"],8,38)
        s.port("inputs",right.ports["g"],74,38);s.port("outputs",out,108,38)
        s.path(v,(15,5),(99,5))
        for x in (36,60,91):s.path(v,(x,5),(x,16))
        for x,k in ((32,28),(64,68),(95,99)):s.path(v,(x,20),(k,20),(k,5))
        s.path(g,(15,60),(15,68),(99,68))
        for x in (48,91):s.path(g,(x,60),(x,68))
        for x,k in ((19,23),(52,55),(95,99)):s.path(g,(x,56),(k,56),(k,68))
        s.path(n1,(36,24),(36,34));s.path(n1,(36,27),(44,27),(44,20),(40,20));s.path(n1,(44,20),(56,20))
        s.path(n2,(60,24),(60,34));s.path(n2,(60,26),(80,26),(80,20),(87,20))
        s.path(left.ports["g"],(8,38),(32,38));s.path(right.ports["g"],(64,38),(74,38))
        s.path(tailnet,(36,42),(36,46),(60,46),(60,42));s.path(tailnet,(48,46),(48,52))
        s.path(vb,(4,48),(8,48),(8,56),(11,56));s.path(vb,(8,48),(15,48),(15,52));s.path(vb,(15,48),(26,48),(26,56),(44,56))
        s.path(rz.ports["b"],(80,34),(80,41))
        s.path(out,(91,24),(91,52));s.path(out,(91,38),(108,38));s.path(out,(80,49),(91,49))
        # Differential pair bulks remain explicit local VSS labels; second
        # stage VB is a short same-name label, not an invented feedback line.
        return s
    return None


def flat_latches(devs,ports,ps,ns,v,g):
    """Match exact complementary primitive pairs, then latch signal/feedback."""
    invs=[]; tgs=[]
    for p in ps:
        if p.ports["b"]!=v: return None
        matches=[]
        for n in ns:
            if n.ports["b"]!=g:continue
            if p.ports["s"]==v and n.ports["s"]==g and p.ports["d"]==n.ports["d"] and p.ports["g"]==n.ports["g"]:
                matches.append(("inv",p,n))
            elif {p.ports["s"],p.ports["d"]}=={n.ports["s"],n.ports["d"]} and p.ports["s"]!=p.ports["d"] and p.ports["g"]!=n.ports["g"]:
                matches.append(("tg",p,n))
        if len(matches)!=1:return None
        kind,p,n=matches[0];(invs if kind=="inv" else tgs).append((p,n))
    if len({n.name for _,n in invs+tgs})!=len(ns):return None
    def channel(t):return {t[0].ports["s"],t[0].ports["d"]}
    def gate(t):return t[0].ports["g"],t[1].ports["g"]
    def io(i):return i[0].ports["g"],i[0].ports["d"]
    solutions=[]
    for x in ports["inputs"]:
        def visit(data,ii,tt,path):
            if not ii and not tt:
                if set(ports["inputs"])=={x,*gate(path[0][0])} and set(ports["outputs"]) <= set((io(path[-1][1])[1],io(path[-1][2])[1])) and io(path[-1][2])[1] in ports["outputs"]:
                    solutions.append((x,path))
                return
            for f in tt:
                if data not in channel(f):continue
                xm=next(iter(channel(f)-{data}))
                for a in ii:
                    if io(a)[0]!=xm:continue
                    for b in ii:
                        if b==a or io(b)[0]!=io(a)[1]:continue
                        q=io(b)[1]
                        for r in tt:
                            if r==f or channel(r)!={q,xm} or gate(r)!=gate(f)[::-1]:continue
                            visit(q,[i for i in ii if i not in (a,b)],[t for t in tt if t not in (f,r)],path+[(f,a,b,r)])
        visit(x,invs,tgs,[])
    if len(solutions)!=1:return None
    data,latches=solutions[0]
    s=Skeleton("conventional_flat_latches",devs,92+(len(latches)-1)*86,96)
    s.port("inputs",data,4,36)
    for k,(f,i1,i2,fb) in enumerate(latches):
        off=86*k
        def pt(x,y):return (x+off,y)
        def path(net,*points):s.path(net,*(pt(*xy) for xy in points))
        xm,bmid=io(i1);_,q=io(i2)
        left=data if k==0 else io(latches[k-1][2])[1]
        # Direct switch channels on two parallel horizontal tracks.
        for pair,xx,yy,left_net in ((f,18,36,left),(fb,43,72,xm)):
            a,b=pair
            s.put(a,xx+off,yy-8,("horizontal",left_net,"up"))
            s.put(b,xx+off,yy+8,("horizontal",left_net,"down"))
            lnet=left_net;rnet=next(iter(channel(pair)-{lnet}))
            path(lnet,(xx-11,yy),(xx-11,yy-8),(xx-4,yy-8));path(lnet,(xx-11,yy),(xx-11,yy+8),(xx-4,yy+8))
            path(rnet,(xx+11,yy),(xx+11,yy-8),(xx+4,yy-8));path(rnet,(xx+11,yy),(xx+11,yy+8),(xx+4,yy+8))
        for pair,x in ((i1,43),(i2,66)):
            a,b=pair;inn,out=io(pair)
            s.put(a,x+off,26);s.put(b,x+off,46)
            path(inn,(x-8,36),(x-8,26),(x-4,26));path(inn,(x-8,36),(x-8,46),(x-4,46))
            path(out,(x,30),(x,42))
            # Body real connections with local supply rails at top and
            # bottom. Across units the rails keep exact same names.
            path(v,(x,22),(x,16),(x+7,16),(x+7,26),(x+4,26))
            path(g,(x,50),(x,56),(x+7,56),(x+7,46),(x+4,46))
        path(v,(43,16),(66,16));path(g,(43,56),(66,56))
        # Main path, feedback return and the two inverter junctions.
        if k==0:path(left,(4,36),(7,36))
        else:s.path(left,(off-8,36),(off+7,36))
        path(xm,(29,36),(35,36));path(xm,(32,36),(32,72))
        path(bmid,(43,36),(58,36))
        path(q,(66,36),(78,36),(78,72),(54,72))
        if k==0:
            # External clock/supply boundary ports physically join the first
            # actual transistor pins; remaining controls carry exact labels.
            ep,en=gate(f)
            s.named_nets.update((ep,en))
            s.port("inputs",ep,5,12);s.port("inputs",en,5,54)
            path(ep,(5,12),(18,12),(18,24));path(en,(5,54),(18,54),(18,48))
            s.port("power",v,35,8);path(v,(35,8),(43,8),(43,16))
            s.port("ground",g,54,58);path(g,(54,56),(54,58))
        if k==len(latches)-1:
            s.port("outputs",q,85+off,36);path(q,(78,36),(85,36))
            if bmid in ports["outputs"]:
                s.port("outputs",bmid,51+off,33);path(bmid,(51,36),(51,33))
    return s

def hierarchical_latches(devs,ports,owner,order,v,g):
    s=Skeleton("conventional_hierarchical_latches",devs,80+(len(order)-1)*70,62)
    def pin(d,r):return next(n for k,n in d.ports.items() if k.lower()==r)
    def unique(seq):
        seq=list(seq);return seq[0] if len(seq)==1 else None
    prev=None
    for i,sid in enumerate(order):
        x=70*i
        local=[d for d in devs if owner[d.name]==sid]
        tg=[d for d in local if set(k.lower() for k in d.ports)=={"a","b","en","enb","vdd","vss"}]
        inv=[d for d in local if set(k.lower() for k in d.ports)=={"a","y","vdd","vss"}]
        if len(tg)!=2 or len(inv)!=2:return None
        xm=pin(tg[0],"b")
        i1=unique(d for d in inv if pin(d,"a")==xm)
        if i1 is None:return None
        qbar=pin(i1,"y")
        i2=unique(d for d in inv if d!=i1 and pin(d,"a")==qbar)
        if i2 is None:return None
        q=pin(i2,"y");fb=unique(d for d in tg if pin(d,"a")==q)
        if fb is None:return None
        f=next(d for d in tg if d!=fb);data=pin(f,"a")
        if prev is not None and prev!=data:return None
        for d,xx,yy,o in [(f,18,24,("logic_tg",False)),(i1,38,24,("logic_inv",)),(i2,58,24,("logic_inv",)),(fb,38,45,("logic_tg",True))]:
            s.put(d,xx+x,yy,o)
        s.named_nets.update((pin(f,"en"),pin(f,"enb")))
        def path(n,*points):s.path(n,*((xx+x,yy) for xx,yy in points))
        if i==0:
            if set(ports["inputs"])!={data,pin(f,"en"),pin(f,"enb")}:return None
            s.port("inputs",data,4,24);path(data,(4,24),(13,24))
            s.port("inputs",pin(f,"en"),5,8);path(pin(f,"en"),(5,8),(16,8),(16,20))
            s.port("inputs",pin(f,"enb"),5,38);path(pin(f,"enb"),(5,38),(16,38),(16,28))
            s.port("power",v,21,5);path(v,(21,5),(21,20))
            s.port("ground",g,21,38);path(g,(21,28),(21,38))
        else:
            s.path(data,(x-3,24),(x+13,24))
        path(xm,(23,24),(33,24));path(xm,(28,24),(28,45),(33,45))
        path(qbar,(43,24),(53,24))
        path(q,(63,24),(67,24),(67,45),(43,45))
        if i==len(order)-1:
            if set(ports["outputs"])-{q,qbar} or q not in ports["outputs"]:return None
            s.port("outputs",q,x+74,24);path(q,(67,24),(74,24))
            if qbar in ports["outputs"]:
                s.port("outputs",qbar,x+49,15);path(qbar,(49,24),(49,15))
        prev=q
    return s

def clock_chain(devs,ports,ps,ns,v,g):
    if len(devs) not in (1,2,3,4,6,8) or len(ports["inputs"])!=1:return None
    blocks=all(d.kind=="subckt" for d in devs)
    pairs=[]
    if blocks:
        for d in devs:
            r={k.lower():n for k,n in d.ports.items()}
            if set(r)!={"a","y","vdd","vss"} or (r["vdd"],r["vss"])!=(v,g):return None
            pairs.append((r["a"],r["y"],[d]))
    else:
        if len(ps)!=len(ns) or len(devs)!=len(ps)+len(ns) or len(ps)<2:return None
        used=set()
        for p in ps:
            if p.ports["s"]!=v or p.ports["b"]!=v:return None
            matches=[n for n in ns if n.ports["s"]==n.ports["b"]==g and n.ports["d"]==p.ports["d"] and n.ports["g"]==p.ports["g"]]
            if len(matches)!=1 or matches[0].name in used:return None
            n=matches[0];used.add(n.name);pairs.append((p.ports["g"],p.ports["d"],[p,n]))
    # Unique simple path using every pair; no guessed stage names.
    data=ports["inputs"][0];net=data;order=[]
    while pairs:
        nxt=[q for q in pairs if q[0]==net]
        if len(nxt)!=1:return None
        pair=nxt[0];pairs.remove(pair);order.append(pair);net=pair[1]
    if net not in ports["outputs"] or set(ports["outputs"])-{q[1] for q in order}:return None
    s=Skeleton("conventional_clock_chain",devs,47+(len(order)-1)*25,57)
    s.port("inputs",data,10,28);s.port("power",v,12,5);s.port("ground",g,12,51)
    for i,(a,b,ds) in enumerate(order):
        x=25+i*25
        left= x-10 if not blocks else x-5
        right=x if not blocks else x+5
        if i==0:s.path(a,(10,28),(left,28))
        else:s.path(a,(x-25+(5 if blocks else 0),28),(left,28))
        if blocks:
            s.put(ds[0],x,28,("logic_inv",))
            s.path(v,(x,5),(x,24));s.path(g,(x,32),(x,51))
        else:
            p,n=ds
            s.put(p,x,18);s.put(n,x,38)
            s.path(a,(x-10,28),(x-10,18),(x-4,18));s.path(a,(x-10,28),(x-10,38),(x-4,38))
            s.path(b,(x,22),(x,34))
            s.path(v,(x,5),(x,14));s.path(v,(x+4,18),(x+7,18),(x+7,5),(x,5))
            s.path(g,(x,42),(x,51));s.path(g,(x+4,38),(x+7,38),(x+7,51),(x,51))
        if b in ports["outputs"]:
            if i==len(order)-1:
                s.port("outputs",b,x+17,28);s.path(b,(right,28),(x+17,28))
            else:
                tap=x+8
                s.port("outputs",b,tap,24);s.path(b,(tap,28),(tap,24))
    last=25+(len(order)-1)*25
    s.path(v,(12,5),(last,5));s.path(g,(12,51),(last,51))
    return s


def opamp_bench(devs,ports,v,g,family):
    u=next(d for d in devs if d.kind=="subckt");roles={k.lower():n for k,n in u.ports.items()}
    real="vinp" in roles
    pos,neg,out=(roles[k] for k in ("vinp","vinn","vout" if "vout" in roles else "out")) if real else (roles[k] for k in ("vin_p","vin_n","vout"))
    s=Skeleton("conventional_"+family,devs,109,72)
    s.put(u,55,35,("opamp",))
    s.port("power",v,55,16);s.path(v,(55,16),(55,22))
    s.port("ground",g,55,65);s.path(g,(55,48),(55,65))
    s.port("outputs",out,103,35);s.path(out,(62,35),(103,35))
    rs=[d for d in devs if d.kind=="R"]
    if rs:
        rp=next(d for d in rs if d.ports["b"]==pos);rn=next(d for d in rs if d.ports["b"]==neg and d.ports["a"]!=out)
        rf=next(d for d in rs if d.ports["a"]==out and d.ports["b"]==neg)
        for d,yy,net in ((rp,42,pos),(rn,28,neg)):
            ext=d.ports["a"]
            s.put(d,22,yy,("horizontal","a"));s.port("inputs",ext,10,yy)
            s.path(ext,(10,yy),(18,yy));s.path(net,(26,yy),(49,yy))
        s.put(rf,45,10,("horizontal","b"))
        s.path(neg,(31,28),(31,10),(41,10));s.path(out,(49,10),(77,10),(77,35))
    else:
        for net,yy in ((pos,42),(neg,28)):
            s.port("inputs",net,8,yy);s.path(net,(8,yy),(49,yy))
    if real:
        vb=roles["vb"];ib=next(d for d in devs if d.kind=="I");cl=next(d for d in devs if d.kind=="C")
        s.put(ib,82,51);s.put(cl,95,53)
        s.path(vb,(62,39),(69,39),(69,55),(82,55))
        s.path(out,(95,35),(95,49));s.path(g,(95,57),(95,65),(55,65))
        # IBIAS supply uses a short exact VDD label, avoiding crossing
        # the output path; no phantom independent source.
    else:
        ref=roles["vref"]
        s.port("inputs",ref,72,31);s.path(ref,(62,31),(72,31))
    return s

def divider_blocks(devs,ports,v,g):
    if len(devs) not in (1,5) or len(ports["outputs"])!=1:return None
    def role(d):return {k.lower():n for k,n in d.ports.items()}
    dff=[d for d in devs if set(role(d))=={"d","ck","ckn","q","qbar","vdd","vss"}]
    if len(dff)!=1:return None
    f=dff[0];r=role(f);out=ports["outputs"][0]
    if r["d"]!=r["qbar"] or r["q"]!=out or (r["vdd"],r["vss"])!=(v,g):return None
    invs=[d for d in devs if d!=f]
    if any(set(role(d))!={"a","y","vdd","vss"} or (role(d)["vdd"],role(d)["vss"])!=(v,g) for d in invs):return None
    if len(devs)==5:
        if len(ports["inputs"])!=1:return None
        root=ports["inputs"][0];net=root;chain=[]
        while invs:
            cand=[d for d in invs if role(d)["a"]==net]
            if len(cand)!=1:return None
            d=cand[0];chain.append(d);invs.remove(d);net=role(d)["y"]
        if net!=r["ck"] or role(chain[-2])["y"]!=r["ckn"]:return None
        x=110;s=Skeleton("conventional_divider_blocks",devs,142,63)
        s.port("inputs",root,10,32)
        for i,d in enumerate(chain):
            xx=22+i*21;s.put(d,xx,32,("logic_inv",))
            s.path(role(d)["a"],(10 if i==0 else xx-16,32),(xx-5,32))
        s.path(r["ck"],(90,32),(104,32))
        s.path(r["ckn"],(74,32),(74,45),(102,45),(102,40),(104,40))
    else:
        if set(ports["inputs"])!={r["ck"],r["ckn"]}:return None
        x=38;s=Skeleton("conventional_divider_blocks",devs,70,63)
        for field,yy in (("ck",32),("ckn",40)):
            s.port("inputs",r[field],8,yy);s.path(r[field],(8,yy),(x-6,yy))
    s.put(f,x,32,("dff",))
    s.port("outputs",out,x+26,40);s.path(out,(x+6,40),(x+26,40))
    s.port("power",v,x,12);s.path(v,(x,12),(x,19))
    s.port("ground",g,x,55);s.path(g,(x,45),(x,55))
    s.path(r["qbar"],(x+6,24),(x+12,24),(x+12,7),(x-12,7),(x-12,24),(x-6,24))
    return s


def rf_network_fixture(devs,ports):
    """Exact external-source RF network, not an inferred testbench."""
    if len(devs) not in (6,7) or len(ports["inputs"])!=1 or len(ports["outputs"])!=1:return None
    def one(q):return q[0] if len(q)==1 else None
    def roles(d):return {k.lower():n for k,n in d.ports.items()}
    block=one([d for d in devs if d.kind=="subckt" and set(roles(d))=={"clk","out","vdd","vss"}])
    if block is None:return None
    m=roles(block);src=ports["inputs"][0];out=ports["outputs"][0];g=ports["ground"][0]
    clk,vdd=m["clk"],m["vdd"]
    if m["out"]!=out or m["vss"]!=g or vdd not in ports["power"]:return None
    bias=next(n for n in ports["power"] if n!=vdd)
    def exact(kind,a,b):return one([d for d in devs if d.kind==kind and d.ports=={"a":a,"b":b}])
    rp=one([d for d in devs if d.kind=="R" and d.ports["a"]==src])
    if rp is None:return None
    raw=rp.ports["b"];ci=exact("C",raw,clk);up=exact("R",bias,clk);down=exact("R",clk,g);cl=exact("C",out,g)
    rl=exact("R",out,g) if len(devs)==7 else None
    ds=[rp,ci,up,down,block,cl]+([rl] if len(devs)==7 else [])
    if any(d is None for d in ds) or len(set(d.name for d in ds))!=len(devs):return None
    if len({src,raw,clk,out,bias,vdd,g})!=7:return None
    s=Skeleton("conventional_rf_network_fixture",devs,125 if rl else 112,68)
    for d,x,y,o in ((rp,20,32,("horizontal","a")),(ci,36,32,("horizontal","a")),
                    (up,49,16,None),(down,49,48,None),(block,68,32,("divider_core",)),(cl,92,48,None)):
        s.put(d,x,y,o)
    s.port("inputs",src,6,32);s.path(src,(6,32),(16,32));s.path(raw,(24,32),(32,32))
    s.path(clk,(40,32),(63,32));s.path(clk,(49,20),(49,44))
    s.port("power",bias,49,6);s.path(bias,(49,6),(49,12))
    s.port("power",vdd,68,16);s.path(vdd,(68,16),(68,26))
    end=117 if rl else 105
    s.port("outputs",out,end,32);s.path(out,(73,32),(end,32));s.path(out,(92,32),(92,44))
    s.port("ground",g,49,61);s.path(g,(49,52),(49,61),(92,61),(92,52));s.path(g,(68,38),(68,61))
    if rl:
        s.put(rl,105,48);s.path(out,(105,32),(105,44));s.path(g,(105,52),(105,61),(92,61))
    return s


def rf_bench(devs,ports):
    g=ports["ground"][0];out=ports["outputs"][0]
    def roles(d):return {k.lower():n for k,n in d.ports.items()}
    block=next(d for d in devs if d.kind=="subckt" and set(roles(d))=={"clk_bias","out","vdd","vss"})
    rf=next(d for d in devs if d.kind=="subckt" and set(roles(d))=={"plus","minus"})
    clk,core=roles(block)["clk_bias"],roles(block)["vdd"];raw=roles(rf)["plus"]
    ci=next(d for d in devs if d.kind=="C" and d.ports=={"a":raw,"b":clk})
    cl=next(d for d in devs if d.kind=="C" and d.ports=={"a":out,"b":g})
    up=next(d for d in devs if d.kind=="R" and d.ports["b"]==clk)
    down=next(d for d in devs if d.kind=="R" and d.ports=={"a":clk,"b":g})
    rr=next(d for d in devs if d.kind=="R" and d.ports["b"]==core)
    vb=next(d for d in devs if d.kind=="V" and d.ports["a"]==up.ports["a"])
    vc=next(d for d in devs if d.kind=="V" and d.ports["a"]==rr.ports["a"])
    s=Skeleton("conventional_rf_divider_bench",devs,108,66)
    for d,x,y,o in [(rf,12,32,("rf_port",)),(ci,28,32,("horizontal","a")),(up,45,16,None),
                    (down,45,49,None),(vb,30,14,None),(vc,60,14,None),(rr,78,8,("horizontal","a")),
                    (block,70,32,("divider_core",)),(cl,93,49,None)]:
        s.put(d,x,y,o)
    s.port("outputs",out,102,32);s.port("ground",g,12,60)
    s.path(raw,(17,32),(24,32));s.path(clk,(32,32),(65,32));s.path(clk,(45,20),(45,45))
    s.path(up.ports["a"],(30,10),(30,6),(45,6),(45,12))
    s.path(rr.ports["a"],(60,10),(60,8),(74,8))
    s.path(core,(82,8),(88,8),(88,20),(70,20),(70,38-12))
    s.path(out,(75,32),(102,32));s.path(out,(93,32),(93,45))
    s.path(g,(12,38),(12,60),(93,60),(93,53));s.path(g,(45,53),(45,60));s.path(g,(70,38),(70,60))
    return s

def flat_divider_core(devs,ports,ps,ns,v,g):
    if len(ports["inputs"])!=1 or len(ports["outputs"])!=1:return None
    root,out=ports["inputs"][0],ports["outputs"][0]
    pairs=[]
    for p in ps:
        if p.ports["s"]!=v or p.ports["b"]!=v:continue
        nn=[n for n in ns if n.ports["s"]==n.ports["b"]==g and n.ports["d"]==p.ports["d"] and n.ports["g"]==p.ports["g"]]
        if len(nn)==1:pairs.append((p,nn[0]))
    clock=[];net=root;nodes=[]
    for _ in range(4):
        choices=[(p,n) for p,n in pairs if p.ports["g"]==net and p not in clock]
        if len(choices)!=1:return None
        p,n=choices[0];clock.extend((p,n));net=p.ports["d"];nodes.append(net)
    ck,ckn=nodes[-1],nodes[-2]
    rest=[d for d in devs if d not in clock]
    final=[p for p,n in pairs if p in rest and p.ports["d"]==out]
    if len(final)!=1:return None
    qbar=final[0].ports["g"]
    if len({root,out,ck,ckn,qbar})!=5:return None
    a=clock_chain(clock,{"inputs":[root],"outputs":[ckn,ck],"power":[v],"ground":[g]},
                  [d for d in clock if d.kind=="pmos"],[d for d in clock if d.kind=="nmos"],v,g)
    b=flat_latches(rest,{"inputs":[qbar,ck,ckn],"outputs":[out,qbar],"power":[v],"ground":[g]},
                   [d for d in rest if d.kind=="pmos"],[d for d in rest if d.kind=="nmos"],v,g)
    if a is None or b is None:return None
    # Compose two independent genuine net groups. Drop only synthetic
    # boundary stubs at the cut; all terminals remain real source instances.
    s=Skeleton("conventional_flat_divider_core",devs,a.width+b.width+5,max(a.height+18,b.height))
    s.named_nets.update((ck,ckn,qbar))
    def merge(old,ox,oy,keep):
        virtual={p for key,p in old.boundaries.items() if key not in keep}
        for d,x,y in old.slots.values():s.slots[d.name]=(d,x+ox,y+oy)
        for key,(x,y) in old.boundaries.items():
            if key in keep:s.boundaries[key]=(x+ox,y+oy)
        for n,points in old.paths:
            if points[0] in virtual or points[-1] in virtual:continue
            s.path(n,*((x+ox,y+oy) for x,y in points))
    merge(a,0,8,{("inputs",root),("power",v),("ground",g)})
    merge(b,a.width+5,0,{("outputs",out)})
    # On a composite flat sheet use the unique local instance label inside
    # the latch scope; full IDs remain in the source map and report table.
    prefixes={d.name.rsplit("/",2)[0] for d in rest if d.name.count("/")>=2}
    if len(prefixes)==1 and all(d.name.count("/")>=2 for d in rest):
        prefix=next(iter(prefixes))+"/"
        brief={d.name:d.name[len(prefix):] for d in rest}
        if len(set(brief.values()))==len(rest) and not set(brief.values()) & {d.name for d in clock}:
            s.display_names=brief
    return s

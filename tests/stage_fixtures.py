"""Independent reference topologies, not original native Cadence exports.
No dimension, value or waveform is asserted by these geometry fixtures.
"""
def dev(name,kind,**pins):
    return {"name":name,"kind":kind,"pins":pins}
def stage(id,devices,inputs,outputs):
    return {"id":id,"devices":[d["name"] for d in devices],"inputs":inputs,"outputs":outputs}
def spec(groups,inputs,outputs,power=None,ground=None):
    return {"meta":{"basis":"independently authored topology fixture, not native export"},
            "devices":[d for _,ds,_,_ in groups for d in ds],
            "stages":[stage(*g) for g in groups],
            "ports":{"inputs":inputs,"outputs":outputs,"power":power or ["VDD"],"ground":ground or ["VSS"]}}
def inv(prefix,a,y,vdd="VDD",vss="VSS"):
    return [dev(prefix+"P","pmos",d=y,g=a,s=vdd,b=vdd),dev(prefix+"N","nmos",d=y,g=a,s=vss,b=vss)]
def tg(prefix,a,y,en,enb,vdd="VDD",vss="VSS"):
    return [dev(prefix+"P","pmos",d=y,g=enb,s=a,b=vdd),dev(prefix+"N","nmos",d=y,g=en,s=a,b=vss)]
def div():
    vdd="CORE_VDD"
    groups=[]
    for i,(a,y) in enumerate(zip(["CLK_BIAS","C1B","C2B","CKN"],["C1B","C2B","CKN","CK"])):
        groups.append(("clock_"+str(i+1),inv("C"+str(i+1),a,y,vdd),[a],[y]))
    master_tg=tg("T1","QBAR","XM","CK","CKN",vdd)+tg("T2","QM","XM","CKN","CK",vdd)
    slave_tg=tg("T3","QM","XS","CKN","CK",vdd)+tg("T4","Q","XS","CK","CKN",vdd)
    groups.extend([
        ("master_switch",master_tg,["QBAR","QM","CK","CKN"],["XM"]),
        ("master_i1",inv("I1","XM","QMB",vdd),["XM"],["QMB"]),
        ("master_i2",inv("I2","QMB","QM",vdd),["QMB"],["QM"]),
        ("slave_switch",slave_tg,["QM","Q","CK","CKN"],["XS"]),
        ("slave_i1",inv("I3","XS","QBAR",vdd),["XS"],["QBAR"]),
        ("slave_i2",inv("I4","QBAR","Q",vdd),["QBAR"],["Q"]),
        ("output_load",[dev("CL","c",a="Q",b="VSS")],["Q"],[])])
    return spec(groups,["CLK_BIAS"],["Q"],[vdd])
def amp(kind):
    # Only the intended connectivity, no example sizes or lab data.
    def R(n,a,b):return dev(n,"r",a=a,b=b)
    def C(n,a,b):return dev(n,"c",a=a,b=b)
    def N(n,d,g,s):return dev(n,"nmos",d=d,g=g,s=s,b="VSS")
    input_nodes=["VIN"]
    bias=[R("RG1","VDD","G"),R("RG2","G","VSS")]
    if kind=="cg":
        core=bias+[C("CI","VIN","S"),N("M","D","G","S"),R("RS","S","VSS"),R("RD","VDD","D")]
        output="D"
    elif kind=="sf":
        core=bias+[C("CI","VIN","G"),N("M","VDD","G","S"),R("RS","S","VSS")]
        output="S"
    elif kind=="cascode":
        core=bias+[C("CI","VIN","G"),N("M1","X","G","VSS"),N("M2","D","GB","X"),R("RB1","VDD","GB"),R("RB2","GB","VSS"),R("RD","VDD","D")]
        output="D"
    else:
        core=bias+[C("CI","VIN","G"),N("M","D","G","VSS"),R("RD","VDD","D")]
        output="D"
    return spec([("amplifier",core,input_nodes,[output]),("load",[C("CO",output,"OUT"),R("RL","OUT","VSS")],[output],["OUT"])],input_nodes,["OUT"])
def chain(n,reverse=False):
    groups=[]
    for i in range(n):
        a,y=f"N{i}",f"N{i+1}"
        ds=inv(f"I{i}",a,y)
        inns=[a]
        if reverse and i==0:
            ds.append(dev("RF","r",a=f"N{n}",b=a));inns.append(f"N{n}")
        groups.append((f"stage_{i}",ds,inns,[y]))
    return spec(groups,["N0"],[f"N{n}"])

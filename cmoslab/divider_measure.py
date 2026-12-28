"""Measure one steady-state interval from a local simulation export.

A measurement does not certify its source, the maximum frequency or a PDK.
"""
from __future__ import annotations

from pathlib import Path
import hashlib
import io
import math

import numpy as np

from . import api


def _cross(t, x, level, rising):
    a,b=x[:-1],x[1:]
    hit=(a<level)&(b>=level) if rising else (a>level)&(b<=level)
    i=np.flatnonzero(hit)
    return t[i]+(t[i+1]-t[i])*(level-a[i])/(b[i]-a[i])


def _edges(t,x,vdd,rising):
    a,b=(.1,.9) if rising else (.9,.1)
    start=_cross(t,x,a*vdd,rising)
    middle=_cross(t,x,.5*vdd,rising)
    end=_cross(t,x,b*vdd,rising)
    widths=[]
    for k,mid in enumerate(middle):
        prior=middle[k-1] if k else t[0]
        nxt=middle[k+1] if k+1<len(middle) else t[-1]
        i=np.searchsorted(start,mid)-1
        j=np.searchsorted(end,mid)
        if i<0 and k==0 or j==len(end) and k==len(middle)-1:
            continue
        if i<0 or j==len(end) or start[i]<=prior or end[j]>=nxt:
            raise ValueError("Incomplete swing or multiple threshold crossings in a cycle")
        widths.append(float(end[j]-start[i]))
    if len(widths)<6:raise ValueError("Need at least six complete edges of each polarity")
    return widths


def measure(path, start_s, vdd_v=1.8, input_threshold_v=None):
    origin=Path(api.project_dir()).resolve()
    p=(origin/path).resolve()
    if (not p.is_relative_to(origin) or p.suffix.lower()!=".csv" or not p.is_file()
            or p.stat().st_size>64*1024*1024):
        raise ValueError("Select a project CSV of at most 64 MiB")
    if not math.isfinite(start_s) or start_s<0 or not math.isfinite(vdd_v) or vdd_v<=0:
        raise ValueError("Invalid time or voltage")
    blob=p.read_bytes()
    f=io.StringIO(blob.decode("utf-8-sig"))
    header=f.readline().strip()
    if header not in ("time_s,vin_v,vout_v","time_s,vin_v,vout_v,icore_a"):
        raise ValueError("CSV columns must be time_s,vin_v,vout_v[,icore_a]")
    data=np.loadtxt(f,delimiter=",",ndmin=2,comments=None)
    if len(data)<3 or data.shape[1]!=len(header.split(",")) or not np.isfinite(data).all():
        raise ValueError("Missing or invalid waveform data")
    if not np.all(np.diff(data[:,0])>0):raise ValueError("Times must increase strictly")
    data=data[data[:,0]>=start_s]
    if len(data)<3:raise ValueError("Steady state not found")
    t,vin,vout=data[:,:3].T
    level=(float(vin.min())+float(vin.max()))/2 if input_threshold_v is None else input_threshold_v
    if not math.isfinite(level):raise ValueError("Invalid input threshold")
    tin=_cross(t,vin,level,True)
    tout=_cross(t,vout,.5*vdd_v,True)
    fall=_cross(t,vout,.5*vdd_v,False)
    if min(len(tin),len(tout),len(fall))<9:
        raise ValueError("Need at least eight complete steady-state input and output cycles")
    ti,to=float(np.mean(np.diff(tin))),float(np.mean(np.diff(tout)))
    if not (math.isfinite(ti) and math.isfinite(to) and ti>0 and to>0):
        raise ValueError("Invalid signal period")
    worst_dt=float(np.diff(t).max())
    rise=_edges(t,vout,vdd_v,True)
    down=_edges(t,vout,vdd_v,False)
    periods_ok=all(bool(np.all(np.abs(np.diff(xs)/period-1)<=.01))
                   for xs,period in ((tin,ti),(tout,to),(fall,to)))
    ratio=to/ti
    avg_power=None
    if data.shape[1]==4:
        # Integrate over a whole number of measured output periods.
        grid=np.r_[tout[0],t[(t>tout[0]) & (t<tout[-1])],tout[-1]]
        current=np.interp(grid,t,data[:,3])
        avg_power=float(np.sum(np.diff(grid)*(current[1:]+current[:-1])*.5)*vdd_v/(grid[-1]-grid[0]))
        if not math.isfinite(avg_power) or avg_power<0:
            raise ValueError("Check current sign and units; positive current must enter the core")
    return dict(scope="ONE_EXPORTED_WAVEFORM",file_sha256=hashlib.sha256(blob).hexdigest(),
                start_s=float(t[0]),end_s=float(t[-1]),input_threshold_v=level,vdd_v=vdd_v,
                fin_hz=1/ti,fout_hz=1/to,ratio=ratio,output_cycles=len(tout)-1,
                stable_1pct=periods_ok,divide_by_2_1pct=bool(periods_ok and abs(ratio/2-1)<=.01),
                tr_max_s=max(rise),tf_max_s=max(down),tout_over_12_s=to/12,tin_over_12_s=ti/12,
                max_sample_step_s=worst_dt,edge_resolution_ok=worst_dt<=min(rise+down)/5,
                mean_core_power_w=avg_power,power_window_s=[float(tout[0]),float(tout[-1])],
                native_source_verified=False,signoff="NOT_RUN")


def static_measure(path,start_s,vdd_v=1.8,condition="rf_idle",minimum_duration_s=1e-9):
    """One separately exported static interval, not inferred from RF switching."""
    from .opamp_measure import _read
    if condition not in ("rf_idle","held_low","held_high"):
        raise ValueError("Select rf_idle, held_low or held_high")
    if not all(math.isfinite(x) for x in (start_s,vdd_v,minimum_duration_s)) or start_s<0 or vdd_v<=0 or minimum_duration_s<=0:
        raise ValueError("Invalid static interval or voltage")
    a,sha=_read(path,"time_s,vin_v,vout_v,icore_a")
    a=a[a[:,0]>=start_s]
    if len(a)<20 or a[-1,0]-a[0,0]<minimum_duration_s:
        raise ValueError("Need at least 20 samples over a sufficiently long static interval")
    t,clk,out,current=a.T
    duration=float(t[-1]-t[0])
    if float(np.diff(t).max())>duration/10:raise ValueError("Static interval inadequately sampled")
    # Trapezoidal time weighting; not an arithmetic average over adaptive steps.
    mean=float(np.sum(np.diff(t)*(current[1:]+current[:-1])*.5)/duration)
    if mean<0 or not math.isfinite(mean):raise ValueError("Check current direction and units")
    expected={"rf_idle":vdd_v/2,"held_low":0.,"held_high":vdd_v}[condition]
    clk_ok=bool(np.max(np.abs(clk-expected))<=.02*vdd_v)
    # The latch must have reached stable logic; the idle matched bias may
    # actually give an intermediate/metastable output and must not be accepted.
    out_ok=bool(np.ptp(out)<=.02*vdd_v and (np.max(np.abs(out))<=.1*vdd_v or np.max(np.abs(out-vdd_v))<=.1*vdd_v))
    ripple=float(np.ptp(current))
    steady=bool(ripple<=max(1e-8,.02*abs(mean)))
    return {"scope":"ONE_STATIC_EXPORTED_WAVEFORM","file_sha256":sha,"condition":condition,
            "expected_clk_v":expected,"vdd_v":vdd_v,"window_s":[float(t[0]),float(t[-1])],
            "clk_min_v":float(clk.min()),"clk_max_v":float(clk.max()),"out_min_v":float(out.min()),"out_max_v":float(out.max()),
            "clock_condition_ok":clk_ok,"output_steady_rail_ok":out_ok,"current_steady_ok":steady,
            "observed_output_logic":(int(float(np.mean(out))>vdd_v/2) if out_ok else None),
            "current_ripple_a":ripple,"mean_core_current_a":mean,"mean_core_power_w":mean*vdd_v,
            "static_record_valid":bool(clk_ok and out_ok and steady),"native_source_verified":False,"signoff":"NOT_RUN"}


def compare_power(dynamic_path,static_path,dynamic_start_s,static_start_s,vdd_v=1.8,
                  static_condition="rf_idle",input_threshold_v=None):
    """Keep total switching power and static-subtracted increment separate."""
    dynamic=measure(dynamic_path,dynamic_start_s,vdd_v,input_threshold_v)
    static=static_measure(static_path,static_start_s,vdd_v,static_condition)
    total=dynamic["mean_core_power_w"]
    comparable=bool(total is not None and static["static_record_valid"] and dynamic["divide_by_2_1pct"] and dynamic["edge_resolution_ok"]
                    and dynamic["file_sha256"]!=static["file_sha256"])
    inc=total-static["mean_core_power_w"] if comparable else None
    return {"scope":"TWO_EXPORTED_WAVEFORMS","dynamic":dynamic,"static":static,
            "mean_total_switching_core_power_w":total,"mean_static_core_power_w":static["mean_core_power_w"],
            "switching_increment_vs_named_static_w":inc,"measurement_pair_valid":comparable,
            "increment_nonnegative":None if inc is None else inc>=0,
            "subtraction_interpretation":("NOT_COMPARABLE_OR_UNMEASURED" if inc is None else
                "NEGATIVE_INCREMENT_NOT_DYNAMIC_POWER_CERTIFICATION" if inc<0 else "CONDITIONAL_INCREMENT_NOT_TOTAL_SWITCHING_POWER"),
            "required_external_check":"SAME_CORE_MODELS_SUPPLY_LOAD_PRE_POST_STATE_AND_CURRENT_DIRECTION; BIAS_SUPPLY_EXCLUDED",
            "max_frequency_verified":False,"native_source_verified":False,"signoff":"NOT_RUN"}

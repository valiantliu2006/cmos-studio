"""Measure single-ended amplifier and impedance exports, not PDK sign-off."""
from __future__ import annotations
import csv
import hashlib
import io
import math
from pathlib import Path
from . import api
import numpy as np
from .opamp_measure import _read, _tran

AC_HEADER="freq_hz,vin_re_v,vin_im_v,out_re_v,out_im_v"
Z_HEADER="freq_hz,v_re_v,v_im_v,i_re_a,i_im_a"
TRAN_HEADER="time_s,vin_v,vout_v"


def _sample(a,f):
    """Complex interpolation only in a resolved bracket; no extrapolation."""
    if not math.isfinite(f) or f<=0 or len(a)<3 or a[0,0]<=0:
        raise ValueError("Positive AC frequency samples and reference required")
    if not a[0,0]<=f<=a[-1,0]:
        raise ValueError("Reference frequency is outside actual sweep")
    x=np.log10(a[:,0]);target=math.log10(f)
    j=int(np.searchsorted(x,target))
    if j<len(x) and abs(x[j]-target)<1e-12: return a[j,1:],float(a[j,0]),float(a[j,0])
    if j==0 or j==len(x) or x[j]-x[j-1]>.15:
        raise ValueError("Missing or insufficiently resolved reference bracket")
    q=(target-x[j-1])/(x[j]-x[j-1])
    return (1-q)*a[j-1,1:]+q*a[j,1:],float(a[j-1,0]),float(a[j,0])


def _complex(z):
    if not math.isfinite(z.real) or not math.isfinite(z.imag):
        raise ValueError("Nonfinite complex value")
    return {"real":float(z.real),"imag":float(z.imag),"magnitude":float(abs(z)),"phase_deg":float(np.degrees(np.angle(z)))}


def operating_point(path,expected_mos):
    """Verify device coverage and supplied native region flags."""
    if not isinstance(expected_mos,list) or not expected_mos or not all(isinstance(n,str) and n for n in expected_mos) or len(set(expected_mos))!=len(expected_mos):
        raise ValueError("Provide exact, unique confirmed core MOS instance names")
    root=Path(api.project_dir()).resolve();p=(root/path).resolve()
    if not p.is_relative_to(root) or not p.is_file() or p.suffix.lower()!=".csv" or p.stat().st_size>1024*1024:
        raise ValueError("Select an operating point CSV in the project (at most 1 MiB)")
    blob=p.read_bytes()
    rows=csv.reader(io.StringIO(blob.decode("utf-8-sig")))
    if next(rows,None)!=["device","id_a","vgs_v","vds_v","vdsat_v","on_sat"]:
        raise ValueError("Expected device,id_a,vgs_v,vds_v,vdsat_v,on_sat")
    found={}
    for row in rows:
        if len(row)!=6 or row[0] not in expected_mos or row[0] in found or row[5] not in ("0","1"):
            raise ValueError("Unexpected or duplicate MOS instance or invalid flag")
        ident=row[0];ids,vgs,vds,vdsat=map(float,row[1:5])
        if not all(math.isfinite(x) for x in (ids,vgs,vds,vdsat)):
            raise ValueError("Nonfinite operating point")
        flag=row[5]=="1";margin=abs(vds)-abs(vdsat)
        found[ident]={"id_a":ids,"vgs_v":vgs,"vds_v":vds,"vdsat_v":vdsat,"on_sat_native_flag":flag,
                      "signed_magnitude_headroom_v":margin,
                      "flag_consistency_warning":bool(flag and (abs(ids)<=1e-15 or margin < -1e-6))}
    if set(found)!=set(expected_mos):raise ValueError("Missing MOS operating-point row")
    complete=all(v["on_sat_native_flag"] and not v["flag_consistency_warning"] for v in found.values())
    return {"scope":"ONE_EXPORTED_OPERATING_POINT","analysis":"op","file_sha256":hashlib.sha256(blob).hexdigest(),
            "devices":found,"all_supplied_flags_on_saturated_consistent":complete,
            "region_scope":"CALLER_EXPORTED_NATIVE_ON_AND_SATURATED_FLAGS; NOT INFERRED FROM A FIXED VTH",
            "native_source_verified":False,"signoff":"NOT_RUN"}


def measure(path,analysis="ac",frequency_hz=1e6,start_s=0.,parallel_r_ohm=None,parallel_c_f=None,expected_mos=None):
    if (parallel_r_ohm is not None or parallel_c_f is not None) and analysis!="output_z":
        raise ValueError("Parallel load deembedding only applies to output_z")
    if analysis=="op":
        return operating_point(path,expected_mos)
    if analysis=="transient":
        a,sha=_read(path,TRAN_HEADER)
        x=np.column_stack([a[:,0],a[:,1],np.zeros(len(a)),a[:,2]])
        metrics=_tran(x,frequency_hz,start_s)
        metrics["measured_input_peak_v"]=metrics.pop("measured_input_differential_peak_v")
    elif analysis=="ac":
        a,sha=_read(path,AC_HEADER)
        v=a[:,1]+1j*a[:,2];y=a[:,3]+1j*a[:,4]
        if np.any(np.abs(v)<1e-12):raise ValueError("Near-zero actual AC input")
        gain=y/v
        if not np.isfinite(gain).all():raise ValueError("Nonfinite transfer")
        row,lo,hi=_sample(np.column_stack([a[:,0],gain.real,gain.imag]),frequency_hz)
        z=complex(*row);m=_complex(z)
        if m["magnitude"]<=0:raise ValueError("Zero gain at reference")
        metrics={"transfer":"Vout/Vin at actual DUT terminals","frequency_hz":frequency_hz,
                 "bracket_hz":[lo,hi],"gain":m,"gain_db":20*math.log10(m["magnitude"]),
                 "phase_deg":m["phase_deg"],"sample_count":len(a),"frequency_window_hz":[float(a[0,0]),float(a[-1,0])]}
    elif analysis in ("input_z","output_z","matching_z"):
        a,sha=_read(path,Z_HEADER)
        voltage=a[:,1]+1j*a[:,2];current=a[:,3]+1j*a[:,4]
        if np.any(np.abs(current)<1e-15):raise ValueError("Near-zero actual AC test current")
        z=voltage/current
        row,lo,hi=_sample(np.column_stack([a[:,0],z.real,z.imag]),frequency_hz)
        loaded=complex(*row)
        metrics={"frequency_hz":frequency_hz,"bracket_hz":[lo,hi],"impedance_ohm":_complex(loaded),
                 "scope_detail":"TERMINAL_IMPEDANCE_WITH_PRESENT_LOAD_AND_COUPLING",
                 "current_direction":"POSITIVE_INTO_MEASURED_PORT","sample_count":len(a)}
        if parallel_r_ohm is not None or parallel_c_f is not None:
            if analysis!="output_z":raise ValueError("Parallel load deembedding is only defined for output_z")
            for x in (parallel_r_ohm,parallel_c_f):
                if x is not None and (not math.isfinite(x) or x<=0):
                    raise ValueError("Parallel load values must be finite and positive")
            if abs(loaded)<1e-15:raise ValueError("Cannot deembed zero impedance")
            yl=1/loaded;yp=(1/parallel_r_ohm if parallel_r_ohm is not None else 0.)+1j*(2*math.pi*frequency_hz*parallel_c_f if parallel_c_f is not None else 0.)
            yu=yl-yp
            if abs(yu)<=1e-6*max(abs(yl),abs(yp),1e-30):
                metrics["deembedded_impedance_ohm"]=None
                metrics["deembedding_status"]="UNRESOLVED_NEAR_CANCELLATION"
            else:
                metrics["deembedded_impedance_ohm"]=_complex(1/yu)
                metrics["deembedding_status"]="CONDITIONAL_ON_ACTUAL_PARALLEL_LOAD_AND_VALID_LINEARIZATION"
            metrics["parallel_load_assumed"]={"r_ohm":parallel_r_ohm,"c_f":parallel_c_f}
    else:raise ValueError("Expected op, ac, transient, input_z, output_z, matching_z")
    return {"scope":"ONE_EXPORTED_DATASET","analysis":analysis,"file_sha256":sha,
            "native_source_verified":False,"signoff":"NOT_RUN",**metrics}

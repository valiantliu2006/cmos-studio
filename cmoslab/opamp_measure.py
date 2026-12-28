"""Independent measurement of user-exported op-amp data, not sign-off."""
from __future__ import annotations
import hashlib
import io
import math
from pathlib import Path
import numpy as np
from . import api

AC_HEADER="freq_hz,vp_re_v,vp_im_v,vn_re_v,vn_im_v,out_re_v,out_im_v"
TRAN_HEADER="time_s,vp_v,vn_v,out_v"
CM_HEADER="vcm_v,vout_v,"+",".join(f"m{i}_sat" for i in range(1,9))


def _read(path,header):
    root=Path(api.project_dir()).resolve()
    p=(root/path).resolve()
    if not p.is_relative_to(root) or p.suffix.lower()!=".csv" or not p.is_file() or p.stat().st_size>64*1024*1024:
        raise ValueError("Select a project CSV of at most 64 MiB")
    blob=p.read_bytes()
    f=io.StringIO(blob.decode("utf-8-sig"))
    if f.readline().strip()!=header:
        raise ValueError("CSV columns must be "+header)
    a=np.loadtxt(f,delimiter=",",ndmin=2,comments=None)
    if len(a)<3 or a.shape[1]!=len(header.split(",")) or not np.isfinite(a).all():
        raise ValueError("Missing or invalid CSV values")
    if not np.all(np.diff(a[:,0])>0):
        raise ValueError("Sweep/time must increase strictly")
    return a,hashlib.sha256(blob).hexdigest()


def _cross(logf,mag,level):
    """Unique downward crossing bracket; multiple crossing/recrossing is ambiguous."""
    down=np.flatnonzero((mag[:-1]>=level)&(mag[1:]<level))
    up=np.flatnonzero((mag[:-1]<level)&(mag[1:]>=level))
    if len(down)!=1 or len(up)!=0:
        return None,int(len(down)),int(len(up))
    i=int(down[0]);t=(level-mag[i])/(mag[i+1]-mag[i])
    return float(logf[i]+t*(logf[i+1]-logf[i])),1,0


def _ac(a,mode):
    f=a[:,0]
    if len(f)<12 or f[0]<=0:
        raise ValueError("Positive frequencies with at least 12 sweep samples required")
    p=a[:,1]+1j*a[:,2];n=a[:,3]+1j*a[:,4];out=a[:,5]+1j*a[:,6]
    diff=p-n
    if np.any(np.abs(diff)<1e-12):
        raise ValueError("Near-zero differential input; cannot normalize")
    # For the supplied pair of opposite stimuli, common-mode AC should be near zero.
    cm_ratio=float(np.max(np.abs((p+n)/2)/np.abs(diff)))
    if cm_ratio>.01:
        raise ValueError("Not an opposite-phase differential AC export")
    tf=out/diff
    if not np.isfinite(tf).all() or np.any(np.abs(tf)<=0):
        raise ValueError("Invalid or zero differential transfer")
    db=20*np.log10(np.abs(tf));phase=np.degrees(np.unwrap(np.angle(tf)))
    lf=np.log10(f)
    low=lf<=lf[0]+1.0+1e-12
    if low.sum()<3:
        raise ValueError("Need several samples in the first frequency decade")
    low_gain=float(np.median(db[low]));low_span=float(np.ptp(db[low]))
    # Anchor phase branch at physical low-frequency sign; an inverting or
    # ambiguous transfer is not a positive open-loop unity-feedback margin.
    low_phase=float(np.median(phase[low]));phase-=360*round(low_phase/360)
    low_phase=float(np.median(phase[low]))
    resolved=float(np.max(np.diff(lf)))<=.15
    plateau=low_span<=.5
    bw,bd,bu=_cross(lf,db,low_gain-10*math.log10(2))
    ug,ud,uu=_cross(lf,db,0.0)
    bw_hz=float(10**bw) if bw is not None and plateau and resolved else None
    unity_hz=float(10**ug) if ug is not None and plateau and resolved and low_gain>0 else None
    ug_phase=float(np.interp(ug,lf,phase)) if unity_hz is not None else None
    pm=180+ug_phase if mode=="open_ac" and ug_phase is not None and abs(low_phase)<=30 else None
    return dict(transfer="Vout/(Vp-Vn)",sample_count=len(f),frequency_window_hz=[float(f[0]),float(f[-1])],
        low_frequency_gain_db=low_gain if plateau else None,low_frequency_gain_span_db=low_span,
        low_frequency_phase_deg=low_phase,low_frequency_plateau_ok=plateau,
        bandwidth_3db_hz=bw_hz,bandwidth_downward_crossings=bd,bandwidth_upward_crossings=bu,
        unity_cross_hz=unity_hz,unity_downward_crossings=ud,unity_upward_crossings=uu,
        unity_phase_deg=ug_phase,phase_margin_unity_feedback_estimate_deg=pm,
        phase_margin_scope="OPEN_DIFFERENTIAL_UNITY_FEEDBACK_ESTIMATE_ONLY" if mode=="open_ac" else "NOT_A_LOOP_GAIN_MEASUREMENT",
        sample_resolution_ok=resolved,max_step_decade=float(np.max(np.diff(lf))),
        ac_differential_v_min=float(np.abs(diff).min()),ac_differential_v_max=float(np.abs(diff).max()),
        ac_common_to_differential_ratio=cm_ratio)


def _tran(a,freq,start):
    if not math.isfinite(freq) or freq<=0 or not math.isfinite(start) or start<0:
        raise ValueError("Positive frequency and nonnegative settled start required")
    a=a[a[:,0]>=start]
    if len(a)<100:
        raise ValueError("Need a settled densely sampled interval")
    t=a[:,0];p,n,out=a[:,1:].T
    cycles=int(math.floor((t[-1]-t[0])*freq+1e-9))
    if cycles<3 or cycles>2000:
        raise ValueError("Need 3–2000 complete cycles; restrict the exported settled interval")
    # Uniform phase grid avoids overweighting irregular simulator samples.
    dt=float(np.max(np.diff(t)))
    if dt>1/(freq*50):raise ValueError("Transient step must resolve at least 50 points per period")
    count=cycles*100
    grid=t[0]+np.arange(count)*(cycles/freq/count)
    phase=2*np.pi*freq*(grid-grid[0])
    mat=np.column_stack([np.ones(count)]+[v for k in range(1,6) for v in (np.cos(k*phase),np.sin(k*phase))])
    diff=np.interp(grid,t,p-n);y=np.interp(grid,t,out)
    co=np.linalg.lstsq(mat,np.column_stack([diff,y]),rcond=None)[0]
    fundamental=co[1,:]-1j*co[2,:]
    amplitude=np.abs(fundamental)
    if min(amplitude)<=1e-12:raise ValueError("No resolvable fundamental response")
    harmonics=np.sqrt(np.sum(co[3:,1]**2))
    return dict(frequency_hz=freq,complete_cycles=cycles,window_s=[float(grid[0]),float(grid[0]+cycles/freq)],
        measured_input_differential_peak_v=float(amplitude[0]),measured_output_fundamental_peak_v=float(amplitude[1]),
        fundamental_gain_db=float(20*np.log10(amplitude[1]/amplitude[0])),
        fundamental_phase_deg=float(np.degrees(np.angle(fundamental[1]/fundamental[0]))),
        output_harmonic_2_to_5_thd_pct=float(100*harmonics/amplitude[1]),output_dc_v=float(co[0,1]),
        output_min_v=float(y.min()),output_max_v=float(y.max()),max_sample_step_s=dt,
        distortion_scope="FITTED_HARMONICS_2_TO_5_ONLY")


def _cm(a,nominal,tolerance):
    if not math.isfinite(nominal) or not math.isfinite(tolerance) or tolerance<=0:
        raise ValueError("Finite nominal common mode and positive tracking tolerance required")
    x,y=a[:,:2].T;flags=a[:,2:]
    if not np.all((flags==0)|(flags==1)):raise ValueError("All device flags must be 0/1")
    if x[0]>nominal or x[-1]<nominal:
        raise ValueError("Nominal common mode outside sweep")
    step=float(np.max(np.diff(x)))
    if step>.0100001:raise ValueError("Common-mode sweep step must not exceed 0.01 V")
    i=int(np.argmin(np.abs(x-nominal)))
    if abs(x[i]-nominal)>1e-7:raise ValueError("Sweep must contain the actual nominal point")
    tracking=np.abs(y-x)<=tolerance
    ok=tracking&np.all(flags==1,axis=1)
    lo=hi=i
    if ok[i]:
        while lo>0 and ok[lo-1]:lo-=1
        while hi<len(x)-1 and ok[hi+1]:hi+=1
    def limit(j):
        if j<0 or j>=len(x):return ["SWEEP_EDGE_NOT_EXTRAPOLATED"]
        return [f"M{k+1}" for k,z in enumerate(flags[j]) if z==0]+([] if tracking[j] else ["TRACKING_TOLERANCE"])
    return dict(nominal_v=nominal,tracking_tolerance_v=tolerance,nominal_all_on_saturated_and_tracking=bool(ok[i]),
        verified_sampled_interval_v=[float(x[lo]),float(x[hi])] if ok[i] else None,
        lower_limiter=limit(lo-1) if ok[i] else limit(i),upper_limiter=limit(hi+1) if ok[i] else limit(i),
        covers_0p7_to_1p5_sampled=bool(ok[i] and x[lo]<=.7+1e-8 and x[hi]>=1.5-1e-8),max_step_v=step,
        device_flag_scope="CALLER_EXPORTED_ACTUAL_ON_AND_SATURATED_FLAGS_REQUIRED")


def measure(path,analysis="open_ac",frequency_hz=1e6,start_s=0.0,nominal_v=.9,tracking_tolerance_v=.02):
    if analysis in ("open_ac","closed_ac"):header=AC_HEADER;fn=lambda a:_ac(a,analysis)
    elif analysis=="transient":header=TRAN_HEADER;fn=lambda a:_tran(a,frequency_hz,start_s)
    elif analysis=="icmr":header=CM_HEADER;fn=lambda a:_cm(a,nominal_v,tracking_tolerance_v)
    else:raise ValueError("Expected open_ac / closed_ac / transient / icmr")
    a,sha=_read(path,header)
    return dict(scope="ONE_EXPORTED_DATASET",analysis=analysis,file_sha256=sha,native_source_verified=False,
                signoff="NOT_RUN",**fn(a))

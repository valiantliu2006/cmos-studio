"""Name-connected schematic cuts derived from the original terminal map."""
from .stage_render import validate
from .layout_planner import _classify


def cuts(spec, groups=None):
    """Return independent schematic views with explicit boundary ports.

    A cut preserves all source device records, never reroutes the original
    netlist or creates artificial electrical hierarchy. Reuse exact net names
    across sheets, not newly created aliases. Input/output roles come from
    verified stage declarations, not guesses from terminal letters.
    """
    ds,ports,blocks,owner,graph=validate(spec)
    if groups is None:
        groups={sid:[sid] for sid in blocks}
    if not isinstance(groups,dict) or not groups:
        raise ValueError("display groups must be a nonempty name-to-stage-list map")
    covered=[]
    for names in groups.values():
        if not isinstance(names,list) or not names or any(n not in blocks for n in names):
            raise ValueError("Display group contains an unknown stage")
        covered.extend(names)
    if set(covered)!=set(blocks) or len(covered)!=len(set(covered)):
        raise ValueError("Display groups must partition all stages exactly once")
    result={}
    for name,sids in groups.items():
        selected=[d for d in ds if owner[d["name"]] in sids]
        inside={n for d in selected for n in d["pins"].values()}
        outside={n for d in ds if owner[d["name"]] not in sids for n in d["pins"].values()}
        boundary=inside & (outside | set(ports["inputs"]) | set(ports["outputs"]))
        inbound={n for sid in sids for n in blocks[sid].get("inputs",[])}
        outbound={n for sid in sids for n in blocks[sid].get("outputs",[])}
        outside_in={n for sid in blocks if sid not in sids for n in blocks[sid].get("inputs",[])}
        outside_out={n for sid in blocks if sid not in sids for n in blocks[sid].get("outputs",[])}
        # A net consumed inside AND produced inside can still leave the cut;
        # that does not turn it into an input. Only external producers (or
        # explicit root inputs / direction-unknown shared nets) are inbound.
        cutports={"inputs":sorted(n for n in boundary
                                  if (n in ports["inputs"] or (n in inbound and (n in outside_out or n not in outbound)))
                                  and _classify(n,ports) not in ("power","ground")),
                  "outputs":sorted(n for n in boundary
                                   if (n in ports["outputs"] or (n in outbound and (n in outside_in or n not in inbound)))
                                   and _classify(n,ports) not in ("power","ground")),
                  "power":sorted(n for n in inside if _classify(n,ports)=="power"),
                  "ground":sorted(n for n in inside if _classify(n,ports)=="ground")}
        exported=set().union(*map(set,cutports.values()))
        if boundary-exported:
            raise ValueError(f"Unclassified cut boundary: {sorted(boundary-exported)}")
        cut={"meta":{"basis":"display-only cut of supplied source terminal map","group":name},
             "devices":selected,"stages":[blocks[s] for s in sids],"ports":cutports}
        result[name]=cut
    # Independent partition check.
    merged={(d["name"],r):n for cut in result.values() for d in cut["devices"] for r,n in d["pins"].items()}
    if merged!={(d["name"],r):n for d in ds for r,n in d["pins"].items()}:
        raise ValueError("Cut terminal union differs from source")
    return result

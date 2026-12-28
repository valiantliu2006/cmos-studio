# One-pass browser/cloud verification

**No desktop Codex, Virtuoso, PDK or paid service is required for the basic stage-planner tests.**

## Preferred: GitHub Actions

This branch contains `.github/workflows/layout-smoke.yml`, configured for pushes to `feature/virtuoso-layout-planner` and manual workflow dispatch.

Open https://github.com/valiantliu2006/cmos-studio/actions/workflows/layout-smoke.yml and inspect the latest result. If no runs are shown, check whether GitHub Actions is enabled for this repository; a successful commit does not mean CI ran.

The job uses Ubuntu, Python 3.11 and Node 22 to:
1. Run all layout, stage and course fixture Python tests.
2. Check browser JS syntax.
3. Execute electrical preflight for EXP1, EXP2 and EXP3 fixtures and assert zero *hard* errors.
4. Check inline viewer JS syntax.

## Offline, no desktop Codex

With Python 3.11+ and Node 22+ installed:
```bash
python -m unittest discover -s tests -p 'test_*layout*.py' -v
python -m unittest discover -s tests -p 'test_stage_planner.py' -v
node tests/preflight_smoke.cjs
python -m http.server 8765
```
Open http://localhost:8765/viewer/ .

## Colab

A Colab notebook can clone this **public** repository and run the Python unit tests. This is useful only for software validation; it does not install Cadence Virtuoso. Virtuoso and SMIC PDK are licensed/controlled resources and need the institution's authorized environment. GitHub Actions already covers the basic checks, so Colab is optional.

## Honest acceptance criteria

- A green GitHub Actions run validates **code-level** behavior for the current fixtures, not native Virtuoso schematic/layout generation.
- EXP1 fixture represents only common-source; other three variants remain to be implemented from native exported netlists.
- EXP2 fixture uses a report-transcribed eight-MOS reference; confirm against exported native netlist.
- EXP3 fixture is a block model; full transistor-level DFF layout is not yet validated.
- No DRC, LVS, PEX or extracted simulation has been executed by this workflow.

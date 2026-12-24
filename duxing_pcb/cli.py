# -*- coding: utf-8 -*-
"""Command line entry point for DuXing-PCB."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from . import __version__
from . import design_rules, drc_guard, eda, pcb_route, recipes, revision, topology
from ._io import atomic_write_json, atomic_write_text
from .bom import validate_bom
from .builder import build as build_board, probe_api
from .check import check_doctor, check_sessions
from .datasheet import (PIPELINE_FILENAME, get_pipeline_version, is_v3_pipeline_available, parse_datasheet, run_v3_analyze, run_v3_handoff, run_v3_selftest, save_datasheet_summary, validate_v3_knowledge_pack_dict, verify_project_against_datasheets)
from .footprint import load_project_footprints
from .footprint_export import export_footprints
from .freerouting import build_ultra_fast_script, locate_freerouting_jar, run_freerouting_cli
from .gate import write_gate_report
from .package import create_project, package_status
from .placement import parse_netlist, place
from .plan import build_plan
from .report import write_explanation
from .revision import check_locked_constraints
from .router import route, to_eda_js
from .sch_build import build as sch_build_run, hydrate_sch_components, plan_to_sch_inputs
from .schematic import check as sch_check, correct_schematic, layout as sch_layout
from .sim_pack import export_simulation_package
from .skill_index import audit_coverage, resolve_for_task
from .sdd import write_spec
from .spec import PHYSICAL_FIELDS, BriefError, build_brief, save_brief

DEFAULT_MODULES = {"connector": "接口", "power": "电源", "mcu": "主控", "analog": "模拟",
                   "driver": "驱动", "debug": "调试", "other": "其他"}


def _read_answers(text: str | None, path: str | None) -> dict:
    if text:
        return json.loads(text)
    if path:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    raise SystemExit("need --answers (inline JSON) or --answers-file")


def cmd_brief(args) -> int:
    try:
        brief = build_brief(_read_answers(args.answers, args.answers_file))
    except BriefError as exc:
        print(f"FAIL {exc.field_name}: {exc.problem}")
        print(f"     fix: {exc.fix}")
        return 1
    out = save_brief(brief, args.out)
    print(f"OK brief written to {out}")
    for key in PHYSICAL_FIELDS:
        print(f"   {key} = {brief.get(key)}")
    return 0


def cmd_plan(args) -> int:
    brief = json.loads(Path(args.brief).read_text(encoding="utf-8"))
    plan = build_plan(args.requirement, brief, args.budget)
    atomic_write_json(args.out, plan)
    print(f"OK plan written to {args.out}")
    print(f"   locked constraints: {len(plan['locked_constraints'])}")
    print(f"   acceptance gates:   {len(plan['acceptance'])}")
    return 0


def cmd_check(args) -> int:
    ok, detail = check_doctor() if args.what == "doctor" else check_sessions()
    print(("PASS " if ok else "FAIL ") + detail)
    return 0 if ok else 1


def cmd_new(args) -> int:
    try:
        p = create_project(args.root, args.name, force=args.force)
    except Exception as exc:
        print("FAIL %s" % exc)
        return 1
    print("OK project created: %s" % p)
    for sub, st in package_status(p).items():
        print("   %-22s files=%d" % (sub, st["files"]))
    return 0


def cmd_explain(args) -> int:
    try:
        out = write_explanation(args.project)
    except Exception as exc:
        print("FAIL %s" % exc)
        return 1
    print("OK explanation written: %s" % out)
    return 0


def cmd_spec(args) -> int:
    res = write_spec(args.project, force=args.force)
    print("OK spec dir: %s" % res["dir"])
    if res["written"]:
        print("   written: %s" % ", ".join(res["written"]))
    if res["skipped"]:
        print("   kept (human-edited): %s  (use --force to overwrite)" % ", ".join(res["skipped"]))
    return 0


def cmd_datasheet(args) -> int:
    if args.verify_project:
        proj = Path(args.verify_project)
        nl = json.loads((proj / "netlist.json").read_text(encoding="utf-8"))
        traces = json.loads((proj / "traces.json").read_text(encoding="utf-8")) if (proj / "traces.json").exists() else []
        fps = load_project_footprints(proj)
        res = verify_project_against_datasheets(proj, nl, footprints=fps, traces=traces)
        if args.out:
            atomic_write_json(args.out, res)
        print("OK datasheet verify: checked=%d violations=%d warnings=%d" % (
            len(res["checked_components"]), len(res["violations"]), len(res["warnings"])))
        for v in res["violations"]:
            print("   FAIL %s [%s]: %s" % (v["rule"], v["refdes"], v["detail"]))
        return 0 if res["passed"] else 1
    parsed = parse_datasheet(args.file)
    if args.out:
        save_datasheet_summary(parsed, args.out)
    print("OK datasheet[%s]: part=%s pkg=%s pins=%d params=%d diagrams=%d confidence=%s" % (
        parsed["status"], parsed["part_number"], parsed["package"], len(parsed["pins"]),
        len(parsed["parameters"]), len(parsed["diagrams"]), parsed["confidence"]))
    for w in parsed["warnings"]:
        print("   WARN: %s" % w)
    for e in parsed["errors"]:
        print("   FAIL: %s" % e)
    return 0 if parsed["status"] == "ok" else 1



def cmd_ds_handoff(args) -> int:
    bundle = run_v3_handoff(
        pdf_path=args.pdf, part_number=args.part, output_dir=args.out,
        lcsc_id=args.lcsc, vendor_url=args.vendor_url,
        render_images=not args.no_render, extract_tables=not args.no_tables,
        extract_curves=not args.no_curves, max_render_pages=args.max_render_pages,
        curve_scale=args.curve_scale, enable_network=not args.offline,
    )
    crops = bundle.get("curve_crops", [])
    direct_n = sum(1 for c in crops if c.get("extraction_mode") == "direct_vector_data")
    ver = bundle.get("pipeline_version") or get_pipeline_version() or "unknown"
    print("OK ds-handoff[v%s]: part=%s sections=%d curves=%d (vector=%d, roi=%d) resources=%d -> %s" % (
        ver, args.part,
        len(bundle.get("sections_summary", [])), len(crops), direct_n, len(crops) - direct_n,
        len(bundle.get("simulation_resources", [])), args.out))
    return 0


def cmd_ds_analyze(args) -> int:
    api_key = args.api_key or os.environ.get("OPENAI_API_KEY", "")
    if not api_key:
        print("FAIL ds-analyze: --api-key or OPENAI_API_KEY required", file=sys.stderr)
        return 2
    res = run_v3_analyze(
        pdf_path=args.pdf, part_number=args.part, output_dir=args.out,
        api_key=api_key, model=args.model, base_url=args.base_url,
        enable_vision=args.vision, lcsc_id=args.lcsc, vendor_url=args.vendor_url,
        vin_v=args.vin, ta_c=args.ta, power_loss_w=args.ploss, enable_network=not args.offline,
    )
    ver = res.get("pipeline_version") or get_pipeline_version() or "unknown"
    print("ds-analyze[v%s]: part=%s hard_checks_passed=%s -> %s" % (
        ver, res["part_number"], res["hard_checks_passed"], args.out))
    return 0 if res["hard_checks_passed"] else 1


def cmd_ds_validate(args) -> int:
    if args.selftest:
        ok = run_v3_selftest()
        if not ok:
            print(f"FAIL ds-validate: {PIPELINE_FILENAME} not found")
            return 1
        return 0
    if not args.pack:
        print("FAIL ds-validate: provide --pack <knowledge_pack.json> or --selftest")
        return 2
    data = json.loads(Path(args.pack).read_text(encoding="utf-8"))
    top = {"ta_c": args.ta}
    if args.vin is not None:
        top["vin_v"] = args.vin
    if args.ploss is not None:
        top["power_loss_w"] = args.ploss
    res = validate_v3_knowledge_pack_dict(data, target_operating_point=top if len(top) > 1 else None)
    if args.out:
        atomic_write_json(args.out, res)
    print("ds-validate[%s]: part=%s passed=%s hard_fails=%d warnings=%d" % (
        res["validator"], res["part_number"], res["passed"], len(res["hard_fails"]), len(res["warnings"])))
    return 0 if res["passed"] else 1


def cmd_skill_audit(args) -> int:
    if args.route:
        res = resolve_for_task(args.route)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"SKILL ROUTE [{res['task']}] — {res['description']} ({res['count']} assets)")
            for a in res["assets"]:
                print(f"  - [{a['call_mode']}] {a['path']} -> {a['invoked_via']}")
        return 0
    rep = audit_coverage(args.root)
    if args.out:
        atomic_write_json(args.out, rep)
    pv = get_pipeline_version()
    print("SKILL AUDIT: pkg=%s files=%d registry=%d unmapped=%d missing_in_docs=%d passed=%s v3_pipeline=%s" % (
        __version__, rep["total_files_scanned"], rep["registry_entries"], len(rep["unmapped_files"]),
        len(rep["registry_missing_in_skill_docs"]), rep["passed"], pv or is_v3_pipeline_available()))
    return 0 if rep["passed"] else 1


def cmd_sch(args) -> int:
    data = json.loads(Path(args.netlist).read_text(encoding="utf-8"))
    if args.modules:
        modules = json.loads(Path(args.modules).read_text(encoding="utf-8"))
    else:
        modules = {c["refdes"]: c.get("module") or DEFAULT_MODULES.get(c.get("group", "other"), "其他")
                   for c in data.get("components", [])}
    fps = load_project_footprints(args.project) if args.project else None
    res = sch_layout(data, modules)
    res["violations"] = sch_check(res, footprints=fps)
    atomic_write_json(args.out, res)
    errs = [v for v in res["violations"] if v.get("severity", "error") == "error"]
    print("OK schematic: %d zones, %d parts, errors=%d, total_notes=%d" % (
        len(res["zones"]), len(res["components"]), len(errs), len(res["violations"])))
    for v in res["violations"]:
        print("   [%s] %s %s" % (v.get("severity", "error"), v["rule"], v["detail"]))
    return 0 if not errs else 1


def cmd_sch_correct(args) -> int:
    raw = json.loads(Path(args.input).read_text(encoding="utf-8"))
    fps = load_project_footprints(args.project) if args.project else None
    fixed = correct_schematic(raw, footprints=fps)
    atomic_write_json(args.out, fixed)
    errs = [v for v in fixed["violations"] if v.get("severity", "error") == "error"]
    print("OK sch-correct: actions=%d remaining_errors=%d" % (len(fixed["correction_actions"]), len(errs)))
    for a in fixed["correction_actions"]:
        print("   FIX: %s" % a)
    return 0 if not errs else 1


def cmd_sch_build(args) -> int:
    if not (args.project_id or args.create_project or args.project_path):
        raise SystemExit("need --create-project <name>, --project-path <eprj3>, or --project-id <uuid>")
    if args.from_plan:
        comps, nets = plan_to_sch_inputs(args.from_plan)
    elif args.netlist:
        nl_path = Path(args.netlist)
        nl = json.loads(nl_path.read_text(encoding="utf-8"))
        bom_path = Path(args.bom) if args.bom else (nl_path.parent / "bom.json")
        lay_path = Path(args.sch_layout) if args.sch_layout else (nl_path.parent / "sch-layout.json")
        bom_data = json.loads(bom_path.read_text(encoding="utf-8")) if bom_path.exists() else None
        lay_data = json.loads(lay_path.read_text(encoding="utf-8")) if lay_path.exists() else None
        comps, nets = hydrate_sch_components(nl, bom=bom_data, sch_layout=lay_data)
    else:
        raise SystemExit("need --netlist or --from-plan")
    rep = sch_build_run(
        args.project_id, args.schematic, args.page, comps, nets,
        push_to_pcb=not args.no_push, pcb_name=args.pcb,
        session=args.session, create_project_name=args.create_project, project_path=args.project_path,
    )
    atomic_write_json(args.out, rep)
    print(
        "sch-build: placed=%d stubs=%d labels=%d flags=%d netlistChars=%d pcbImported=%s padsWithNet=%d/%d" % (
            len(rep.get("placed", [])), rep.get("stubs", 0), rep.get("labels", 0),
            rep.get("flags", 0), rep.get("netlistChars", 0), rep.get("pcbImported", False),
            rep.get("pcbPadsWithNet", 0), rep.get("pcbPadsTotal", 0),
        )
    )
    ok_nets = (not nets) or (args.no_push) or (rep.get("pcbPadsWithNet", 0) > 0)
    return 0 if not rep.get("errors") and rep.get("netlistChars", 0) > 0 and ok_nets else 1


def cmd_place(args) -> int:
    data = json.loads(Path(args.netlist).read_text(encoding="utf-8"))
    board, parts, nets = parse_netlist(data)
    fps = load_project_footprints(args.project) if args.project else {}
    brief = None
    if args.brief:
        brief = json.loads(Path(args.brief).read_text(encoding="utf-8"))
    elif args.project and (Path(args.project) / "brief.json").exists():
        brief = json.loads((Path(args.project) / "brief.json").read_text(encoding="utf-8"))
    res = place(board, parts, nets, solver=args.solver, seed=args.seed, iters=args.iters,
                footprints=fps, brief=brief)
    atomic_write_json(args.out, res)
    print("OK placement[%s]: %d/%d, total hpwl=%.1f, coverage=%.1f%%" % (
        res["stats"]["solver"], res["stats"]["placed"], res["stats"]["requested"],
        res["stats"]["total_hpwl"], res["stats"]["coverage_ratio"] * 100.0))
    for v in res["violations"]:
        print("   VIOLATION %s: %s (%s)" % (v["refdes"], v["kind"], v["detail"]))
    return 0 if not res["violations"] else 1


def cmd_route(args) -> int:
    net = json.loads(Path(args.netlist).read_text(encoding="utf-8"))
    board, parts, nets = parse_netlist(net)
    placement = json.loads(Path(args.placement).read_text(encoding="utf-8"))
    fps = load_project_footprints(args.project) if args.project else {}
    holes = placement.get("mounting_holes") or []
    res = route(board.w, board.h, placement["placements"], nets,
                width_mm=args.width, clearance_mm=args.clearance,
                grid_mm=args.grid, layers=args.layers, footprints=fps,
                allow_45=not args.ortho_only, mounting_holes=holes)
    atomic_write_json(args.out, res)
    print("OK route[%s]: %d segments, %d vias (%d return-GND), %d unrouted (grid %.2fmm, %d layers)" % (
        res.get("engine", "pathfinder-45"),
        res["stats"]["segments"], res["stats"]["vias"], res["stats"].get("return_gnd_vias", 0),
        res["stats"]["unrouted"], res["stats"]["grid_mm"], res["stats"]["layers"]))
    for u in res["unrouted"]:
        print("   UNROUTED %s: %s -> %s" % (u["net"], u["from"], u["to"]))
    if args.emit_js:
        atomic_write_text(args.emit_js, to_eda_js(res, width_mm=args.width))
    return 0 if not res["unrouted"] and not res.get("violations") else 1


def cmd_sim_export(args) -> int:
    out = export_simulation_package(args.project, ambient_c=args.ambient)
    s = out["sim"]["summary"]
    print("OK sim-export: nets=%d hard=%d risks=%d passed=%s" % (
        s["nets_analyzed"], s["hard_violations"], s["risks"], s["passed"]))
    print("   context: %s" % out["json_path"])
    print("   spice:   %s" % out["spice_path"])
    print("   llm:     %s" % out["prompt_path"])
    return 0 if s["passed"] else 1


def cmd_autoroute(args) -> int:
    if args.engine == "freerouting":
        res = run_freerouting_cli(args.dsn, args.ses, jar_path=args.jar, max_passes=args.passes)
        if args.out:
            atomic_write_json(args.out, res)
        print(("OK " if res["ok"] else "FAIL ") + f"freerouting: {res.get('error') or res.get('ses_path')}")
        return 0 if res["ok"] else 1
    cfg = json.loads(Path(args.config).read_text(encoding="utf-8")) if args.config else None
    js = build_ultra_fast_script(cfg)
    if args.emit_js:
        atomic_write_text(args.emit_js, js)
        print(f"OK ULTRA_FAST script written: {args.emit_js}")
        return 0
    session = eda.open_project(headless=True)
    try:
        rep = eda.invoke(session, js, timeout_ms=300000)
    finally:
        eda.close(session)
    if args.out:
        atomic_write_json(args.out, rep)
    print("autoroute[ULTRA_FAST]: job=%s errors=%d" % (rep.get("jobId"), len(rep.get("errors", []))))
    return 0 if not rep.get("errors") else 1


def cmd_build(args) -> int:
    routes = json.loads(Path(args.routes).read_text(encoding="utf-8"))
    rep = build_board(routes, args.name, pcb_name=args.pcb, width_mm=args.width,
                      run_drc=not args.no_drc, keep=args.keep, layers=args.layers)
    atomic_write_json(args.out, rep)
    print("build steps: %s" % ", ".join(rep.get("steps", [])))
    if "drc" in rep:
        print("DRC passed: %s" % rep["drc"])
    return 0 if not rep.get("errors") and not rep.get("fatal") else 1


def cmd_footprint_export(args) -> int:
    project = Path(args.project)
    if args.parts:
        pairs = [p.split("=", 1) for p in args.parts.split(",") if "=" in p]
        specs = [{"refdes": r.strip(), "device": d.strip()} for r, d in pairs]
    else:
        bom = json.loads((project / "bom.json").read_text(encoding="utf-8"))
        specs = [{"refdes": b["refdes"], "device": b.get("part", "")} for b in bom if not b.get("dnp")]
    res = export_footprints(project, specs)
    print("written: %s" % (", ".join(res["written"]) or "-"))
    if res["errors"]:
        print("errors: %s" % "; ".join(res["errors"]))
    return 1 if res.get("fatal") else 0


def cmd_bom_check(args) -> int:
    bom = json.loads(Path(args.bom).read_text(encoding="utf-8"))
    nl = json.loads(Path(args.netlist).read_text(encoding="utf-8")) if args.netlist else None
    res = validate_bom(bom, netlist=nl, budget_cny=args.budget)
    print("BOM check: total=%.2f CNY populated=%d dnp=%d violations=%d" % (
        res["total_cny"], res["populated_count"], len(res["dnp"]), len(res["violations"])))
    for v in res["violations"]:
        print("   FAIL %s: %s" % (v["rule"], v["detail"]))
    return 0 if res["passed"] else 1


def cmd_gate(args) -> int:
    md_p, json_p, rep = write_gate_report(args.project)
    print(f"GATE verdict={rep['verdict']} hard={len(rep['hard_violations'])} risks={len(rep['risks'])} insufficient={len(rep['insufficient'])}")
    print(f"   report: {md_p}")
    return 0 if not rep["hard_violations"] else 1


def cmd_rev_check(args) -> int:
    base_plan = json.loads(Path(args.base_plan).read_text(encoding="utf-8"))
    rev_brief = json.loads(Path(args.revised_brief).read_text(encoding="utf-8"))
    allowed = [x.strip() for x in (args.allow or "").split(",") if x.strip()]
    res = check_locked_constraints(base_plan, rev_brief, allowed_changes=allowed)
    if args.out:
        atomic_write_json(args.out, res)
    print("rev-check: passed=%s unauthorized=%d" % (res["passed"], len(res["unauthorized_changes"])))
    for u in res["unauthorized_changes"]:
        print("   LOCKED VIOLATION: %s" % u)
    return 0 if res["passed"] else 1


def cmd_probe_api(args) -> int:
    rep = probe_api()
    atomic_write_json(args.out, rep)
    print(f"OK probe-api written to {args.out} (namespaces={rep.get('totalNamespaces')})")
    return 0


def cmd_cleanup(args) -> int:
    script = "\n".join([
        "const out = [];",
        "const ids = await eda.dmt_Project.getAllProjectsUuid() || [];",
        "for (const id of ids) {",
        "  let info = null;",
        "  try { info = await eda.dmt_Project.getProjectInfo(id); } catch (e) { continue; }",
        "  const name = String((info && info.friendlyName) || '');",
        "  if (name.toLowerCase().indexOf(%s) !== 0) continue;" % json.dumps(args.prefix.lower()),
        "  if (%s) { const ok = await eda.dmt_Project.deleteProject(id); out.push(name + (ok ? ' deleted' : ' failed')); }" % ("true" if args.yes else "false"),
        "  else { out.push(name); }",
        "}",
        "return { items: out, total: ids.length };",
    ])
    session = eda.open_project(headless=True)
    try:
        rep = eda.invoke(session, script, timeout_ms=120000)
    finally:
        eda.close(session)
    for item in rep.get("items", []):
        print("   " + item)
    if args.yes:
        for p in eda.remove_probe_project(args.prefix):
            print("   dir removed: " + p)
    return 0




def cmd_topo_check(args) -> int:
    proj = Path(args.project)
    netlist = json.loads((proj / "netlist.json").read_text(encoding="utf-8"))
    routes = json.loads((proj / "routes.json").read_text(encoding="utf-8"))
    planes_p = Path(args.planes) if args.planes else (proj / "planes.json")
    planes = json.loads(planes_p.read_text(encoding="utf-8")) if planes_p.exists() else {}
    brief_p = proj / "brief.json"
    layers = int(json.loads(brief_p.read_text(encoding="utf-8")).get("layers", 2)) if brief_p.exists() else 2
    res = topology.evaluate_topology(netlist, routes, planes, layers=layers)
    if args.out:
        atomic_write_json(args.out, res)
    print(f"TOPO CHECK: passed={res['passed']} hard={len(res['hard_violations'])} risks={len(res['risks'])} planes={res['planes_checked']}")
    return 0 if res["passed"] else 1


def cmd_design_check(args) -> int:
    proj = Path(args.project)
    meta = json.loads((proj / "board-meta.json").read_text(encoding="utf-8"))
    pl_p, nl_p = proj / "placement.json", proj / "netlist.json"
    pl = json.loads(pl_p.read_text(encoding="utf-8")) if pl_p.exists() else None
    nl = json.loads(nl_p.read_text(encoding="utf-8")) if nl_p.exists() else None
    res = design_rules.evaluate_design_rules(meta, placement=pl, netlist=nl)
    if args.out:
        atomic_write_json(args.out, res)
    print(f"DESIGN CHECK: passed={res['passed']} hard={len(res['hard_violations'])} risks={len(res['risks'])}")
    return 0 if res["passed"] else 1


def cmd_drc_guard(args) -> int:
    if args.action == "lock":
        cfg = json.loads(Path(args.rules).read_text(encoding="utf-8"))
        lock = drc_guard.create_drc_lock(cfg, source=str(args.rules))
        drc_guard.save_drc_lock(lock, args.lock)
        print(f"OK DRC rules locked: {args.lock} sha256={lock['sha256'][:12]}")
        return 0
    if args.action == "verify":
        lock = json.loads(Path(args.lock).read_text(encoding="utf-8"))
        cur = json.loads(Path(args.rules).read_text(encoding="utf-8"))
        res = drc_guard.verify_drc_rules(lock, cur)
        print(f"DRC GUARD: passed={res['passed']} violations={len(res['violations'])}")
        return 0 if res["passed"] else 1
    print(drc_guard.build_drc_snapshot_js())
    return 0


def cmd_recipe(args) -> int:
    if args.step == "all":
        written = recipes.export_all_recipes(args.out, project_name=args.project_name)
        print(f"OK exported {len(written)} L4 recipes to {args.out}")
        return 0
    js = recipes.render_recipe_js(args.step, project_name=args.project_name)
    if args.out:
        p = Path(args.out)
        if p.is_dir():
            p = p / f"step{str(args.step).zfill(2)}.js"
        atomic_write_text(p, js)
    else:
        print(js)
    return 0


def cmd_rev_merge(args) -> int:
    base = json.loads(Path(args.base).read_text(encoding="utf-8"))
    human = json.loads(Path(args.human).read_text(encoding="utf-8"))
    agent = json.loads(Path(args.agent).read_text(encoding="utf-8"))
    res = revision.three_way_merge_records(base, human, agent, key=args.key)
    if args.out:
        atomic_write_json(args.out, res)
    print(f"REV MERGE: merged={len(res['merged'])} human_preserved={len(res['human_preserved'])} agent_applied={len(res['agent_applied'])} conflicts={len(res['conflicts'])}")
    return 0


def cmd_pcb_route(args) -> int:
    if not (args.project_id or args.project_path or args.session):
        raise SystemExit("need --project-path <eprj3>, --project-id <uuid>, or --session <sid>")
    rep = pcb_route.route_project_pcb(
        project_id=args.project_id,
        project_path=args.project_path,
        session=args.session,
        layers=args.layers,
        critical_max_priority=args.critical_max_priority,
        grid_mm=args.grid,
        clearance_mm=args.clearance,
        drc_out=args.drc_out,
        drc_lock_out=args.drc_lock_out,
    )
    atomic_write_json(args.out, rep)
    s = rep.get("drcSummary") or {}
    print(
        "pcb-route: drcPassed=%s totalViolations=%d designViolations=%d connErrors=%d sameFpDefects=%d drcGuardPassed=%s" % (
            rep.get("drcPassed", False),
            s.get("total_violations", -1),
            s.get("design_violations", -1),
            s.get("connection_errors", -1),
            s.get("same_footprint_library_defects", -1),
            (rep.get("drcGuard") or {}).get("passed", False),
        )
    )
    return 0 if rep.get("ok") and s.get("design_violations", 1) == 0 else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="duxing-pcb", description="Contract-first PCB agent")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("brief", help="validate answers and write physical brief")
    b.add_argument("--answers", help="inline JSON answers")
    b.add_argument("--answers-file", help="path to JSON answers file")
    b.add_argument("--out", default="brief.json")
    b.set_defaults(func=cmd_brief)

    pl = sub.add_parser("plan", help="build design contract from requirement")
    pl.add_argument("--requirement", required=True)
    pl.add_argument("--brief", default="brief.json")
    pl.add_argument("--budget", type=float, default=None)
    pl.add_argument("--out", default="plan.json")
    pl.set_defaults(func=cmd_plan)

    n = sub.add_parser("new", help="create project folder with fixed layout")
    n.add_argument("name")
    n.add_argument("--root", default=".")
    n.add_argument("--force", action="store_true")
    n.set_defaults(func=cmd_new)

    e = sub.add_parser("explain", help="render 工程解读/解读.md + 计算明细.csv")
    e.add_argument("project")
    e.set_defaults(func=cmd_explain)

    sp = sub.add_parser("spec", help="write 规格/requirements, design, tasks")
    sp.add_argument("project")
    sp.add_argument("--force", action="store_true")
    sp.set_defaults(func=cmd_spec)

    ds = sub.add_parser("datasheet", help="parse any datasheet in code or verify project L2")
    ds.add_argument("--file", default=None, help="single datasheet file (.pdf/.md/.html/.txt/.json)")
    ds.add_argument("--verify-project", default=None, help="verify project netlist/footprints against 数据手册/")
    ds.add_argument("--out", default=None)
    ds.set_defaults(func=cmd_datasheet)

    sc = sub.add_parser("sch", help="schematic layout with full S-1..S-6 + ERC gate")
    sc.add_argument("--netlist", required=True)
    sc.add_argument("--modules", default=None)
    sc.add_argument("--project", default=None)
    sc.add_argument("--out", default="sch-layout.json")
    sc.set_defaults(func=cmd_sch)

    scc = sub.add_parser("sch-correct", help="auto-correct schematic S-1..S-6 violations")
    scc.add_argument("--input", required=True)
    scc.add_argument("--project", default=None)
    scc.add_argument("--out", required=True)
    scc.set_defaults(func=cmd_sch_correct)

    sb = sub.add_parser("sch-build", help="write schematic via Source API and push netlist to PCB")
    sb.add_argument("--project-id", default=None, help="existing project UUID (use with --session)")
    sb.add_argument("--session", default=None, help="reuse an existing lceda-pro session ID")
    sb.add_argument("--create-project", default=None, help="create+open+build inside ONE headless session (recommended)")
    sb.add_argument("--project-path", default=None, help="open an existing .eprj3 project path")
    sb.add_argument("--schematic", default="Schematic1")
    sb.add_argument("--page", default="P1")
    sb.add_argument("--netlist", default=None)
    sb.add_argument("--bom", default=None, help="optional bom.json for device resolution")
    sb.add_argument("--sch-layout", default=None, help="optional sch-layout.json for x/y")
    sb.add_argument("--from-plan", default=None, help="datasheet pipeline *_jlceda_plan.json")
    sb.add_argument("--pcb", default="PCB1")
    sb.add_argument("--no-push", action="store_true")
    sb.add_argument("--out", default="sch-build-report.json")
    sb.set_defaults(func=cmd_sch_build)

    pc = sub.add_parser("place", help="deterministic placement with hole keepouts & edge pinning")
    pc.add_argument("--netlist", required=True)
    pc.add_argument("--out", default="placement.json")
    pc.add_argument("--solver", choices=["greedy", "anneal"], default="greedy")
    pc.add_argument("--project", default=None)
    pc.add_argument("--brief", default=None)
    pc.add_argument("--seed", type=int, default=0)
    pc.add_argument("--iters", type=int, default=2000)
    pc.set_defaults(func=cmd_place)

    rt = sub.add_parser("route", help="topology-aware layered real-pad 45-deg PathFinder router")
    rt.add_argument("--netlist", required=True)
    rt.add_argument("--placement", required=True)
    rt.add_argument("--out", default="routes.json")
    rt.add_argument("--width", type=float, default=0.25)
    rt.add_argument("--clearance", type=float, default=0.2)
    rt.add_argument("--grid", type=float, default=0.5)
    rt.add_argument("--layers", type=int, default=2)
    rt.add_argument("--project", default=None)
    rt.add_argument("--ortho-only", action="store_true", help="disable 45-degree diagonal moves")
    rt.add_argument("--emit-js", default=None)
    rt.set_defaults(func=cmd_route)

    sm = sub.add_parser("sim-export", help="export current/thermal/loop simulation + LLM review packet")
    sm.add_argument("project")
    sm.add_argument("--ambient", type=float, default=25.0)
    sm.set_defaults(func=cmd_sim_export)

    ar = sub.add_parser("autoroute", help="run JLCEDA ULTRA_FAST job model or Freerouting jar")
    ar.add_argument("--engine", choices=["ultra-fast", "freerouting"], default="ultra-fast")
    ar.add_argument("--config", default=None, help="JSON engineConfig for ULTRA_FAST")
    ar.add_argument("--emit-js", default=None, help="write ULTRA_FAST JS without executing")
    ar.add_argument("--dsn", default=None)
    ar.add_argument("--ses", default=None)
    ar.add_argument("--jar", default=str(locate_freerouting_jar() or ""))
    ar.add_argument("--passes", type=int, default=20)
    ar.add_argument("--out", default=None)
    ar.set_defaults(func=cmd_autoroute)

    bl = sub.add_parser("build", help="write routes into EasyEDA (2/4/6 layers) and run native DRC")
    bl.add_argument("--routes", required=True)
    bl.add_argument("--name", required=True)
    bl.add_argument("--pcb", default="PCB1")
    bl.add_argument("--width", type=float, default=0.25)
    bl.add_argument("--layers", type=int, choices=[2, 4, 6], default=2)
    bl.add_argument("--out", default="build-report.json")
    bl.add_argument("--no-drc", action="store_true")
    bl.add_argument("--keep", action="store_true")
    bl.set_defaults(func=cmd_build)

    fe = sub.add_parser("footprint-export", help="export exact footprints from EDA library")
    fe.add_argument("--project", required=True)
    fe.add_argument("--parts", default=None)
    fe.set_defaults(func=cmd_footprint_export)

    bc = sub.add_parser("bom-check", help="validate BOM sync, URLs and budget")
    bc.add_argument("--bom", required=True)
    bc.add_argument("--netlist", default=None)
    bc.add_argument("--budget", type=float, default=None)
    bc.set_defaults(func=cmd_bom_check)

    gt = sub.add_parser("gate", help="run full project gate and output tri-partite review report")
    gt.add_argument("project")
    gt.set_defaults(func=cmd_gate)

    rv = sub.add_parser("rev-check", help="verify incremental revision preserves locked constraints")
    rv.add_argument("--base-plan", required=True)
    rv.add_argument("--revised-brief", required=True)
    rv.add_argument("--allow", default="", help="comma-separated authorized changed fields")
    rv.add_argument("--out", default=None)
    rv.set_defaults(func=cmd_rev_check)

    pr = sub.add_parser("probe-api", help="read-only probe for local lceda-pro runtime limits")
    pr.add_argument("--out", default="cli-runtime-probe.json")
    pr.set_defaults(func=cmd_probe_api)

    cl = sub.add_parser("cleanup", help="list/delete probe projects by name prefix")
    cl.add_argument("--prefix", default="duxing-test")
    cl.add_argument("--yes", action="store_true")
    cl.set_defaults(func=cmd_cleanup)

    c = sub.add_parser("check", help="connection and session checks")
    c.add_argument("what", choices=["doctor", "sessions"])
    c.set_defaults(func=cmd_check)

    dsh = sub.add_parser("ds-handoff", help="zero-API-key datasheet pipeline handoff bundle")
    dsh.add_argument("--pdf", required=True); dsh.add_argument("--part", required=True)
    dsh.add_argument("--lcsc", default=""); dsh.add_argument("--vendor-url", default="")
    dsh.add_argument("--no-render", action="store_true"); dsh.add_argument("--no-tables", action="store_true")
    dsh.add_argument("--no-curves", action="store_true"); dsh.add_argument("--offline", action="store_true")
    dsh.add_argument("--max-render-pages", type=int, default=4); dsh.add_argument("--curve-scale", type=float, default=2.6)
    dsh.add_argument("--out", default="./duxing_out"); dsh.set_defaults(func=cmd_ds_handoff)

    dsa = sub.add_parser("ds-analyze", help="automated Vision/LLM datasheet pipeline")
    dsa.add_argument("--pdf", required=True); dsa.add_argument("--part", required=True)
    dsa.add_argument("--lcsc", default=""); dsa.add_argument("--vendor-url", default="")
    dsa.add_argument("--api-key", default=""); dsa.add_argument("--base-url", default="https://api.openai.com/v1")
    dsa.add_argument("--model", default="gpt-4o-mini"); dsa.add_argument("--vision", action="store_true")
    dsa.add_argument("--offline", action="store_true"); dsa.add_argument("--vin", type=float, default=None)
    dsa.add_argument("--ta", type=float, default=25.0); dsa.add_argument("--ploss", type=float, default=None)
    dsa.add_argument("--out", default="./duxing_out"); dsa.set_defaults(func=cmd_ds_analyze)

    dsv = sub.add_parser("ds-validate", help="validate ComponentKnowledgePack JSON or run --selftest")
    dsv.add_argument("--pack", default=None); dsv.add_argument("--selftest", action="store_true")
    dsv.add_argument("--vin", type=float, default=None); dsv.add_argument("--ta", type=float, default=25.0)
    dsv.add_argument("--ploss", type=float, default=None); dsv.add_argument("--out", default=None)
    dsv.set_defaults(func=cmd_ds_validate)

    sa = sub.add_parser("skill-audit", help="verify 100%% file coverage or resolve task -> skill assets")
    sa.add_argument("--root", default="."); sa.add_argument("--route", default=None)
    sa.add_argument("--json", action="store_true"); sa.add_argument("--out", default=None)
    sa.set_defaults(func=cmd_skill_audit)
    tc = sub.add_parser("topo-check", help="run 12-class topology & reference-plane projection gate (P2/P3/P6/P8/P9/P10)")
    tc.add_argument("project"); tc.add_argument("--planes", default=""); tc.add_argument("--out", default="")
    tc.set_defaults(func=cmd_topo_check)

    dc = sub.add_parser("design-check", help="run T2/T3/R1/R2/D2/D3/D4/D5 deterministic design rule checks")
    dc.add_argument("project"); dc.add_argument("--out", default="")
    dc.set_defaults(func=cmd_design_check)

    dg = sub.add_parser("drc-guard", help="lock or verify DRC rule configuration SHA-256 anti-tamper guard")
    dg.add_argument("action", choices=["lock", "verify", "emit-js"]); dg.add_argument("--rules", default="drc-rules.json"); dg.add_argument("--lock", default="drc-rules.lock.json")
    dg.set_defaults(func=cmd_drc_guard)

    rcp = sub.add_parser("recipe", help="export 10-step L4 orchestration EasyEDA Pro JS recipes")
    rcp.add_argument("--step", default="all"); rcp.add_argument("--project-name", default="DuXing-Board"); rcp.add_argument("--out", default="")
    rcp.set_defaults(func=cmd_recipe)

    rm = sub.add_parser("rev-merge", help="3-way merge base/human/agent records (human wins conflicts)")
    rm.add_argument("--base", required=True); rm.add_argument("--human", required=True); rm.add_argument("--agent", required=True); rm.add_argument("--key", default="refdes"); rm.add_argument("--out", default="")
    rm.set_defaults(func=cmd_rev_merge)

    pr2 = sub.add_parser("pcb-route", help="M2 hybrid routing (12-class critical nets + EasyEDA autoRouting + DRC guard)")
    pr2.add_argument("--project-id", default=None, help="project UUID (or name prefix)")
    pr2.add_argument("--project-path", default=None, help="path to .eprj3 project directory (recommended)")
    pr2.add_argument("--session", default=None, help="optional existing lceda-pro session ID")
    pr2.add_argument("--layers", type=int, choices=[2, 4, 6], default=2)
    pr2.add_argument("--critical-max-priority", type=int, default=2, help="max topology priority routed before autoRouting (0..3)")
    pr2.add_argument("--grid", type=float, default=0.5)
    pr2.add_argument("--clearance", type=float, default=0.2)
    pr2.add_argument("--out", default="evidence/m2-route-report.json")
    pr2.add_argument("--drc-out", default="evidence/m2-drc-report.json")
    pr2.add_argument("--drc-lock-out", default="evidence/m2-drc-rules.lock.json")
    pr2.set_defaults(func=cmd_pcb_route)

    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

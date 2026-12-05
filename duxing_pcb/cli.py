# -*- coding: utf-8 -*-
"""Command line entry point."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .check import check_doctor, check_sessions
from .package import create_project, package_status
from . import eda
from .footprint import load_project_footprints
from .footprint_export import export_footprints
from .placement import parse_netlist, place
from .router import route, to_eda_js
from .schematic import check as sch_check, layout as sch_layout
from .builder import build as build_board
from .report import write_explanation
from .sdd import write_spec
from .plan import build_plan
from .spec import PHYSICAL_FIELDS, BriefError, build_brief, save_brief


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
    out = Path(args.out)
    save_brief(brief, out)
    print(f"OK brief written to {out}")
    for key in PHYSICAL_FIELDS:
        print(f"   {key} = {brief.get(key)}")
    return 0


def cmd_plan(args) -> int:
    brief = json.loads(Path(args.brief).read_text(encoding="utf-8"))
    plan = build_plan(args.requirement, brief, args.budget)
    out = Path(args.out)
    with out.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(plan, ensure_ascii=False, indent=2))
    print(f"OK plan written to {out}")
    print(f"   locked constraints: {len(plan['locked_constraints'])}")
    print(f"   acceptance gates:   {len(plan['acceptance'])}")
    print(f"   open questions:     {len(plan['open_questions'])}")
    return 0


def cmd_check(args) -> int:
    if args.what == "doctor":
        ok, detail = check_doctor()
    else:
        ok, detail = check_sessions()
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


def cmd_place(args) -> int:
    data = json.loads(Path(args.netlist).read_text(encoding="utf-8"))
    board, parts, nets = parse_netlist(data)
    fps = load_project_footprints(args.project) if args.project else {}
    res = place(board, parts, nets, solver=args.solver, seed=args.seed, iters=args.iters,
                footprints=fps)
    with Path(args.out).open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(res, ensure_ascii=False, indent=2))
    print("OK placement[%s]: %d/%d, total hpwl=%.1f" % (
        res["stats"]["solver"], res["stats"]["placed"], res["stats"]["requested"],
        res["stats"]["total_hpwl"]))
    for v in res["violations"]:
        print("   VIOLATION %s: %s (%s)" % (v["refdes"], v["kind"], v["detail"]))
    return 0 if not res["violations"] else 1


def cmd_route(args) -> int:
    net = json.loads(Path(args.netlist).read_text(encoding="utf-8"))
    board, parts, nets = parse_netlist(net)
    placement = json.loads(Path(args.placement).read_text(encoding="utf-8"))
    fps = load_project_footprints(args.project) if args.project else {}
    res = route(board.w, board.h, placement["placements"], nets,
                width_mm=args.width, clearance_mm=args.clearance,
                grid_mm=args.grid, layers=args.layers, footprints=fps)
    with Path(args.out).open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(res, ensure_ascii=False, indent=2))
    print("OK route: %d segments, %d vias, %d unrouted (grid %.1fmm, %d layers)" % (
        res["stats"]["segments"], res["stats"]["vias"], res["stats"]["unrouted"],
        res["stats"]["grid_mm"], res["stats"]["layers"]))
    for u in res["unrouted"]:
        print("   UNROUTED %s: %s -> %s" % (u["net"], u["from"], u["to"]))
    if args.emit_js:
        with Path(args.emit_js).open("w", encoding="utf-8", newline="\n") as fh:
            fh.write(to_eda_js(res, width_mm=args.width))
        print("   eda js -> %s" % args.emit_js)
    return 0 if not res["unrouted"] else 1


def cmd_build(args) -> int:
    routes = json.loads(Path(args.routes).read_text(encoding="utf-8"))
    rep = build_board(routes, args.name, pcb_name=args.pcb,
                      width_mm=args.width, run_drc=not args.no_drc, keep=args.keep)
    with Path(args.out).open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(rep, ensure_ascii=False, indent=2))
    print("build steps: %s" % ", ".join(rep.get("steps", [])))
    if rep.get("errors"):
        print("errors: %s" % "; ".join(rep["errors"]))
    if "drc" in rep:
        print("DRC passed: %s" % rep["drc"])
    print("project: %s" % rep.get("createProject"))
    return 0 if not rep.get("errors") and not rep.get("fatal") else 1


def cmd_footprint_export(args) -> int:
    project = Path(args.project)
    bom_path = project / "bom.json"
    if args.parts:
        pairs = [p.split("=", 1) for p in args.parts.split(",") if "=" in p]
        specs = [{"refdes": r.strip(), "device": d.strip()} for r, d in pairs]
    else:
        bom = json.loads(bom_path.read_text(encoding="utf-8"))
        specs = [{"refdes": b["refdes"], "device": b.get("part", "")} for b in bom
                 if not b.get("dnp")]
    res = export_footprints(project, specs)
    print("written: %s" % (", ".join(res["written"]) or "-"))
    if res["errors"]:
        print("errors: %s" % "; ".join(res["errors"]))
    if res.get("fatal"):
        print("fatal: %s" % res["fatal"])
        return 1
    return 0


DEFAULT_MODULES = {"connector": "接口", "power": "电源", "mcu": "主控", "other": "其他"}


def cmd_sch(args) -> int:
    data = json.loads(Path(args.netlist).read_text(encoding="utf-8"))
    if args.modules:
        modules = json.loads(Path(args.modules).read_text(encoding="utf-8"))
    else:
        modules = {c["refdes"]: DEFAULT_MODULES.get(c.get("group", "other"), "其他")
                   for c in data.get("components", [])}
    res = sch_layout(data, modules)
    res["violations"] = sch_check(res)
    with Path(args.out).open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(res, ensure_ascii=False, indent=2))
    print("OK schematic: %d zones, %d parts, violations=%d" % (
        len(res["zones"]), len(res["components"]), len(res["violations"])))
    for v in res["violations"]:
        print("   %s %s" % (v["rule"], v["detail"]))
    return 0 if not res["violations"] else 1


def cmd_cleanup(args) -> int:
    script = "\n".join([
        "const out = [];",
        "const ids = await eda.dmt_Project.getAllProjectsUuid() || [];",
        "for (const id of ids) {",
        "  let info = null;",
        "  try { info = await eda.dmt_Project.getProjectInfo(id); } catch (e) { continue; }",
        "  const name = String((info && info.friendlyName) || \"\");",
        "  if (name.toLowerCase().indexOf(%s) !== 0) continue;" % json.dumps(args.prefix.lower()),
        "  if (%s) { const ok = eda.dmt_Project.deleteProject(id); out.push(name + (ok ? \" deleted\" : \" failed\")); }" % ("true" if args.yes else "false"),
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
    if not rep.get("items"):
        print("   (api: none)")
    if args.yes:
        removed = [p for p in eda.remove_probe_project(args.prefix)]
        for p in removed:
            print("   dir removed: " + p)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="duxing-pcb", description="Contract-first PCB agent")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("brief", help="validate answers and write the physical brief")
    b.add_argument("--answers", help="inline JSON answers")
    b.add_argument("--answers-file", help="path to a JSON answers file")
    b.add_argument("--out", default="brief.json")
    b.set_defaults(func=cmd_brief)

    pl = sub.add_parser("plan", help="build the design contract from a requirement")
    pl.add_argument("--requirement", required=True)
    pl.add_argument("--brief", default="brief.json")
    pl.add_argument("--budget", type=float, default=None)
    pl.add_argument("--out", default="plan.json")
    pl.set_defaults(func=cmd_plan)

    n = sub.add_parser("new", help="create a project folder with the fixed layout")
    n.add_argument("name")
    n.add_argument("--root", default=".")
    n.add_argument("--force", action="store_true")
    n.set_defaults(func=cmd_new)

    e = sub.add_parser("explain", help="render 工程解读/解读.md from brief/bom/traces")
    e.add_argument("project")
    e.set_defaults(func=cmd_explain)

    sp = sub.add_parser("spec", help="write 规格/requirements, design, tasks (SDD)")
    sp.add_argument("project")
    sp.add_argument("--force", action="store_true", help="overwrite human-edited spec files")
    sp.set_defaults(func=cmd_spec)

    pc = sub.add_parser("place", help="deterministic rule-greedy placement from a netlist")
    pc.add_argument("--netlist", required=True)
    pc.add_argument("--out", default="placement.json")
    pc.add_argument("--solver", choices=["greedy", "anneal"], default="greedy")
    pc.add_argument("--project", default=None, help="load footprints from <project>/元器件的封装和模型",)
    pc.add_argument("--seed", type=int, default=0)
    pc.add_argument("--iters", type=int, default=2000)
    pc.set_defaults(func=cmd_place)

    rt = sub.add_parser("route", help="deterministic maze routing, EasyEDA-compatible output")
    rt.add_argument("--netlist", required=True)
    rt.add_argument("--placement", required=True)
    rt.add_argument("--out", default="routes.json")
    rt.add_argument("--width", type=float, default=0.25)
    rt.add_argument("--clearance", type=float, default=0.3)
    rt.add_argument("--grid", type=float, default=1.0)
    rt.add_argument("--layers", type=int, default=2)
    rt.add_argument("--project", default=None, help="load footprints from <project>/元器件的封装和模型")
    rt.add_argument("--emit-js", default=None, help="write an EasyEDA invoke snippet")
    rt.set_defaults(func=cmd_route)

    bl = sub.add_parser("build", help="write routes into EasyEDA and run native DRC")
    bl.add_argument("--routes", required=True)
    bl.add_argument("--name", required=True, help="project friendly name (use a probe name)")
    bl.add_argument("--pcb", default="PCB1")
    bl.add_argument("--width", type=float, default=0.25)
    bl.add_argument("--out", default="build-report.json")
    bl.add_argument("--no-drc", action="store_true")
    bl.add_argument("--keep", action="store_true", help="keep the probe project (default: delete after run)")
    bl.set_defaults(func=cmd_build)

    fe = sub.add_parser("footprint-export", help="export footprints from the EDA library into the project")
    fe.add_argument("--project", required=True)
    fe.add_argument("--parts", default=None, help='refdes=device pairs, e.g. "U1=NE555,R1=0805"')
    fe.add_argument("--spacing", type=float, default=60.0)
    fe.set_defaults(func=cmd_footprint_export)

    sc = sub.add_parser("sch", help="schematic zone layout with readability gate")
    sc.add_argument("--netlist", required=True)
    sc.add_argument("--modules", default=None, help="refdes -> module name JSON")
    sc.add_argument("--out", default="sch-layout.json")
    sc.set_defaults(func=cmd_sch)

    cl = sub.add_parser("cleanup", help="list/delete probe projects by name prefix")
    cl.add_argument("--prefix", default="duxing-test")
    cl.add_argument("--yes", action="store_true", help="actually delete (otherwise list only)")
    cl.set_defaults(func=cmd_cleanup)

    c = sub.add_parser("check", help="connection and session checks")
    c.add_argument("what", choices=["doctor", "sessions"])
    c.set_defaults(func=cmd_check)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
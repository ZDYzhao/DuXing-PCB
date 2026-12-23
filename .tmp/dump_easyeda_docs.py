# -*- coding: utf-8 -*-
"""Dump the whole EasyEDA Pro `doc api` + `doc format` reference into one folder."""
import json, subprocess, sys, os, time
from pathlib import Path

OUT = Path(r"E:\Documents\deepseek-harness\default-workspace\DuXing-PCB\.tmp\easyeda-docs")
OUT.mkdir(parents=True, exist_ok=True)
CLI = "lceda-pro"

def run(args):
    p = subprocess.run([CLI] + args, capture_output=True)
    raw = p.stdout.decode("utf-8", "replace").strip() or p.stderr.decode("utf-8", "replace").strip()
    try:
        return json.loads(raw)
    except Exception:
        return {"ok": False, "raw": raw[:2000], "argv": args}

def main():
    index = {"api": [], "format": []}
    top = run(["doc", "api"])
    types = (top.get("value") or {}).get("types") or []
    print("api types:", len(types), flush=True)
    for i, t in enumerate(types):
        name = t["name"]
        det = run(["doc", "api", "--class-name", name])
        (OUT / "api").mkdir(exist_ok=True)
        (OUT / "api" / (name + ".json")).write_text(json.dumps(det, ensure_ascii=False), encoding="utf-8")
        methods = ((det.get("value") or {}).get("methods")) or []
        entry = {"name": name, "comment": t.get("comment", ""), "methods": len(methods)}
        index["api"].append(entry)
        if i % 25 == 0:
            print("api", i, name, "methods", len(methods), flush=True)
        # per-method detail only for classes that have methods
        if methods:
            d = OUT / "api" / name
            d.mkdir(exist_ok=True)
            for m in methods:
                mn = m.get("name")
                if not mn: continue
                md = run(["doc", "api", "--class-name", name, "--method-name", mn])
                (d / (mn + ".json")).write_text(json.dumps(md, ensure_ascii=False), encoding="utf-8")
    fmt_top = run(["doc", "format"])
    ftypes = (fmt_top.get("value") or {}).get("types") or []
    print("format types:", len(ftypes), flush=True)
    (OUT / "format").mkdir(exist_ok=True)
    for i, t in enumerate(ftypes):
        name = t["name"]
        det = run(["doc", "format", "--class-name", name])
        (OUT / "format" / (name + ".json")).write_text(json.dumps(det, ensure_ascii=False), encoding="utf-8")
        index["format"].append({"name": name, "comment": t.get("comment", "")})
    (OUT / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
    print("DONE api=%d format=%d" % (len(index["api"]), len(index["format"])), flush=True)

if __name__ == "__main__":
    main()

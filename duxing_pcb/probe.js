// Read-only probe: report what the editor exposes. Never mutates the project.
const out = { ok: true, steps: [] };
try {
  out.hasEda = typeof eda !== "undefined";
  if (out.hasEda) {
    const keys = Object.keys(eda);
    out.apiGroupCount = keys.length;
    out.apiGroups = keys.filter(function (k) { return /^pcb_|^sch_|^lib_|^dmt_/.test(k); }).slice(0, 30);
  }
  out.args = (typeof __CLI__ !== "undefined" && __CLI__.args) || null;
} catch (e) {
  out.ok = false;
  out.error = String((e && e.message) || e);
}
return out;

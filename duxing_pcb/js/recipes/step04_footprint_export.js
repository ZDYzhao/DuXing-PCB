// DuXing-PCB L4 Recipe Step 04: 精确封装几何导出（lib_Footprint.getGeometry）
// Target project: DuXing-Board
const out = { step: '04', items: [], errors: [] };
const parts = (typeof __CLI__ !== 'undefined' && __CLI__.args && __CLI__.args.parts) || [];
for (const p of parts) {
  const devs = await eda.lib_Device.search(p.device);
  if (!devs || !devs.length) { out.errors.push(p.refdes + ': not found'); continue; }
  const geo = await eda.lib_Footprint.getGeometry(devs[0].footprintUuid, devs[0].libraryUuid);
  out.items.push({ refdes: p.refdes, package: devs[0].footprintName, geo });
}
return out;

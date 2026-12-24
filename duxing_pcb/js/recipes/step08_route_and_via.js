// DuXing-PCB L4 Recipe Step 08: 45° PathFinder 走线与回流地孔回写
// Target project: DuXing-Board
const out = { step: '08', tracks: 0, vias: 0 };
const routes = (typeof __CLI__ !== 'undefined' && __CLI__.args && __CLI__.args.routes) || { segments: [], vias: [] };
await eda.pcb_Document.beginCommandGroup('duxing_route');
for (const seg of routes.segments || []) {
  for (let i = 0; i + 1 < seg.points.length; i++) {
    await eda.pcb_PrimitiveLine.create(seg.net, seg.layerEnum || EPCB_LayerId.TOP, seg.points[i].x_mil, seg.points[i].y_mil, seg.points[i+1].x_mil, seg.points[i+1].y_mil, seg.width_mil || 10, false);
    out.tracks++;
  }
}
for (const v of routes.vias || []) {
  await eda.pcb_PrimitiveVia.create(v.net, v.x_mil, v.y_mil, v.drill_mil || 12, v.outer_mil || 24);
  out.vias++;
}
await eda.pcb_Document.commitCommandGroup();
await eda.pcb_Document.save();
return out;

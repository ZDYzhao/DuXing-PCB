// DuXing-PCB L4 Recipe Step 07: PCB 器件摆放与安装孔避让
// Target project: DuXing-Board
const out = { step: '07', moved: 0 };
const placements = (typeof __CLI__ !== 'undefined' && __CLI__.args && __CLI__.args.placements) || [];
await eda.pcb_Document.beginCommandGroup('duxing_place');
for (const p of placements) {
  const comp = await eda.pcb_PrimitiveComponent.getByDesignator(p.refdes);
  if (comp) { const a = comp.toAsync(); a.setState_X(p.x_mil); a.setState_Y(p.y_mil); await a.done(); out.moved++; }
}
await eda.pcb_Document.commitCommandGroup();
await eda.pcb_Document.save();
return out;

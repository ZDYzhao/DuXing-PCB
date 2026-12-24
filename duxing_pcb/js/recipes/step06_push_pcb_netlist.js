// DuXing-PCB L4 Recipe Step 06: 网表回读与推 PCB（importChanges）
// Target project: DuXing-Board
const out = { step: '06', netlistChars: 0, pcbImported: false };
const nl = await eda.sch_Netlist.getNetlist('Protel2');
out.netlistChars = nl ? String(nl).length : 0;
if (out.netlistChars === 0) throw new Error('M1 gate failed: empty netlist');
await eda.pcb_Document.importChanges();
out.pcbImported = true;
return out;

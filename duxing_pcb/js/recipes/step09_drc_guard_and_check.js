// DuXing-PCB L4 Recipe Step 09: DRC 规则防篡改锁核验与三参数严格 DRC
// Target project: DuXing-Board
const out = { step: '09', drcRuleConfig: null, drcOk: false, drcDetail: null };
out.drcRuleConfig = await eda.pcb_Drc.getCurrentRuleConfiguration();
out.drcOk = await eda.pcb_Drc.check(true, false, false);
out.drcDetail = await eda.pcb_Drc.check(true, false, true);
return out;

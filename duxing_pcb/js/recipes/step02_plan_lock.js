// DuXing-PCB L4 Recipe Step 02: 目标卡与锁定约束（plan.json）
// Target project: DuXing-Board
return { step: '02', mode: 'python-cli', ok: true, command: "python -m duxing_pcb plan --requirement <req> --brief brief.json --out plan.json" };

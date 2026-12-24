# DuXing-PCB Local Desktop M1 Verification Script (Windows PowerShell)
$ErrorActionPreference = 'Stop'
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONPATH = $PWD

Write-Host "=== 1. Offline Tests & Guards ===" -ForegroundColor Cyan
python -m unittest discover -s tests -v
python -m duxing_pcb skill-audit --root .

Write-Host "`n=== 2. Check lceda-pro Bridge ===" -ForegroundColor Cyan
python -m duxing_pcb check

Write-Host "`n=== 3. One-Shot M1 Schematic->Netlist->PCB Closure (Same Headless Session) ===" -ForegroundColor Yellow
python -m duxing_pcb sch-build --create-project DUXING-M1 --netlist cases/case1-end2end/netlist.json --out evidence/m1-sch-build.json
Write-Host "Inspect evidence/m1-sch-build.json for: placed=9, stubs>0, labels+flags>0, netlistChars>0, pcbImported=true, pcbPadsWithNet>0" -ForegroundColor Green

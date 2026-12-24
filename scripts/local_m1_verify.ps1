# DuXing-PCB Local Desktop Verification Helper (Windows PowerShell)
# Run from the repository root after closing EasyEDA Pro if cleaning old probe folders.
$ErrorActionPreference = 'Stop'
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONPATH = $PWD

Write-Host "=== 1. Offline Full Test Suite & Audits ===" -ForegroundColor Cyan
python -m unittest discover -s tests -v
python -m duxing_pcb skill-audit --root .
python -m duxing_pcb ds-validate --selftest
python -m duxing_pcb topo-check cases/case4-4layer-hs
python -m duxing_pcb design-check cases/case4-4layer-hs
python -m duxing_pcb drc-guard verify --rules cases/case4-4layer-hs/drc-rules.json --lock cases/case4-4layer-hs/drc-rules.lock.json
python -m duxing_pcb gate cases/case1-end2end
python -m duxing_pcb gate cases/case4-4layer-hs

Write-Host "`n=== 2. Check lceda-pro Desktop Bridge ===" -ForegroundColor Cyan
python -m duxing_pcb check
python -m duxing_pcb probe-api --out evidence/cli-runtime-probe.json

Write-Host "`n=== Next Manual Desktop Step (M1 Netlist Closure) ===" -ForegroundColor Yellow
Write-Host "1) Create/open a test project in lceda-pro and get its UUID."
Write-Host "2) Run: python -m duxing_pcb sch-build --project-id <UUID> --netlist cases/case1-end2end/netlist.json --out evidence/m1-sch-build.json"
Write-Host "3) Verify netlistChars > 0 and pcbImported == true in evidence/m1-sch-build.json."
Write-Host "4) Run native DRC and save evidence/m1-drc-report.json, then share back for final closure."

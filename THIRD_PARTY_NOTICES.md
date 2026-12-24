# Third-Party Notices & Attributions

DuXing-PCB is licensed under the MIT License (`LICENSE`). Below are the external standards, tools, and optional Python libraries referenced or supported by this repository (none of the third-party proprietary binaries or vendor PDFs are redistributed inside the repository):

1. **EasyEDA Pro Desktop Client & CLI (`lceda-pro` / `easyeda-pro`)** — Proprietary software by JLCEDA / EasyEDA. Only official public CLI documentation copies (`docs/easyeda-cli/`) and API metadata export (`docs/easyeda-api-4.1.123.zip`) are referenced for runtime integration.
2. **Freerouting (`freerouting.jar`)** — MIT License (<https://github.com/freerouting/freerouting>). Not committed to Git (`.tmp/` is gitignored); optional secondary autorouting fallback requiring JDK 21+.
3. **schematic-readability** — MIT License. Rule terminology for schematic visual bounding-box gate (`S-2.5`) is aligned with its public specification; all Python checker code in `duxing_pcb/schematic.py` is independently implemented.
4. **IPC-2221 / IPC-2141 / Ohm's Law** — Public engineering formulas used in `duxing_pcb/physics.py` for trace ampacity, temperature rise, IR drop, and microstrip impedance approximation.
5. **Optional Python PDF/Image Dependencies** (`requirements.txt`):
   - `pypdfium2` (Apache-2.0 / BSD-3-Clause)
   - `pdfplumber` (MIT)
   - `pypdf` (BSD-3-Clause)
   - `Pillow` (HPND / MIT-CMU)
   - `pytesseract` (Apache-2.0, optional OCR fallback)

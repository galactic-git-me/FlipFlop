# DEV Playbook compatibility recheck using authored case choices

The current DEV draft for each of the 24 build cells was paired for assessment with its authored case name from `flipflop-api/data/curated_build_definitions.json`. The deterministic Playbook evaluator reran the motherboard-to-case form-factor check using exact manufacturer specifications where available. Existing saved CPU/board, RAM/board and GPU/board results are shown alongside it because those component selections did not change. No proposal or database row was changed.

The case choices are **assessment inputs only**: none is present as a selected `case` component in its saved DEV draft. The report does not imply supplier availability or publication readiness.

| Check | Pass | Fail | Unverified | N/A |
|---|---:|---:|---:|---:|
| CPU / motherboard | 17 | 0 | 7 | 0 |
| RAM / motherboard | 13 | 0 | 11 | 0 |
| GPU / motherboard | 9 | 0 | 10 | 5 |
| Motherboard / authored case | 14 | 4 | 6 | 0 |

| Segment | Tier | Cell | Authored case | Board form factor | CPU / board | RAM / board | GPU / board | Board / case | Evidence |
|---|---|---|---|---|---|---|---|---|---|
| Great-value Gaming | Budget | FF-GVG-01 | Montech AIR 100 ARGB | atx | PASS | UNVERIFIED | PASS | FAIL | [Motherboard fit: atx is not supported (matx, itx).](https://www.montechpc.com/air-100-ARGB) |
| Great-value Gaming | Mid-range | FF-GVG-02 | Montech SKY TWO GX | atx | PASS | PASS | PASS | PASS | [Motherboard fit: atx.](https://www.montechpc.com/sky-two-gx) |
| Great-value Gaming | High-end | FF-GVG-03 | Lian Li LANCOOL 207 | atx | PASS | PASS | UNVERIFIED | PASS | [Motherboard fit: atx.](https://lian-li.com/product/lancool-207/) |
| High-performance Gaming | Budget | FF-HPG-01 | NZXT H5 Flow | unknown | UNVERIFIED | UNVERIFIED | UNVERIFIED | UNVERIFIED | [Motherboard fit: verified specification needed.](https://support.nzxt.com/hc/en-us/articles/40225168535451-H5-Flow-2024-Specs) |
| High-performance Gaming | Mid-range | FF-HPG-02 | APNX Creator C1 ChromaFlair | atx | PASS | PASS | PASS | PASS | [Motherboard fit: atx.](https://www.apnx.com/product/c1/) |
| High-performance Gaming | High-end | FF-HPG-03 | Fractal Design North XL | atx | PASS | PASS | UNVERIFIED | PASS | [Motherboard fit: atx.](https://www.fractal-design.com/products/cases/north/north-xl/) |
| Student Hybrid | Budget | FF-STU-01 | ATX desktop case | atx | PASS | PASS | N/A | UNVERIFIED | Motherboard fit: verified specification needed. |
| Student Hybrid | Mid-range | FF-STU-02 | Fractal Design Pop Air | matx | PASS | PASS | PASS | PASS | [Motherboard fit: matx.](https://www.fractal-design.com/products/cases/pop-series/pop-air/pop-air-black-solid/) |
| Student Hybrid | High-end | FF-STU-03 | Lian Li LANCOOL 207 | atx | UNVERIFIED | PASS | UNVERIFIED | PASS | [Motherboard fit: atx.](https://lian-li.com/product/lancool-207/) |
| Business & Office | Budget | FF-BOF-01 | Fractal Design Core 1100 | atx | PASS | UNVERIFIED | N/A | FAIL | [Motherboard fit: atx is not supported (matx, itx).](https://www.fractal-design.com/products/cases/core/core-1100/) |
| Business & Office | Mid-range | FF-BOF-02 | Fractal Design Define 7 Compact | unknown | UNVERIFIED | UNVERIFIED | N/A | UNVERIFIED | [Motherboard fit: verified specification needed.](https://www.fractal-design.com/products/cases/define-series/define-7-compact/define-7-compact-black-solid/) |
| Business & Office | High-end | FF-BOF-03 | Quiet ATX desktop case | atx | PASS | PASS | N/A | UNVERIFIED | Motherboard fit: verified specification needed. |
| Content Creation | Budget | FF-CCR-01 | Corsair 3500X | unknown | UNVERIFIED | UNVERIFIED | UNVERIFIED | UNVERIFIED | [Motherboard fit: verified specification needed.](https://www.corsair.com/uk/cf/explorer/diy-builder/cases/3500x-mid-tower-case/) |
| Content Creation | Mid-range | FF-CCR-02 | ASUS ProArt PA602 | atx | UNVERIFIED | PASS | PASS | PASS | [Motherboard fit: atx.](https://www.asus.com/ie/motherboards-components/cases/proart/proart-pa602/techspec/) |
| Content Creation | High-end | FF-CCR-03 | Fractal Design Define 7 XL | atx | PASS | UNVERIFIED | UNVERIFIED | PASS | [Motherboard fit: atx.](https://www.fractal-design.com/products/cases/define/define-7-xl/) |
| AI Workstation | Budget | FF-AIW-01 | Fractal Design Meshify 2 Compact | atx | PASS | PASS | PASS | PASS | [Motherboard fit: atx.](https://www.fractal-design.com/products/cases/meshify-series/meshify-2-compact/meshify-2-compact-black/) |
| AI Workstation | Mid-range | FF-AIW-02 | Fractal Design Meshify 2 XL | atx | PASS | UNVERIFIED | UNVERIFIED | PASS | [Motherboard fit: atx.](https://www.fractal-design.com/products/cases/meshify-series/meshify-2-xl/meshify-2-xl-black-light-tg/) |
| AI Workstation | High-end | FF-AIW-03 | Fractal Design Define 7 XL | unknown | UNVERIFIED | UNVERIFIED | UNVERIFIED | UNVERIFIED | [Motherboard fit: verified specification needed.](https://www.fractal-design.com/products/cases/define/define-7-xl/) |
| Software Development | Budget | FF-SWD-01 | Fractal Design Pop Air | atx | PASS | PASS | PASS | PASS | [Motherboard fit: atx.](https://www.fractal-design.com/products/cases/pop-series/pop-air/pop-air-black-solid/) |
| Software Development | Mid-range | FF-SWD-02 | Fractal Design North | atx | UNVERIFIED | UNVERIFIED | PASS | PASS | [Motherboard fit: atx.](https://www.fractal-design.com/products/cases/north/north/) |
| Software Development | High-end | FF-SWD-03 | Fractal Design Define 7 XL | atx | PASS | UNVERIFIED | UNVERIFIED | PASS | [Motherboard fit: atx.](https://www.fractal-design.com/products/cases/define/define-7-xl/) |
| Family & Home | Budget | FF-FAM-01 | Fractal Design Core 1100 | atx | PASS | UNVERIFIED | N/A | FAIL | [Motherboard fit: atx is not supported (matx, itx).](https://www.fractal-design.com/products/cases/core/core-1100/) |
| Family & Home | Mid-range | FF-FAM-02 | Montech AIR 100 ARGB | atx | PASS | PASS | PASS | FAIL | [Motherboard fit: atx is not supported (matx, itx).](https://www.montechpc.com/air-100-ARGB) |
| Family & Home | High-end | FF-FAM-03 | APNX Creator C1 ChromaFlair | atx | PASS | PASS | UNVERIFIED | PASS | [Motherboard fit: atx.](https://www.apnx.com/product/c1/) |

## What the results mean

The earlier audit assessed only the components actually saved in each draft, so its case field was empty for all 24 and every board/case result was unverified. This recheck uses the authored case choices as the user requested. It finds confirmed mismatches where the proposed case cannot take the selected motherboard form factor; generic case descriptions and builds without a selected motherboard remain unverified. The selected-case field in the saved proposals remains empty for all 24, so this check does not repair the proposal BOMs or make any build ready for approval.

## Manufacturer specification sources

- [Montech AIR 100 ARGB](https://www.montechpc.com/air-100-ARGB)
- [Montech SKY TWO GX](https://www.montechpc.com/sky-two-gx)
- [Lian Li LANCOOL 207](https://lian-li.com/product/lancool-207/)
- [NZXT H5 Flow](https://support.nzxt.com/hc/en-us/articles/40225168535451-H5-Flow-2024-Specs)
- [APNX Creator C1 ChromaFlair](https://www.apnx.com/product/c1/)
- [Fractal Design North XL](https://www.fractal-design.com/products/cases/north/north-xl/)
- [Fractal Design Pop Air](https://www.fractal-design.com/products/cases/pop-series/pop-air/pop-air-black-solid/)
- [Fractal Design Core 1100](https://www.fractal-design.com/products/cases/core/core-1100/)
- [Fractal Design Define 7 Compact](https://www.fractal-design.com/products/cases/define-series/define-7-compact/define-7-compact-black-solid/)
- [Corsair 3500X](https://www.corsair.com/uk/cf/explorer/diy-builder/cases/3500x-mid-tower-case/)
- [ASUS ProArt PA602](https://www.asus.com/ie/motherboards-components/cases/proart/proart-pa602/techspec/)
- [Fractal Design Define 7 XL](https://www.fractal-design.com/products/cases/define/define-7-xl/)
- [Fractal Design Meshify 2 Compact](https://www.fractal-design.com/products/cases/meshify-series/meshify-2-compact/meshify-2-compact-black/)
- [Fractal Design Meshify 2 XL](https://www.fractal-design.com/products/cases/meshify-series/meshify-2-xl/meshify-2-xl-black-light-tg/)
- [Fractal Design North](https://www.fractal-design.com/products/cases/north/north/)

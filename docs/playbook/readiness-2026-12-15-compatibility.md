# DEV Playbook compatibility evidence

Generated 2026-12-15 00:39 local time. Re-evaluated the latest saved DEV draft for each authored cell using the current deterministic Playbook fit evaluator. Captured facts are shown below. No supplier or manufacturer pages were fetched in this audit. Missing evidence remains unverified.

| Check | Pass | Fail | Unverified |
|---|---:|---:|---:|
| CPU / board | 17 | 0 | 7 |
| RAM / board | 13 | 0 | 11 |
| GPU / board | 9 | 0 | 10 |
| Integrated graphics | 5 | 0 | 0 |
| Board / case | 0 | 0 | 24 |

| Segment | Tier | Cell | CPU / board | RAM / board | Graphics | Board / case |
|---|---|---|---|---|---|---|
| AI Workstation | Budget | FF-AIW-01 | PASS | PASS | PASS | UNVERIFIED |
| AI Workstation | Mid-range | FF-AIW-02 | PASS | UNVERIFIED | UNVERIFIED | UNVERIFIED |
| AI Workstation | High-end | FF-AIW-03 | UNVERIFIED | UNVERIFIED | UNVERIFIED | UNVERIFIED |
| Business & Office | Budget | FF-BOF-01 | PASS | UNVERIFIED | PASS | UNVERIFIED |
| Business & Office | Mid-range | FF-BOF-02 | UNVERIFIED | UNVERIFIED | PASS | UNVERIFIED |
| Business & Office | High-end | FF-BOF-03 | PASS | PASS | PASS | UNVERIFIED |
| Content Creation | Budget | FF-CCR-01 | UNVERIFIED | UNVERIFIED | UNVERIFIED | UNVERIFIED |
| Content Creation | Mid-range | FF-CCR-02 | UNVERIFIED | PASS | PASS | UNVERIFIED |
| Content Creation | High-end | FF-CCR-03 | PASS | UNVERIFIED | UNVERIFIED | UNVERIFIED |
| Family & Home | Budget | FF-FAM-01 | PASS | UNVERIFIED | PASS | UNVERIFIED |
| Family & Home | Mid-range | FF-FAM-02 | PASS | PASS | PASS | UNVERIFIED |
| Family & Home | High-end | FF-FAM-03 | PASS | PASS | UNVERIFIED | UNVERIFIED |
| Great-value Gaming | Budget | FF-GVG-01 | PASS | UNVERIFIED | PASS | UNVERIFIED |
| Great-value Gaming | Mid-range | FF-GVG-02 | PASS | PASS | PASS | UNVERIFIED |
| Great-value Gaming | High-end | FF-GVG-03 | PASS | PASS | UNVERIFIED | UNVERIFIED |
| High-performance Gaming | Budget | FF-HPG-01 | UNVERIFIED | UNVERIFIED | UNVERIFIED | UNVERIFIED |
| High-performance Gaming | Mid-range | FF-HPG-02 | PASS | PASS | PASS | UNVERIFIED |
| High-performance Gaming | High-end | FF-HPG-03 | PASS | PASS | UNVERIFIED | UNVERIFIED |
| Software Development | Budget | FF-SWD-01 | PASS | PASS | PASS | UNVERIFIED |
| Software Development | Mid-range | FF-SWD-02 | UNVERIFIED | UNVERIFIED | PASS | UNVERIFIED |
| Software Development | High-end | FF-SWD-03 | PASS | UNVERIFIED | UNVERIFIED | UNVERIFIED |
| Student Hybrid | Budget | FF-STU-01 | PASS | PASS | PASS | UNVERIFIED |
| Student Hybrid | Mid-range | FF-STU-02 | PASS | PASS | PASS | UNVERIFIED |
| Student Hybrid | High-end | FF-STU-03 | UNVERIFIED | PASS | UNVERIFIED | UNVERIFIED |

### FF-AIW-01 · AI Workstation · Budget

Saved proposal timestamp (UTC) 2026-10-14T14:30:16.233993.

- cpu: AMD Ryzensets 5 9600X Processor (radeon graphics included, 6 Cores/12 Threads, 65W TDP, Socket AM5, Cache 38MB, up to 5.4 GHz max boost Frequency, no cooler) (variant 2128) — socket = am5, integrated_graphics = True. [Captured specification](https://www.amd.com/en/products/processors/desktops/ryzen/9000-series/amd-ryzen-5-9600x.html)
- motherboard: MSI B850 GAMING PLUS WIFI6E Motherboard, ATX - Supports AMD Ryzen 9000/8000 / 7000 Processors, AM5 - DDR5 Memory Boost 8200+ (variant 32268) — socket = am5, ram_type = ddr5, gpu_interfaces = ['pcie'], form_factor = atx. [Captured specification](https://www.msi.com/Motherboard/B850-GAMING-PLUS-WIFI6E/Specification)
- ram: CORSAIR VENGEANCE RGB DDR5 64GB (2x32GB) DDR5 Up to 6000MHz CL30 AMD EXPO Intel XMP iCUE Compatible Computer Memory – Grey (CMH64GX5M2B6000Z30) (variant 90405) — ram_type = ddr5. [Captured specification](https://www.amazon.co.uk/dp/B0C5M9P5GK)
- gpu: ASUS Prime GeForce RTX 5060 Ti 16GB GDDR7 OC Edition Graphics Card (PCIe 5.0, 16GB GDDR7, HDMI/DP 2.1, 2.5 slot, Axial tech f (variant 31908) — gpu_interface = pcie. [Captured specification](https://www.asus.com/motherboards-components/graphics-cards/prime/prime-rtx5060ti-o16g/techspec/)
- case: no selected component
- **CPU / board PASS** — CPU socket: am5.
- **RAM / board PASS** — Memory generation: ddr5.
- **Board / case UNVERIFIED** — Motherboard fit: verified specification needed.
- **GPU / board PASS** — GPU and motherboard expansion interface: compatible.

### FF-AIW-02 · AI Workstation · Mid-range

Saved proposal timestamp (UTC) 2026-10-14T14:30:16.242401.

- cpu: AMD Ryzensets 9 9950X Processor (integrated radeon graphics, 16 Cores/32 Threads, 170 W DTP, AM5 Socket, 80MB Cache, Up to 5. (variant 31324) — socket = am5, integrated_graphics = True. [Captured specification](https://www.amazon.co.uk/AMD-Ryzensets-9950X-Processor-integrated/dp/B0D6NNRBGP/ref=zg_bs_g_430515031_d_sccl_14/520-0243193-1826356)
- motherboard: ASUS TUF GAMING X870-PLUS WIFI AMD ATX motherboard, 16+2+1(80A) power stages, DDR5, PCIe 5.0 w/ full support for next-gen GPU (variant 32612) — socket = am5, ram_type = ddr5, gpu_interfaces = ['pcie'], form_factor = atx. [Captured specification](https://www.amazon.co.uk/ASUS-X870-PLUS-motherboard-support-next-gen/dp/B0DGQ9C2TH/ref=zg_bs_g_430512031_d_sccl_34/525-2744570-5187137)
- ram: no selected component
- gpu: no selected component
- case: no selected component
- **CPU / board PASS** — CPU socket: am5.
- **RAM / board UNVERIFIED** — Memory generation: verified specification needed.
- **Board / case UNVERIFIED** — Motherboard fit: verified specification needed.
- **GPU / board UNVERIFIED** — GPU and motherboard expansion interface: source specifications needed.

### FF-AIW-03 · AI Workstation · High-end

Saved proposal timestamp (UTC) 2026-10-14T14:30:16.249169.

- cpu: AMD Ryzen Threadripper PRO 9975WX (sTR5) 5.4GHz 32 Core/64 Thread Processor - Retail (variant 65019) — socket = str5, integrated_graphics = False. [Captured specification](https://www.amd.com/en/products/processors/workstations/ryzen-threadripper/9000-wx-series/amd-ryzen-threadripper-pro-9975wx.html)
- motherboard: no selected component
- ram: no selected component
- gpu: no selected component
- case: no selected component
- **CPU / board UNVERIFIED** — CPU socket: verified specification needed.
- **RAM / board UNVERIFIED** — Memory generation: verified specification needed.
- **Board / case UNVERIFIED** — Motherboard fit: verified specification needed.
- **GPU / board UNVERIFIED** — GPU and motherboard expansion interface: source specifications needed.

### FF-BOF-01 · Business & Office · Budget

Saved proposal timestamp (UTC) 2026-10-14T14:30:16.099007.

- cpu: AMD Ryzensets 5 9600X Processor (radeon graphics included, 6 Cores/12 Threads, 65W TDP, Socket AM5, Cache 38MB, up to 5.4 GHz max boost Frequency, no cooler) (variant 2131) — socket = am5, integrated_graphics = True. [Captured specification](https://www.amd.com/en/products/processors/desktops/ryzen/9000-series/amd-ryzen-5-9600x.html)
- motherboard: MSI B850 GAMING PLUS WIFI6E Motherboard, ATX - Supports AMD Ryzen 9000/8000 / 7000 Processors, AM5 - DDR5 Memory Boost 8200+ (variant 32264) — socket = am5, ram_type = ddr5, gpu_interfaces = ['pcie'], form_factor = atx. [Captured specification](https://www.msi.com/Motherboard/B850-GAMING-PLUS-WIFI6E/Specification)
- ram: no selected component
- gpu: uses integrated graphics
- case: no selected component
- **Integrated graphics PASS** — Integrated graphics confirmed.
- **CPU / board PASS** — CPU socket: am5.
- **RAM / board UNVERIFIED** — Memory generation: verified specification needed.
- **Board / case UNVERIFIED** — Motherboard fit: verified specification needed.

### FF-BOF-02 · Business & Office · Mid-range

Saved proposal timestamp (UTC) 2026-10-14T14:30:16.108778.

- cpu: Intel Core Ultra 5 Processor 250K Plus, up to 5.3 GHz, LGA1851 Socket, PCIe 5.0, DDR5 Support, 125W TDP (variant 31440) — socket = lga1851, integrated_graphics = True. [Captured specification](https://www.intel.com/content/www/us/en/products/sku/245694/intel-core-ultra-5-processor-250k-plus-30m-cache-up-to-5-30-ghz/specifications.html)
- motherboard: no selected component
- ram: Crucial Pro DDR5 RAM 32GB Kit (2x16GB) 6400MHz CL32, Overclocking Deskop Computer Gaming Memory, Intel XMP 3.0 / AMD EXPO, Bl (variant 33976) — ram_type = ddr5. [Captured specification](https://www.amazon.co.uk/Crucial-2x16GB-6400MHz-Overclocking-Computer/dp/B0FQMLKVLS/ref=zg_bs_g_430511031_d_sccl_11/520-9806223-4116349)
- gpu: uses integrated graphics
- case: no selected component
- **Integrated graphics PASS** — Integrated graphics confirmed.
- **CPU / board UNVERIFIED** — CPU socket: verified specification needed.
- **RAM / board UNVERIFIED** — Memory generation: verified specification needed.
- **Board / case UNVERIFIED** — Motherboard fit: verified specification needed.

### FF-BOF-03 · Business & Office · High-end

Saved proposal timestamp (UTC) 2026-10-14T14:30:16.117462.

- cpu: AMD Ryzensets 9 9950X Processor (integrated radeon graphics, 16 Cores/32 Threads, 170 W DTP, AM5 Socket, 80MB Cache, Up to 5. (variant 31320) — socket = am5, integrated_graphics = True. [Captured specification](https://www.amazon.co.uk/AMD-Ryzensets-9950X-Processor-integrated/dp/B0D6NNRBGP/ref=zg_bs_g_430515031_d_sccl_14/520-0243193-1826356)
- motherboard: ASUS ProArt X870E-Creator WiFi AMD AM5 ATX Content Creator Motherboard | PCIe® 5.0 x16, 16+2+2 power stages, DDR5, dual USB4® (variant 32312) — socket = am5, ram_type = ddr5, form_factor = atx. [Captured specification](https://www.amazon.co.uk/ASUS-X870E-CREATOR-motherboard-support-next-gen/dp/B09KB8GGN1/ref=zg_bs_g_430512031_d_sccl_46/525-2744570-5187137)
- ram: CORSAIR VENGEANCE RGB DDR5 64GB (2x32GB) DDR5 Up to 6000MHz CL30 AMD EXPO Intel XMP iCUE Compatible Computer Memory – Grey (CMH64GX5M2B6000Z30) (variant 90404) — ram_type = ddr5. [Captured specification](https://www.amazon.co.uk/dp/B0C5M9P5GK)
- gpu: uses integrated graphics
- case: no selected component
- **Integrated graphics PASS** — Integrated graphics confirmed.
- **CPU / board PASS** — CPU socket: am5.
- **RAM / board PASS** — Memory generation: ddr5.
- **Board / case UNVERIFIED** — Motherboard fit: verified specification needed.

### FF-CCR-01 · Content Creation · Budget

Saved proposal timestamp (UTC) 2026-10-14T14:30:16.133573.

- cpu: Intel Core Ultra 5 Processor 250K Plus, up to 5.3 GHz, LGA1851 Socket, PCIe 5.0, DDR5 Support, 125W TDP (variant 31441) — socket = lga1851, integrated_graphics = True. [Captured specification](https://www.intel.com/content/www/us/en/products/sku/245694/intel-core-ultra-5-processor-250k-plus-30m-cache-up-to-5-30-ghz/specifications.html)
- motherboard: no selected component
- ram: Crucial Pro DDR5 RAM 64GB Kit (2x32GB) 6400MHz CL40, Overclocking Gaming, Intel XMP 3.0 / AMD EXPO, Computer Memory (PC), Bla (variant 82032) — ram_type = ddr5. [Captured specification](https://www.amazon.co.uk/Crucial-2x32GB-6400MHz-Overclocking-Computer/dp/B0DSR14511/ref=zg_bs_g_430511031_d_sccl_4/524-5672882-4657457)
- gpu: ASUS Prime GeForce RTX 5060 Ti 16GB GDDR7 OC Edition Graphics Card (PCIe 5.0, 16GB GDDR7, HDMI/DP 2.1, 2.5 slot, Axial tech f (variant 31905) — gpu_interface = pcie. [Captured specification](https://www.asus.com/motherboards-components/graphics-cards/prime/prime-rtx5060ti-o16g/techspec/)
- case: no selected component
- **CPU / board UNVERIFIED** — CPU socket: verified specification needed.
- **RAM / board UNVERIFIED** — Memory generation: verified specification needed.
- **Board / case UNVERIFIED** — Motherboard fit: verified specification needed.
- **GPU / board UNVERIFIED** — GPU and motherboard expansion interface: source specifications needed.

### FF-CCR-02 · Content Creation · Mid-range

Saved proposal timestamp (UTC) 2026-10-14T14:30:16.142470.

- cpu: no selected component
- motherboard: ASUS TUF GAMING B850-PLUS WIFI AMD ATX motherboard, 14+2+1 80A DrMOS power stages, DDR5, PCIe 5.0 Ready, 3xM.2 slots, Wi-Fi 7 (variant 32657) — socket = am5, ram_type = ddr5, gpu_interfaces = ['pcie'], form_factor = atx. [Captured specification](https://www.amazon.co.uk/ASUS-B850-PLUS-motherboard-Ethernet-DisplayPort/dp/B0DP5DQPRC/ref=zg_bs_g_430512031_d_sccl_8/525-2744570-5187137)
- ram: Crucial Pro DDR5 RAM 64GB Kit (2x32GB) 6400MHz CL40, Overclocking Gaming, Intel XMP 3.0 / AMD EXPO, Computer Memory (PC), Bla (variant 82032) — ram_type = ddr5. [Captured specification](https://www.amazon.co.uk/Crucial-2x32GB-6400MHz-Overclocking-Computer/dp/B0DSR14511/ref=zg_bs_g_430511031_d_sccl_4/524-5672882-4657457)
- gpu: Zotac GeForce RTX 5080 Solid Core OC 16GB GDDR7 PCI-Express Graphics Card (variant 54492) — gpu_interface = pcie. [Captured specification](https://www.zotac.com/download/mediadrivers/External/GraphicsCard/5080/Brochure/ZT-B50800J2-10P-brochure.pdf)
- case: no selected component
- **CPU / board UNVERIFIED** — CPU socket: verified specification needed.
- **RAM / board PASS** — Memory generation: ddr5.
- **Board / case UNVERIFIED** — Motherboard fit: verified specification needed.
- **GPU / board PASS** — GPU and motherboard expansion interface: compatible.

### FF-CCR-03 · Content Creation · High-end

Saved proposal timestamp (UTC) 2026-10-14T14:30:16.148484.

- cpu: AMD Ryzensets 9 9950X Processor (integrated radeon graphics, 16 Cores/32 Threads, 170 W DTP, AM5 Socket, 80MB Cache, Up to 5. (variant 31321) — socket = am5, integrated_graphics = True. [Captured specification](https://www.amazon.co.uk/AMD-Ryzensets-9950X-Processor-integrated/dp/B0D6NNRBGP/ref=zg_bs_g_430515031_d_sccl_14/520-0243193-1826356)
- motherboard: ASUS ProArt X870E-Creator WiFi AMD AM5 ATX Content Creator Motherboard | PCIe® 5.0 x16, 16+2+2 power stages, DDR5, dual USB4® (variant 32313) — socket = am5, ram_type = ddr5, form_factor = atx. [Captured specification](https://www.amazon.co.uk/ASUS-X870E-CREATOR-motherboard-support-next-gen/dp/B09KB8GGN1/ref=zg_bs_g_430512031_d_sccl_46/525-2744570-5187137)
- ram: no selected component
- gpu: Zotac GeForce RTX 5090 Solid OC 32GB GDDR7 PCI-Express Graphics Card (variant 54509) — gpu_interface = pcie. [Captured specification](https://www.zotac.com/download/mediadrivers/External/GraphicsCard/5090/Brochure/ZT-B50900J-10P-brochure.pdf)
- case: no selected component
- **CPU / board PASS** — CPU socket: am5.
- **RAM / board UNVERIFIED** — Memory generation: verified specification needed.
- **Board / case UNVERIFIED** — Motherboard fit: verified specification needed.
- **GPU / board UNVERIFIED** — GPU and motherboard expansion interface: source specifications needed.

### FF-FAM-01 · Family & Home · Budget

Saved proposal timestamp (UTC) 2026-10-14T14:30:16.289793.

- cpu: AMD Ryzensets 5 9600X Processor (radeon graphics included, 6 Cores/12 Threads, 65W TDP, Socket AM5, Cache 38MB, up to 5.4 GHz max boost Frequency, no cooler) (variant 2130) — socket = am5, integrated_graphics = True. [Captured specification](https://www.amd.com/en/products/processors/desktops/ryzen/9000-series/amd-ryzen-5-9600x.html)
- motherboard: MSI B850 GAMING PLUS WIFI6E Motherboard, ATX - Supports AMD Ryzen 9000/8000 / 7000 Processors, AM5 - DDR5 Memory Boost 8200+ (variant 32267) — socket = am5, ram_type = ddr5, gpu_interfaces = ['pcie'], form_factor = atx. [Captured specification](https://www.msi.com/Motherboard/B850-GAMING-PLUS-WIFI6E/Specification)
- ram: no selected component
- gpu: uses integrated graphics
- case: no selected component
- **Integrated graphics PASS** — Integrated graphics confirmed.
- **CPU / board PASS** — CPU socket: am5.
- **RAM / board UNVERIFIED** — Memory generation: verified specification needed.
- **Board / case UNVERIFIED** — Motherboard fit: verified specification needed.

### FF-FAM-02 · Family & Home · Mid-range

Saved proposal timestamp (UTC) 2026-10-14T14:30:16.298525.

- cpu: AMD Ryzensets 7 9700X Processor (8 Cores/16 Threads) 65W DTP, AM5 socket, 40MB Cache, Up to 5.5 GHz max boost frequency, no c (variant 31299) — socket = am5, integrated_graphics = True. [Captured specification](https://www.amd.com/en/products/processors/desktops/ryzen/9000-series/amd-ryzen-7-9700x.html)
- motherboard: ASUS TUF GAMING X870-PLUS WIFI AMD ATX motherboard, 16+2+1(80A) power stages, DDR5, PCIe 5.0 w/ full support for next-gen GPU (variant 32611) — socket = am5, ram_type = ddr5, gpu_interfaces = ['pcie'], form_factor = atx. [Captured specification](https://www.amazon.co.uk/ASUS-X870-PLUS-motherboard-support-next-gen/dp/B0DGQ9C2TH/ref=zg_bs_g_430512031_d_sccl_34/525-2744570-5187137)
- ram: CORSAIR VENGEANCE DDR5 RAM 32GB (2x16GB) Up to 6000MHz CL30 Intel XMP iCUE Compatible Computer Memory - Black (CMK32GX5M2B600 (variant 33835) — ram_type = ddr5. [Captured specification](https://www.amazon.co.uk/CORSAIR-VENGEANCE-6000MHz-Compatible-Computer/dp/B0C3RYHZJQ/ref=zg_bs_g_430511031_d_sccl_4/520-9806223-4116349)
- gpu: ASUS Dual Radeon RX 9060 XT 16GB GDDR6 Graphics Card (PCIe 5.0, HDMI 2.1b, DisplayPort 2.1a, 2.5-slot design, Axial-tech fan (variant 31651) — gpu_interface = pcie. [Captured specification](https://www.asus.com/uk/motherboards-components/graphics-cards/dual/dual-rx9060xt-16g/techspec/)
- case: no selected component
- **CPU / board PASS** — CPU socket: am5.
- **RAM / board PASS** — Memory generation: ddr5.
- **Board / case UNVERIFIED** — Motherboard fit: verified specification needed.
- **GPU / board PASS** — GPU and motherboard expansion interface: compatible.

### FF-FAM-03 · Family & Home · High-end

Saved proposal timestamp (UTC) 2026-10-14T14:30:16.306716.

- cpu: AMD Ryzensets 9 9950X Processor (integrated radeon graphics, 16 Cores/32 Threads, 170 W DTP, AM5 Socket, 80MB Cache, Up to 5. (variant 31323) — socket = am5, integrated_graphics = True. [Captured specification](https://www.amazon.co.uk/AMD-Ryzensets-9950X-Processor-integrated/dp/B0D6NNRBGP/ref=zg_bs_g_430515031_d_sccl_14/520-0243193-1826356)
- motherboard: ASUS ProArt X870E-Creator WiFi AMD AM5 ATX Content Creator Motherboard | PCIe® 5.0 x16, 16+2+2 power stages, DDR5, dual USB4® (variant 32315) — socket = am5, ram_type = ddr5, form_factor = atx. [Captured specification](https://www.amazon.co.uk/ASUS-X870E-CREATOR-motherboard-support-next-gen/dp/B09KB8GGN1/ref=zg_bs_g_430512031_d_sccl_46/525-2744570-5187137)
- ram: CORSAIR VENGEANCE RGB DDR5 64GB (2x32GB) DDR5 Up to 6000MHz CL30 AMD EXPO Intel XMP iCUE Compatible Computer Memory – Grey (CMH64GX5M2B6000Z30) (variant 90403) — ram_type = ddr5. [Captured specification](https://www.amazon.co.uk/dp/B0C5M9P5GK)
- gpu: Gigabyte Radeon RX 9070 XT GAMING OC 16G Graphics Card - 16GB GDDR6, 256bit, PCI-E 5.0, 3060 MHz Core Clock, 2 x DisplayPort, (variant 23282) — gpu_interface = pcie. [Captured specification](https://www.gigabyte.com/Graphics-Card/GV-R9070XTGAMING-OC-16GD/sp)
- case: no selected component
- **CPU / board PASS** — CPU socket: am5.
- **RAM / board PASS** — Memory generation: ddr5.
- **Board / case UNVERIFIED** — Motherboard fit: verified specification needed.
- **GPU / board UNVERIFIED** — GPU and motherboard expansion interface: source specifications needed.

### FF-GVG-01 · Great-value Gaming · Budget

Saved proposal timestamp (UTC) 2026-10-14T14:30:15.901301.

- cpu: AMD Ryzensets 5 9600X Processor (radeon graphics included, 6 Cores/12 Threads, 65W TDP, Socket AM5, Cache 38MB, up to 5.4 GHz max boost Frequency, no cooler) (variant 2125) — socket = am5, integrated_graphics = True. [Captured specification](https://www.amd.com/en/products/processors/desktops/ryzen/9000-series/amd-ryzen-5-9600x.html)
- motherboard: MSI B850 GAMING PLUS WIFI6E Motherboard, ATX - Supports AMD Ryzen 9000/8000 / 7000 Processors, AM5 - DDR5 Memory Boost 8200+ (variant 32261) — socket = am5, ram_type = ddr5, gpu_interfaces = ['pcie'], form_factor = atx. [Captured specification](https://www.msi.com/Motherboard/B850-GAMING-PLUS-WIFI6E/Specification)
- ram: no selected component
- gpu: MSI GeForce RTX 5050 8G SHADOW 2X OC Graphics Card - RTX 5050 GPU, 8GB GDDR6 (20Gbps/128-bit), PCIe 5.0 - DUAL-Fan Thermal De (variant 32013) — gpu_interface = pcie. [Captured specification](https://storage-asset.msi.com/datasheet/vga/uk/GeForce-RTX-5050-8G-SHADOW-2X-OC.pdf)
- case: no selected component
- **CPU / board PASS** — CPU socket: am5.
- **RAM / board UNVERIFIED** — Memory generation: verified specification needed.
- **Board / case UNVERIFIED** — Motherboard fit: verified specification needed.
- **GPU / board PASS** — GPU and motherboard expansion interface: compatible.

### FF-GVG-02 · Great-value Gaming · Mid-range

Saved proposal timestamp (UTC) 2026-10-14T14:30:15.911759.

- cpu: AMD Ryzensets 7 9700X Processor (8 Cores/16 Threads) 65W DTP, AM5 socket, 40MB Cache, Up to 5.5 GHz max boost frequency, no c (variant 31293) — socket = am5, integrated_graphics = True. [Captured specification](https://www.amd.com/en/products/processors/desktops/ryzen/9000-series/amd-ryzen-7-9700x.html)
- motherboard: ASUS TUF GAMING X870-PLUS WIFI AMD ATX motherboard, 16+2+1(80A) power stages, DDR5, PCIe 5.0 w/ full support for next-gen GPU (variant 32605) — socket = am5, ram_type = ddr5, gpu_interfaces = ['pcie'], form_factor = atx. [Captured specification](https://www.amazon.co.uk/ASUS-X870-PLUS-motherboard-support-next-gen/dp/B0DGQ9C2TH/ref=zg_bs_g_430512031_d_sccl_34/525-2744570-5187137)
- ram: CORSAIR VENGEANCE DDR5 RAM 32GB (2x16GB) Up to 6000MHz CL30 Intel XMP iCUE Compatible Computer Memory - Black (CMK32GX5M2B600 (variant 33829) — ram_type = ddr5. [Captured specification](https://www.amazon.co.uk/CORSAIR-VENGEANCE-6000MHz-Compatible-Computer/dp/B0C3RYHZJQ/ref=zg_bs_g_430511031_d_sccl_4/520-9806223-4116349)
- gpu: ASUS Dual Radeon RX 9060 XT 16GB GDDR6 Graphics Card (PCIe 5.0, HDMI 2.1b, DisplayPort 2.1a, 2.5-slot design, Axial-tech fan (variant 31645) — gpu_interface = pcie. [Captured specification](https://www.asus.com/uk/motherboards-components/graphics-cards/dual/dual-rx9060xt-16g/techspec/)
- case: no selected component
- **CPU / board PASS** — CPU socket: am5.
- **RAM / board PASS** — Memory generation: ddr5.
- **Board / case UNVERIFIED** — Motherboard fit: verified specification needed.
- **GPU / board PASS** — GPU and motherboard expansion interface: compatible.

### FF-GVG-03 · Great-value Gaming · High-end

Saved proposal timestamp (UTC) 2026-10-14T14:30:15.920064.

- cpu: AMD Ryzensets 9 9950X Processor (integrated radeon graphics, 16 Cores/32 Threads, 170 W DTP, AM5 Socket, 80MB Cache, Up to 5. (variant 31317) — socket = am5, integrated_graphics = True. [Captured specification](https://www.amazon.co.uk/AMD-Ryzensets-9950X-Processor-integrated/dp/B0D6NNRBGP/ref=zg_bs_g_430515031_d_sccl_14/520-0243193-1826356)
- motherboard: ASUS ProArt X870E-Creator WiFi AMD AM5 ATX Content Creator Motherboard | PCIe® 5.0 x16, 16+2+2 power stages, DDR5, dual USB4® (variant 32309) — socket = am5, ram_type = ddr5, form_factor = atx. [Captured specification](https://www.amazon.co.uk/ASUS-X870E-CREATOR-motherboard-support-next-gen/dp/B09KB8GGN1/ref=zg_bs_g_430512031_d_sccl_46/525-2744570-5187137)
- ram: CORSAIR VENGEANCE DDR5 RAM 32GB (2x16GB) Up to 6000MHz CL30 Intel XMP iCUE Compatible Computer Memory - Black (CMK32GX5M2B600 (variant 33829) — ram_type = ddr5. [Captured specification](https://www.amazon.co.uk/CORSAIR-VENGEANCE-6000MHz-Compatible-Computer/dp/B0C3RYHZJQ/ref=zg_bs_g_430511031_d_sccl_4/520-9806223-4116349)
- gpu: Gigabyte Radeon RX 9070 XT GAMING OC 16G Graphics Card - 16GB GDDR6, 256bit, PCI-E 5.0, 3060 MHz Core Clock, 2 x DisplayPort, (variant 23278) — gpu_interface = pcie. [Captured specification](https://www.gigabyte.com/Graphics-Card/GV-R9070XTGAMING-OC-16GD/sp)
- case: no selected component
- **CPU / board PASS** — CPU socket: am5.
- **RAM / board PASS** — Memory generation: ddr5.
- **Board / case UNVERIFIED** — Motherboard fit: verified specification needed.
- **GPU / board UNVERIFIED** — GPU and motherboard expansion interface: source specifications needed.

### FF-HPG-01 · High-performance Gaming · Budget

Saved proposal timestamp (UTC) 2026-10-14T14:30:16.023552.

- cpu: Intel Core Ultra 5 Processor 250K Plus, up to 5.3 GHz, LGA1851 Socket, PCIe 5.0, DDR5 Support, 125W TDP (variant 31438) — socket = lga1851, integrated_graphics = True. [Captured specification](https://www.intel.com/content/www/us/en/products/sku/245694/intel-core-ultra-5-processor-250k-plus-30m-cache-up-to-5-30-ghz/specifications.html)
- motherboard: no selected component
- ram: Crucial Pro DDR5 RAM 32GB Kit (2x16GB) 6400MHz CL32, Overclocking Deskop Computer Gaming Memory, Intel XMP 3.0 / AMD EXPO, Bl (variant 33974) — ram_type = ddr5. [Captured specification](https://www.amazon.co.uk/Crucial-2x16GB-6400MHz-Overclocking-Computer/dp/B0FQMLKVLS/ref=zg_bs_g_430511031_d_sccl_11/520-9806223-4116349)
- gpu: ASUS Prime GeForce RTX 5060 Ti 16GB GDDR7 OC Edition Graphics Card (PCIe 5.0, 16GB GDDR7, HDMI/DP 2.1, 2.5 slot, Axial tech f (variant 31902) — gpu_interface = pcie. [Captured specification](https://www.asus.com/motherboards-components/graphics-cards/prime/prime-rtx5060ti-o16g/techspec/)
- case: no selected component
- **CPU / board UNVERIFIED** — CPU socket: verified specification needed.
- **RAM / board UNVERIFIED** — Memory generation: verified specification needed.
- **Board / case UNVERIFIED** — Motherboard fit: verified specification needed.
- **GPU / board UNVERIFIED** — GPU and motherboard expansion interface: source specifications needed.

### FF-HPG-02 · High-performance Gaming · Mid-range

Saved proposal timestamp (UTC) 2026-10-14T14:30:16.034522.

- cpu: AMD Ryzensets 9 9900X Processor (radeon graphics integrated, 12 Cores/24 Threads, 120W DTP, AM5 Socket, 76MB Cache, Up to 5.6 (variant 31302) — socket = am5. [Captured specification](https://www.amazon.co.uk/AMD-Ryzensets-9900X-Processor-integrated/dp/B0D6NN87T8/ref=zg_bs_g_430515031_d_sccl_13/520-0243193-1826356)
- motherboard: ASUS TUF GAMING X870-PLUS WIFI AMD ATX motherboard, 16+2+1(80A) power stages, DDR5, PCIe 5.0 w/ full support for next-gen GPU (variant 32606) — socket = am5, ram_type = ddr5, gpu_interfaces = ['pcie'], form_factor = atx. [Captured specification](https://www.amazon.co.uk/ASUS-X870-PLUS-motherboard-support-next-gen/dp/B0DGQ9C2TH/ref=zg_bs_g_430512031_d_sccl_34/525-2744570-5187137)
- ram: Crucial Pro DDR5 RAM 32GB Kit (2x16GB) 6400MHz CL32, Overclocking Deskop Computer Gaming Memory, Intel XMP 3.0 / AMD EXPO, Bl (variant 33974) — ram_type = ddr5. [Captured specification](https://www.amazon.co.uk/Crucial-2x16GB-6400MHz-Overclocking-Computer/dp/B0FQMLKVLS/ref=zg_bs_g_430511031_d_sccl_11/520-9806223-4116349)
- gpu: Asus Radeon RX 9070 XT Prime OC 16GB GDDR6 PCI-Express Graphics Card (variant 54483) — gpu_interface = pcie. [Captured specification](https://www.asus.com/us/motherboards-components/graphics-cards/prime/prime-rx9070xt-o16g/techspec/)
- case: no selected component
- **CPU / board PASS** — CPU socket: am5.
- **RAM / board PASS** — Memory generation: ddr5.
- **Board / case UNVERIFIED** — Motherboard fit: verified specification needed.
- **GPU / board PASS** — GPU and motherboard expansion interface: compatible.

### FF-HPG-03 · High-performance Gaming · High-end

Saved proposal timestamp (UTC) 2026-10-14T14:30:16.043704.

- cpu: AMD Ryzensets 9 9950X Processor (integrated radeon graphics, 16 Cores/32 Threads, 170 W DTP, AM5 Socket, 80MB Cache, Up to 5. (variant 31318) — socket = am5, integrated_graphics = True. [Captured specification](https://www.amazon.co.uk/AMD-Ryzensets-9950X-Processor-integrated/dp/B0D6NNRBGP/ref=zg_bs_g_430515031_d_sccl_14/520-0243193-1826356)
- motherboard: ASUS ProArt X870E-Creator WiFi AMD AM5 ATX Content Creator Motherboard | PCIe® 5.0 x16, 16+2+2 power stages, DDR5, dual USB4® (variant 32310) — socket = am5, ram_type = ddr5, form_factor = atx. [Captured specification](https://www.amazon.co.uk/ASUS-X870E-CREATOR-motherboard-support-next-gen/dp/B09KB8GGN1/ref=zg_bs_g_430512031_d_sccl_46/525-2744570-5187137)
- ram: CORSAIR VENGEANCE RGB DDR5 64GB (2x32GB) DDR5 Up to 6000MHz CL30 AMD EXPO Intel XMP iCUE Compatible Computer Memory – Grey (CMH64GX5M2B6000Z30) (variant 90401) — ram_type = ddr5. [Captured specification](https://www.amazon.co.uk/dp/B0C5M9P5GK)
- gpu: Zotac GeForce RTX 5090 Solid OC 32GB GDDR7 PCI-Express Graphics Card (variant 54508) — gpu_interface = pcie. [Captured specification](https://www.zotac.com/download/mediadrivers/External/GraphicsCard/5090/Brochure/ZT-B50900J-10P-brochure.pdf)
- case: no selected component
- **CPU / board PASS** — CPU socket: am5.
- **RAM / board PASS** — Memory generation: ddr5.
- **Board / case UNVERIFIED** — Motherboard fit: verified specification needed.
- **GPU / board UNVERIFIED** — GPU and motherboard expansion interface: source specifications needed.

### FF-SWD-01 · Software Development · Budget

Saved proposal timestamp (UTC) 2026-10-14T14:30:16.261084.

- cpu: AMD Ryzensets 5 9600X Processor (radeon graphics included, 6 Cores/12 Threads, 65W TDP, Socket AM5, Cache 38MB, up to 5.4 GHz max boost Frequency, no cooler) (variant 2129) — socket = am5, integrated_graphics = True. [Captured specification](https://www.amd.com/en/products/processors/desktops/ryzen/9000-series/amd-ryzen-5-9600x.html)
- motherboard: MSI B850 GAMING PLUS WIFI6E Motherboard, ATX - Supports AMD Ryzen 9000/8000 / 7000 Processors, AM5 - DDR5 Memory Boost 8200+ (variant 32266) — socket = am5, ram_type = ddr5, gpu_interfaces = ['pcie'], form_factor = atx. [Captured specification](https://www.msi.com/Motherboard/B850-GAMING-PLUS-WIFI6E/Specification)
- ram: CORSAIR VENGEANCE RGB DDR5 64GB (2x32GB) DDR5 Up to 6000MHz CL30 AMD EXPO Intel XMP iCUE Compatible Computer Memory – Grey (CMH64GX5M2B6000Z30) (variant 90407) — ram_type = ddr5. [Captured specification](https://www.amazon.co.uk/dp/B0C5M9P5GK)
- gpu: Sparkle Intel ARC B580 TITAN OC 12GB GDDR6 Graphics Card (variant 54497) — gpu_interface = pcie. [Captured specification](https://www.sparkle.com.tw/files/20241203213858182.pdf)
- case: no selected component
- **CPU / board PASS** — CPU socket: am5.
- **RAM / board PASS** — Memory generation: ddr5.
- **Board / case UNVERIFIED** — Motherboard fit: verified specification needed.
- **GPU / board PASS** — GPU and motherboard expansion interface: compatible.

### FF-SWD-02 · Software Development · Mid-range

Saved proposal timestamp (UTC) 2026-10-14T14:30:16.269058.

- cpu: no selected component
- motherboard: ASUS TUF GAMING B850-PLUS WIFI AMD ATX motherboard, 14+2+1 80A DrMOS power stages, DDR5, PCIe 5.0 Ready, 3xM.2 slots, Wi-Fi 7 (variant 32658) — socket = am5, ram_type = ddr5, gpu_interfaces = ['pcie'], form_factor = atx. [Captured specification](https://www.amazon.co.uk/ASUS-B850-PLUS-motherboard-Ethernet-DisplayPort/dp/B0DP5DQPRC/ref=zg_bs_g_430512031_d_sccl_8/525-2744570-5187137)
- ram: no selected component
- gpu: Gigabyte Radeon RX 9070 XT GAMING OC 16G Graphics Card - 16GB GDDR6, 256bit, PCI-E 5.0, 3060 MHz Core Clock, 2 x DisplayPort, (variant 23281) — gpu_interface = pcie. [Captured specification](https://www.gigabyte.com/Graphics-Card/GV-R9070XTGAMING-OC-16GD/sp)
- case: no selected component
- **CPU / board UNVERIFIED** — CPU socket: verified specification needed.
- **RAM / board UNVERIFIED** — Memory generation: verified specification needed.
- **Board / case UNVERIFIED** — Motherboard fit: verified specification needed.
- **GPU / board PASS** — GPU and motherboard expansion interface: compatible.

### FF-SWD-03 · Software Development · High-end

Saved proposal timestamp (UTC) 2026-10-14T14:30:16.275644.

- cpu: AMD Ryzensets 9 9950X Processor (integrated radeon graphics, 16 Cores/32 Threads, 170 W DTP, AM5 Socket, 80MB Cache, Up to 5. (variant 31322) — socket = am5, integrated_graphics = True. [Captured specification](https://www.amazon.co.uk/AMD-Ryzensets-9950X-Processor-integrated/dp/B0D6NNRBGP/ref=zg_bs_g_430515031_d_sccl_14/520-0243193-1826356)
- motherboard: ASUS ProArt X870E-Creator WiFi AMD AM5 ATX Content Creator Motherboard | PCIe® 5.0 x16, 16+2+2 power stages, DDR5, dual USB4® (variant 32314) — socket = am5, ram_type = ddr5, form_factor = atx. [Captured specification](https://www.amazon.co.uk/ASUS-X870E-CREATOR-motherboard-support-next-gen/dp/B09KB8GGN1/ref=zg_bs_g_430512031_d_sccl_46/525-2744570-5187137)
- ram: no selected component
- gpu: Zotac GeForce RTX 5080 Solid Core OC 16GB GDDR7 PCI-Express Graphics Card (variant 54501) — gpu_interface = pcie. [Captured specification](https://www.zotac.com/download/mediadrivers/External/GraphicsCard/5080/Brochure/ZT-B50800J2-10P-brochure.pdf)
- case: no selected component
- **CPU / board PASS** — CPU socket: am5.
- **RAM / board UNVERIFIED** — Memory generation: verified specification needed.
- **Board / case UNVERIFIED** — Motherboard fit: verified specification needed.
- **GPU / board UNVERIFIED** — GPU and motherboard expansion interface: source specifications needed.

### FF-STU-01 · Student Hybrid · Budget

Saved proposal timestamp (UTC) 2026-10-14T14:30:16.061568.

- cpu: AMD Ryzensets 5 9600X Processor (radeon graphics included, 6 Cores/12 Threads, 65W TDP, Socket AM5, Cache 38MB, up to 5.4 GHz max boost Frequency, no cooler) (variant 2134) — socket = am5, integrated_graphics = True. [Captured specification](https://www.amd.com/en/products/processors/desktops/ryzen/9000-series/amd-ryzen-5-9600x.html)
- motherboard: MSI B850 GAMING PLUS WIFI6E Motherboard, ATX - Supports AMD Ryzen 9000/8000 / 7000 Processors, AM5 - DDR5 Memory Boost 8200+ (variant 32263) — socket = am5, ram_type = ddr5, gpu_interfaces = ['pcie'], form_factor = atx. [Captured specification](https://www.msi.com/Motherboard/B850-GAMING-PLUS-WIFI6E/Specification)
- ram: Lexar THOR Z Series OC DDR5 RAM 32GB Kit (2x16GB) 6000 MHz CL40, DRAM 288-Pin UDIMM Desktop Memory (variant 55668) — ram_type = ddr5. [Captured specification](https://www.amazon.co.uk/Lexar-2x16GB-288-Pin-Desktop-Memory/dp/B0HBC259K9/ref=sr_1_26?dib=eyJ2IjoiMSJ9._WVfNfr3F7fGybp3WK2am4DTiWfLeEeiU9SCLkksVFiuYhNuKP1Dri3zvP_ZKkEDocT-yrI7QCqwz6ntbwpnuunjoPb_HPC1qiGletPSwpFAcueCk_5gEG5O0FU1QPvfxyxE1_GIRd83oBCTOnZpIxlE2xE-VgDneqMKejKuoNlWUg45JpRn7MCLqneBzuJlW-N8GVYBS9phH0jWhGCmRN4zkXRVBBL3ed2PlduDghuaZKDKeBRc4F5Hx4cBuNdsg4gla157GcCr-PNk2DW6d5ruSywCI3vfc_Qrw__MuzI.7szX-YUI01Ju08rdChR82ZbhvqSeIt35Y_PJiyoyDCo&dib_tag=se&keywords=RAM+Memory&qid=1792945357&s=computers&sr=1-26&ufe=app_do%3Aamzn1.fos.306fc827-d528-4764-b864-7a43ae39ec28)
- gpu: uses integrated graphics
- case: no selected component
- **Integrated graphics PASS** — Integrated graphics confirmed.
- **CPU / board PASS** — CPU socket: am5.
- **RAM / board PASS** — Memory generation: ddr5.
- **Board / case UNVERIFIED** — Motherboard fit: verified specification needed.

### FF-STU-02 · Student Hybrid · Mid-range

Saved proposal timestamp (UTC) 2026-10-14T14:30:16.071658.

- cpu: AMD Ryzensets 7 9700X Processor (8 Cores/16 Threads) 65W DTP, AM5 socket, 40MB Cache, Up to 5.5 GHz max boost frequency, no c (variant 31295) — socket = am5, integrated_graphics = True. [Captured specification](https://www.amd.com/en/products/processors/desktops/ryzen/9000-series/amd-ryzen-7-9700x.html)
- motherboard: MSI B850M GAMING PLUS WIFI6E Motherboard, mATX - Supports AMD Ryzen 9000 / 8000 / 7000 Processors, AM5 - DDR5 Memory Boost 8200+ MT/s (OC), PCIe 4.0 x16, M.2 Gen5, Wi-Fi 6E, 2.5G LAN (variant 56346) — socket = am5, ram_type = ddr5, gpu_interfaces = ['pcie'], form_factor = matx. [Captured specification](https://www.amazon.co.uk/MSI-B850M-GAMING-WIFI6E-Motherboard/dp/B096Y414R3/ref=sr_1_30?dib=eyJ2IjoiMSJ9.pj7N4o85PrwdvYM-8mILdyNP-5L_OaXWXo1myLkyRH9hryaMy8dQwW1Mra6xtN_bnx-XKhmsPLCCTc6dw0Q603u3gXNB5CxhU2h-28kzTjYC-FLhvRKVX0QQDwrBF4VWy2ns_Ehxr7MF18bpuQH83U1uN-14ZQeo1vBIIw4W8C31huzjf45MVWXA5w6Fxwn0IHqFUXq2SZlu-AmW1Q8hmhRovvVV_PxwRwvlE0o8xW_2IaH3w-thpkNlb6sj1tb1mOq-8QojnGdhH9sf6ttiQ9ulpcxcJm0MV4FbKGTKRJI.PmMEUODJjM6JCokPBiZ0YaIj55gLEEdgqP1SvojyCSs&dib_tag=se&keywords=Motherboard&qid=1792988242&s=computers&sr=1-30&ufe=app_do%3Aamzn1.fos.306fc827-d528-4764-b864-7a43ae39ec28)
- ram: CORSAIR VENGEANCE DDR5 RAM 32GB (2x16GB) Up to 6000MHz CL30 Intel XMP iCUE Compatible Computer Memory - Black (CMK32GX5M2B600 (variant 33831) — ram_type = ddr5. [Captured specification](https://www.amazon.co.uk/CORSAIR-VENGEANCE-6000MHz-Compatible-Computer/dp/B0C3RYHZJQ/ref=zg_bs_g_430511031_d_sccl_4/520-9806223-4116349)
- gpu: ASUS Dual Radeon RX 9060 XT 16GB GDDR6 Graphics Card (PCIe 5.0, HDMI 2.1b, DisplayPort 2.1a, 2.5-slot design, Axial-tech fan (variant 31647) — gpu_interface = pcie. [Captured specification](https://www.asus.com/uk/motherboards-components/graphics-cards/dual/dual-rx9060xt-16g/techspec/)
- case: no selected component
- **CPU / board PASS** — CPU socket: am5.
- **RAM / board PASS** — Memory generation: ddr5.
- **Board / case UNVERIFIED** — Motherboard fit: verified specification needed.
- **GPU / board PASS** — GPU and motherboard expansion interface: compatible.

### FF-STU-03 · Student Hybrid · High-end

Saved proposal timestamp (UTC) 2026-10-14T14:30:16.081676.

- cpu: no selected component
- motherboard: ASUS ProArt X870E-Creator WiFi AMD AM5 ATX Content Creator Motherboard | PCIe® 5.0 x16, 16+2+2 power stages, DDR5, dual USB4® (variant 32311) — socket = am5, ram_type = ddr5, form_factor = atx. [Captured specification](https://www.amazon.co.uk/ASUS-X870E-CREATOR-motherboard-support-next-gen/dp/B09KB8GGN1/ref=zg_bs_g_430512031_d_sccl_46/525-2744570-5187137)
- ram: Crucial Pro DDR5 RAM 64GB Kit (2x32GB) 6400MHz CL40, Overclocking Gaming, Intel XMP 3.0 / AMD EXPO, Computer Memory (PC), Bla (variant 82036) — ram_type = ddr5. [Captured specification](https://www.amazon.co.uk/Crucial-2x32GB-6400MHz-Overclocking-Computer/dp/B0DSR14511/ref=zg_bs_g_430511031_d_sccl_4/524-5672882-4657457)
- gpu: ASUS TUF Gaming GeForce RTX 5070 Ti 16GB GDDR7 White OC Edition Gaming Graphics Card (PCIe 5.0, HDMI/DP 2.1, 3.125 slot, mili (variant 89481) — gpu_interface = pcie. [Captured specification](https://www.amazon.co.uk/ASUS-Graphics-military-components-protective/dp/B0DWMJSGCM/ref=zg_bs_g_430500031_d_sccl_13/525-2961859-8320932)
- case: no selected component
- **CPU / board UNVERIFIED** — CPU socket: verified specification needed.
- **RAM / board PASS** — Memory generation: ddr5.
- **Board / case UNVERIFIED** — Motherboard fit: verified specification needed.
- **GPU / board UNVERIFIED** — GPU and motherboard expansion interface: source specifications needed.

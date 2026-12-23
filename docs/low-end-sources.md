# Sources for docs/low-end.md

Checked on 2026-12-23. A claim in the guide that no source below supports is marked *Untested*.

| ID | Source | What it supports | Notes |
|---|---|---|---|
| S1 | Intel ARK, Core i7-1355U: https://ark.intel.com/content/www/us/en/ark/products/232160/intel-core-i7-1355u-processor-12m-cache-up-to-5-00-ghz.html | 96 execution units; the Iris Xe name needs dual-channel (128-bit) memory, otherwise the UHD brand applies. | Intel's own page. |
| S2 | Intel download page, 11th to 14th Gen processor graphics (Windows): https://www.intel.com/content/www/us/en/download/864990/intel-11th-14th-gen-processor-graphics-windows.html | Driver 32.0.101.7095, WHQL certified, for 11th to 14th Gen. | The page lists December 4, 2026 as its date. |
| S3 | Lenovo Yoga 7 series user guide, "Stay energetic": https://download.lenovo.com/pccbbs/pubs/yoga7_14_16/html/html_en/moreinfo_stay_energetic.html | Fn+Q shortcut; performance mode when plugged in, power saving on battery; Lenovo Vantage, Smart Engine and PC Manager can switch modes. | Covers a series, not the i7-1355U model. |
| S4 | AMD, FSR Frame Generation: https://gpuopen.com/amd-fsr-framegeneration/ | Going below 60 fps is not recommended; a base below 30 fps should be avoided. | The page does not say frame generation adds latency, so the guide does not claim it. |
| S5 | Palworld PC settings guides, secondary (not from Pocketpair): https://www.videogamer.com/tech/palworld-graphics-settings , https://www.digitaltrends.com/computing/palworld-performance-guide-best-settings , https://mein-mmo.de/en/palworld-1-0-best-settings-on-pc-with-these-settings-you-can-get-the-most-out-of-the-game,1080420/ | Guides say DLSS needs an NVIDIA GPU; TSR is an anti-aliasing option; FSR status differs between guides. | Guides disagree, and some predate the 1.0 graphics update. Check the in-game menu. |
| S6 | Not used: a Notebookcheck figure for an 80-unit Iris Xe at 16 FPS, 1080p Low, January 2024 | None | Removed. The game version and laptop differ, and I could not confirm it at the source. Its 80-unit count also conflicts with S1's 96. |
| S7 | `config/settings.json` and `palkit/system.py` in this repository | Per-setting visual cost and risk (project hypotheses, not measured); `ram_modules` on Windows. | Project files. The guide follows them. |

# Third-party software

This project's own code is under the MIT licence (`LICENSE`). The software below keeps its own licence.

## Included in the Windows package

| Software | Version | Licence | Where | Changes |
|---|---|---|---|---|
| [Python](https://www.python.org) embeddable package | 3.13.17 | PSF License 2 | `runtime`, licence in `runtime/LICENSE.txt` | One line added to `python313._pth` so it finds palkit. Left out, because palkit does not use them: the files listed as `UNUSED` in `packaging/build.py` (such as OpenSSL and SQLite) |
| [PresentMon](https://github.com/GameTechDev/PresentMon) console | 2.6.1 | MIT, Intel | `tools`, with `PresentMon-LICENSE.txt` and `PresentMon-THIRD_PARTY.txt` | None |

The Linux package includes no third-party software.

## Used if you install it yourself

| Software | Licence | For |
|---|---|---|
| [MangoHud](https://github.com/flightlessmango/MangoHud) | MIT | Recording frames on Linux |
| [UE4SS](https://github.com/UE4SS-RE/RE-UE4SS) | MIT | Checking that settings took effect |
| [pyooz](https://pypi.org/project/pyooz/) | GPLv3 | Reading saves in `ammo-check` |

No Palworld files, saves or artwork are included. Palworld belongs to Pocketpair, Inc., which has no connection with this project.

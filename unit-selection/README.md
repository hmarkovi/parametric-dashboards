# unit-selection

Unit selection for NVLAX PVT / DOE inspection versus the general population. Skill: `.github/skills/unit-selection-pvt/SKILL.md`.

| Folder | Selection basis |
|---|---|
| `tail-units/` | Tail units (SICC, Vmin, DTS, FEM per domain; score / coverage / extreme modes) and the 766-unit candidate list |
| `median-units/` | 5 units spanning SICC / CDYN high, typical and low (median unit) |
| `atom-dts-spread/` | Atom-vs-Atom DTS spread: 5 units with one Atom clearly hotter, 5 units with uniform Atoms (sensor-level OCC_DTS) |

Outputs (HTML, CSV, AQUA raw exports) go to `R:\Products\NVL\NVL-AX\Analysis\Unit selection PVT 20261215\` and are not stored in the repo.

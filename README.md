# Non-Planar Infill — PrusaSlicer Post-Processing Script

Modulates the Z-axis of internal infill lines to create a sine wave or heightmap-driven 3D surface, improving top layer quality and mechanical strength.

---

## Requirements

```bash
pip install Pillow numpy
```

Python 3.8 or newer.

---

## Installation

1. Download `nonPlanarInfill.py` and place it in a path **with no spaces**, e.g.:
   - Windows: `C:/scripts/nonPlanarInfill.py`
   - macOS/Linux: `/home/yourname/scripts/nonPlanarInfill.py`

2. In PrusaSlicer, go to **Print Settings → Output options → Post-processing scripts** and add one of the following:

**Sine wave mode** (no extra files needed):
```
python "C:/scripts/nonPlanarInfill.py" --amplitude 0.6 --frequency 1.1;
```

**Heightmap mode** (uses a grayscale PNG to shape the Z path):
```
python "C:/scripts/nonPlanarInfill.py" --heightmap "C:/scripts/surface.png" --amplitude 0.6;
```

> On macOS/Linux, replace `python` with `python3`.  
> The trailing semicolon `;` is required by PrusaSlicer.

---

## Parameters

| Parameter | Default | Description |
|---|---|---|
| `--amplitude` | `0.5` | Max Z offset in mm |
| `--frequency` | `1.0` | Sine wave frequency (sine mode only) |
| `--heightmap` | *(none)* | Path to grayscale PNG. Black = valley, White = peak |

---

## Recommended PrusaSlicer Settings

| Setting | Value |
|---|---|
| Fill pattern | Rectilinear or Grid |
| Infill density | 15–40% |
| Top solid layers | ≥ 3 |
| Bottom solid layers | ≥ 3 |

---

## How the Heightmap Works

The PNG is automatically mapped to the detected print area — no manual bed size input required.
Pixel brightness controls the Z offset at each point:

```
Black (0)   →  -amplitude
Gray  (128) →   0
White (255) →  +amplitude
```

A simple heightmap can be created in any image editor or exported from Blender as a displacement map.

---

## Troubleshooting

**Script not running** — Check that the Python path is correct. Use the full path to the executable if needed, e.g. `C:/Python311/python.exe`.

**No Z modulation visible** — Make sure the slicer is using Rectilinear/Grid infill and that the object has at least 3 top and bottom solid layers.

**Check logs** — A `gcode_debug.log` file is written to the same directory as the script after each run.

---

## License

GNU General Public License v3.0. Original work by Roman Tenger (2025).

# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program. If not, see <https://www.gnu.org/licenses/>.
#
# Copyright (c) [2025] [Roman Tenger]
# Modified: Heightmap support + arc_length fix

import re
import math
import sys
import logging
import argparse

# ── [NEW] Heightmap dependencies ─────────────────────────────────────────────
try:
    from PIL import Image
    import numpy as np
    HEIGHTMAP_AVAILABLE = True
except ImportError:
    HEIGHTMAP_AVAILABLE = False
# ─────────────────────────────────────────────────────────────────────────────

logging.basicConfig(
    level=logging.DEBUG,
    format="%(asctime)s - %(levelname)s - %(message)s",
    handlers=[
        logging.FileHandler("gcode_debug.log"),
        logging.StreamHandler(sys.stdout)
    ]
)

# Default parameters for non-planar infill modulation
DEFAULT_AMPLITUDE = 0.5   # Default Z variation in mm
DEFAULT_FREQUENCY = 1.0   # Default frequency of the sine wave
SEGMENT_LENGTH    = 1.0   # Split infill lines into segments of this length (mm)


# ══════════════════════════════════════════════════════════════════════════════
# [NEW] HeightmapSampler
# Loads a grayscale PNG where:
#   pixel value 0   (black) → -amplitude  (valley)
#   pixel value 255 (white) →  +amplitude (peak)
#
# The PNG is mapped onto the print bed using the bounding box
# extracted from the G-code (auto-detected, no manual input needed).
# ══════════════════════════════════════════════════════════════════════════════
class HeightmapSampler:
    def __init__(self, image_path, bed_x_min, bed_x_max, bed_y_min, bed_y_max, amplitude):
        if not HEIGHTMAP_AVAILABLE:
            raise RuntimeError("Pillow and numpy are required for heightmap mode. "
                               "Install with: pip install Pillow numpy")

        img = Image.open(image_path).convert("L")   # grayscale
        # [NEW] Flip vertically: PNG origin is top-left, G-code origin is bottom-left
        img = img.transpose(Image.FLIP_TOP_BOTTOM)
        self.data      = np.array(img, dtype=np.float32) / 255.0  # 0.0 – 1.0
        self.height_px, self.width_px = self.data.shape

        self.bed_x_min = bed_x_min
        self.bed_x_max = bed_x_max
        self.bed_y_min = bed_y_min
        self.bed_y_max = bed_y_max
        self.amplitude = amplitude

        logging.info(f"[Heightmap] Loaded '{image_path}' "
                     f"({self.width_px}x{self.height_px}px) "
                     f"mapped to bed "
                     f"X[{bed_x_min:.1f},{bed_x_max:.1f}] "
                     f"Y[{bed_y_min:.1f},{bed_y_max:.1f}]")

    def sample(self, x, y):
        """
        [NEW] Bilinear interpolation: world (x,y) → Z offset in mm.
        Returns a value in [-amplitude, +amplitude].
        """
        # Normalize to [0, 1] within bed bounds
        u = (x - self.bed_x_min) / max(self.bed_x_max - self.bed_x_min, 1e-6)
        v = (y - self.bed_y_min) / max(self.bed_y_max - self.bed_y_min, 1e-6)
        u = max(0.0, min(1.0, u))
        v = max(0.0, min(1.0, v))

        # Pixel coordinates (float)
        px = u * (self.width_px  - 1)
        py = v * (self.height_px - 1)

        # Integer corners
        x0, y0 = int(px), int(py)
        x1 = min(x0 + 1, self.width_px  - 1)
        y1 = min(y0 + 1, self.height_px - 1)

        # Fractional parts
        fx = px - x0
        fy = py - y0

        # Bilinear interpolation
        val = (self.data[y0, x0] * (1 - fx) * (1 - fy) +
               self.data[y0, x1] *      fx  * (1 - fy) +
               self.data[y1, x0] * (1 - fx) *      fy  +
               self.data[y1, x1] *      fx  *      fy)

        # Map [0,1] → [-amplitude, +amplitude]
        return self.amplitude * (val * 2.0 - 1.0)


# Auto-detect bed bounding box from all XY moves in the G-code
def detect_bed_bounds(lines):
    xs, ys = [], []
    for line in lines:
        m = re.search(r'X([-+]?\d*\.?\d+)\s*Y([-+]?\d*\.?\d+)', line)
        if m:
            xs.append(float(m.group(1)))
            ys.append(float(m.group(2)))
    if not xs:
        return 0, 220, 0, 220   # fallback: common 220mm bed
    return min(xs), max(xs), min(ys), max(ys)


def segment_line(x1, y1, x2, y2, segment_length):
    """Divide a line into smaller segments. Returns list of (x, y, arc_length)."""
    segments = []
    total_length = math.sqrt((x2 - x1)**2 + (y2 - y1)**2)
    num_segments = max(1, int(total_length // segment_length))

    for i in range(num_segments + 1):
        t = i / num_segments
        x = x1 + t * (x2 - x1)
        y = y1 + t * (y2 - y1)
        # [FIX] Arc length along this specific line (not global X coordinate)
        arc = t * total_length
        segments.append((x, y, arc))

    logging.debug(f"Segmented line ({x1:.2f},{y1:.2f})->({x2:.2f},{y2:.2f}) "
                  f"into {len(segments)} segments.")
    return segments


def reset_modulation_state():
    """Reset parameters for Z-modulation to avoid propagating patterns."""
    global last_sx
    last_sx = 0


def process_gcode(input_file, amplitude, frequency, heightmap_sampler=None):
    modified_lines  = []
    current_z       = 0
    in_infill       = False
    last_bottom_layer = 0
    next_top_layer  = float('inf')
    processed_indices = set()

    logging.info(f"Processing file: {input_file}")
    # [NEW] Log which Z mode is active
    mode = "heightmap" if heightmap_sampler else "sine"
    logging.info(f"[Mode] Z modulation: {mode}")

    with open(input_file, 'r') as file:
        lines = file.readlines()

    solid_infill_heights = []
    for line in lines:
        if line.startswith('G1') and 'Z' in line:
            z_match = re.search(r'Z([-+]?\d*\.?\d+)', line)
            if z_match:
                current_z = float(z_match.group(1))
        if ';TYPE:Solid infill' in line:
            solid_infill_heights.append(current_z)

    def update_layer_bounds(current_z):
        nonlocal last_bottom_layer, next_top_layer
        lower_layers = [z for z in solid_infill_heights if z < current_z]
        upper_layers = [z for z in solid_infill_heights if z > current_z]
        if lower_layers:
            last_bottom_layer = max(lower_layers)
        if upper_layers:
            next_top_layer = min(upper_layers)

    for line_num, line in enumerate(lines):
        if line.startswith('G1') and 'Z' in line:
            z_match = re.search(r'Z([-+]?\d*\.?\d+)', line)
            if z_match:
                current_z = float(z_match.group(1))
                reset_modulation_state()
                update_layer_bounds(current_z)
                logging.debug(f"Layer change detected: Z = {current_z}")

        if ';TYPE:Internal infill' in line:
            in_infill = True
            logging.debug(f"Entered infill section at line {line_num}.")
        elif line.startswith(';TYPE:'):
            if in_infill:
                logging.debug(f"Exited infill section at line {line_num}.")
            in_infill = False

        if in_infill and line_num not in processed_indices and 'E' in line:
            processed_indices.add(line_num)
            match = re.search(r'X([-+]?\d*\.?\d+)\s*Y([-+]?\d*\.?\d+)\s*E([-+]?\d*\.?\d+)', line)
            if match:
                x1 = float(match.group(1))
                y1 = float(match.group(2))
                e  = float(match.group(3))

                next_line_index = line_num + 1
                if next_line_index < len(lines):
                    next_line  = lines[next_line_index]
                    next_match = re.search(
                        r'X([-+]?\d*\.?\d+)\s*Y([-+]?\d*\.?\d+)\s*E([-+]?\d*\.?\d+)',
                        next_line)
                    if next_match:
                        x2 = float(next_match.group(1))
                        y2 = float(next_match.group(2))

                        # segment_line now returns (x, y, arc_length)
                        segments    = segment_line(x1, y1, x2, y2, SEGMENT_LENGTH)
                        num_segments = len(segments)

                        distance_to_top    = next_top_layer - current_z
                        distance_to_bottom = current_z - last_bottom_layer
                        total_distance     = next_top_layer - last_bottom_layer
                        if total_distance > 0:
                            scaling_factor = min(distance_to_top, distance_to_bottom) / total_distance
                        else:
                            scaling_factor = 0.0

                        for i, (sx, sy, arc) in enumerate(segments):
                            extrusion_per_segment = e / num_segments if num_segments > 0 else e

                            if heightmap_sampler:
                                # Heightmap mode 
                                # Raw offset from PNG pixel, already in mm
                                raw_offset = heightmap_sampler.sample(sx, sy)
                                # Still apply scaling_factor so the wave
                                # gracefully flattens near solid layers
                                z_mod = current_z + raw_offset * scaling_factor
                            else:
                                # Sine mode: use arc length, not sx ─
                                # Original bug: sin(frequency * sx) used the
                                # X coordinate, making waves depend on print
                                # direction. arc is distance along the line.
                                z_mod = current_z + amplitude * scaling_factor * math.sin(frequency * arc)

                            modified_line = (f"G1 X{sx:.3f} Y{sy:.3f} "
                                             f"Z{z_mod:.3f} "
                                             f"E{extrusion_per_segment:.5f}\n")
                            modified_lines.append(modified_line)
                            logging.debug(f"Segment {i}: {modified_line.strip()}")
                        continue

        modified_lines.append(line)

    return modified_lines


def save_gcode(output_file, lines):
    with open(output_file, 'w') as file:
        file.writelines(lines)
    logging.info(f"Saved modified G-code to: {output_file}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Add non-planar modulation to G-code.")
    parser.add_argument("input_file",
                        help="The input G-code file.")
    parser.add_argument("-amplitude", "--amplitude", type=float,
                        default=DEFAULT_AMPLITUDE,
                        help="Amplitude of the Z modulation in mm (default: 0.6).")
    parser.add_argument("-frequency", "--frequency", type=float,
                        default=DEFAULT_FREQUENCY,
                        help="Frequency of sine wave — ignored in heightmap mode (default: 1.1).")
    # [NEW] Optional heightmap argument
    parser.add_argument("-heightmap", "--heightmap", type=str, default=None,
                        help="Path to a grayscale PNG heightmap. "
                             "Black=valley, White=peak. "
                             "If omitted, falls back to sine wave mode.")

    args = parser.parse_args()

    input_file  = args.input_file
    amplitude   = args.amplitude
    frequency   = args.frequency
    output_file = input_file

    logging.info(f"Amplitude: {amplitude}  Frequency: {frequency}")

    # [NEW] Build heightmap sampler if PNG path was given
    heightmap_sampler = None
    if args.heightmap:
        with open(input_file, 'r') as f:
            raw_lines = f.readlines()
        x_min, x_max, y_min, y_max = detect_bed_bounds(raw_lines)
        logging.info(f"Detected bed bounds: X[{x_min:.1f},{x_max:.1f}] Y[{y_min:.1f},{y_max:.1f}]")
        heightmap_sampler = HeightmapSampler(
            args.heightmap, x_min, x_max, y_min, y_max, amplitude
        )

    modified_lines = process_gcode(input_file, amplitude, frequency, heightmap_sampler)
    save_gcode(output_file, modified_lines)

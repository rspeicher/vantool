#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["pillow", "requests"]
# ///

"""Generate a satellite map overlay from GPX data and composite onto video."""

import argparse
import math
import os
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PIL import Image, ImageDraw
import requests


@dataclass
class GpsPoint:
    time: datetime
    lat: float
    lon: float
    speed: float  # m/s


def parse_gpx(path: str) -> list[GpsPoint]:
    tree = ET.parse(path)
    ns = {"gpx": "http://www.topografix.com/GPX/1/1"}
    points = []
    for trkpt in tree.iter("{http://www.topografix.com/GPX/1/1}trkpt"):
        lat = float(trkpt.attrib["lat"])
        lon = float(trkpt.attrib["lon"])
        time_el = trkpt.find("gpx:time", ns)
        speed_el = trkpt.find("gpx:speed", ns)
        time = datetime.fromisoformat(time_el.text.replace("Z", "+00:00"))
        speed = float(speed_el.text) if speed_el is not None else 0.0
        points.append(GpsPoint(time=time, lat=lat, lon=lon, speed=speed))
    points.sort(key=lambda p: p.time)
    return points


def interpolate_point(points: list[GpsPoint], target_time: datetime) -> GpsPoint:
    """Find the GPS position at target_time by linear interpolation."""
    if target_time <= points[0].time:
        return points[0]
    if target_time >= points[-1].time:
        return points[-1]

    # Binary search for the bracketing pair
    lo, hi = 0, len(points) - 1
    while lo < hi - 1:
        mid = (lo + hi) // 2
        if points[mid].time <= target_time:
            lo = mid
        else:
            hi = mid

    a, b = points[lo], points[hi]
    span = (b.time - a.time).total_seconds()
    if span == 0:
        return a
    t = (target_time - a.time).total_seconds() / span
    return GpsPoint(
        time=target_time,
        lat=a.lat + (b.lat - a.lat) * t,
        lon=a.lon + (b.lon - a.lon) * t,
        speed=a.speed + (b.speed - a.speed) * t,
    )


TILE_SIZE = 256

TILE_URLS = {
    "satellite": "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
    "dark": "https://basemaps.cartocdn.com/dark_all/{z}/{x}/{y}@2x.png",
    "light": "https://basemaps.cartocdn.com/light_all/{z}/{x}/{y}@2x.png",
}


def lat_lon_to_pixel(lat: float, lon: float, zoom: int) -> tuple[float, float]:
    """Convert lat/lon to global pixel coordinates at given zoom level."""
    n = 2 ** zoom
    px = (lon + 180.0) / 360.0 * n * TILE_SIZE
    lat_rad = math.radians(lat)
    py = (1.0 - math.log(math.tan(lat_rad) + 1.0 / math.cos(lat_rad)) / math.pi) / 2.0 * n * TILE_SIZE
    return px, py


def fetch_tile(style: str, z: int, x: int, y: int, cache_dir: Path) -> Image.Image:
    """Fetch a tile from cache or network."""
    cache_path = cache_dir / style / str(z) / str(x) / f"{y}.png"
    if cache_path.exists():
        return Image.open(cache_path).convert("RGBA")

    url = TILE_URLS[style].format(z=z, x=x, y=y)
    resp = requests.get(url, timeout=10, headers={"User-Agent": "dashcam-map-overlay/1.0"})
    resp.raise_for_status()

    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_bytes(resp.content)
    return Image.open(cache_path).convert("RGBA")


def render_frame(
    lat: float,
    lon: float,
    zoom: int,
    size: int,
    style: str,
    dot_color: str,
    trail_points: list[GpsPoint] | None,
    trail_mode: str,
    cache_dir: Path,
) -> Image.Image:
    """Render a single map frame centered on (lat, lon)."""
    center_px, center_py = lat_lon_to_pixel(lat, lon, zoom)

    # Determine which tiles we need
    half = size / 2
    left = center_px - half
    top = center_py - half
    right = center_px + half
    bottom = center_py + half

    tile_x_min = int(left // TILE_SIZE)
    tile_x_max = int(right // TILE_SIZE)
    tile_y_min = int(top // TILE_SIZE)
    tile_y_max = int(bottom // TILE_SIZE)

    # Stitch tiles into a larger image
    grid_w = (tile_x_max - tile_x_min + 1) * TILE_SIZE
    grid_h = (tile_y_max - tile_y_min + 1) * TILE_SIZE
    grid = Image.new("RGBA", (grid_w, grid_h))

    for tx in range(tile_x_min, tile_x_max + 1):
        for ty in range(tile_y_min, tile_y_max + 1):
            tile = fetch_tile(style, zoom, tx, ty, cache_dir)
            # Resize tile to TILE_SIZE if it's @2x
            if tile.size != (TILE_SIZE, TILE_SIZE):
                tile = tile.resize((TILE_SIZE, TILE_SIZE), Image.LANCZOS)
            paste_x = (tx - tile_x_min) * TILE_SIZE
            paste_y = (ty - tile_y_min) * TILE_SIZE
            grid.paste(tile, (paste_x, paste_y))

    # Crop to the size×size region centered on our point
    crop_x = int(center_px - tile_x_min * TILE_SIZE - half)
    crop_y = int(center_py - tile_y_min * TILE_SIZE - half)
    frame = grid.crop((crop_x, crop_y, crop_x + size, crop_y + size))

    draw = ImageDraw.Draw(frame)

    # Draw trail if enabled
    if trail_mode != "none" and trail_points:
        projected = []
        for pt in trail_points:
            px, py = lat_lon_to_pixel(pt.lat, pt.lon, zoom)
            sx = int(px - left)
            sy = int(py - top)
            projected.append((sx, sy))
        if len(projected) >= 2:
            r, g, b = _parse_hex_color(dot_color)
            draw.line(projected, fill=(r, g, b, 160), width=2)

    # Draw position dot at center
    cx, cy = size // 2, size // 2
    r, g, b = _parse_hex_color(dot_color)
    # Outer ring
    draw.ellipse(
        [cx - 10, cy - 10, cx + 10, cy + 10],
        fill=(r, g, b, 80),
    )
    # Inner dot
    draw.ellipse(
        [cx - 6, cy - 6, cx + 6, cy + 6],
        fill=(r, g, b, 255),
    )
    # White core highlight
    draw.ellipse(
        [cx - 2, cy - 2, cx + 2, cy + 2],
        fill=(255, 255, 255, 180),
    )

    # Apply rounded corners
    frame = _apply_rounded_corners(frame, radius=16)

    return frame


def _parse_hex_color(hex_color: str) -> tuple[int, int, int]:
    """Parse '#rrggbb' to (r, g, b)."""
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _apply_rounded_corners(img: Image.Image, radius: int) -> Image.Image:
    """Apply rounded corners by masking with a rounded rectangle."""
    mask = Image.new("L", img.size, 0)
    draw = ImageDraw.Draw(mask)
    draw.rounded_rectangle([0, 0, img.size[0], img.size[1]], radius=radius, fill=255)
    img.putalpha(mask)
    return img


def get_video_duration(path: str) -> float:
    """Get video duration in seconds using ffprobe."""
    result = subprocess.run(
        ["ffprobe", "-v", "quiet", "-show_entries", "format=duration",
         "-of", "csv=p=0", path],
        capture_output=True, text=True,
    )
    return float(result.stdout.strip())


def generate_frames(
    points: list[GpsPoint],
    video_duration: float,
    speed: float,
    zoom: int,
    size: int,
    style: str,
    dot_color: str,
    trail_mode: str,
    cache_dir: Path,
    frames_dir: Path,
) -> int:
    """Generate one map frame per video second. Returns frame count."""
    frames_dir.mkdir(parents=True, exist_ok=True)
    gps_start = points[0].time
    total_frames = int(video_duration)

    for sec in range(total_frames):
        real_elapsed = sec * speed
        target_time = gps_start + timedelta(seconds=real_elapsed)
        pt = interpolate_point(points, target_time)

        trail_pts = None
        if trail_mode == "growing":
            trail_pts = [
                interpolate_point(points, gps_start + timedelta(seconds=s * speed))
                for s in range(0, sec + 1, max(1, sec // 200))  # sample up to 200 trail points
            ]
        elif trail_mode == "full":
            step = max(1, len(points) // 200)
            trail_pts = points[::step]

        frame = render_frame(
            lat=pt.lat, lon=pt.lon, zoom=zoom, size=size,
            style=style, dot_color=dot_color,
            trail_points=trail_pts, trail_mode=trail_mode,
            cache_dir=cache_dir,
        )
        frame.save(frames_dir / f"{sec + 1:04d}.png")

        if sec % 60 == 0:
            print(f"  Frame {sec + 1}/{total_frames} ({sec * 100 // total_frames}%)")

    print(f"  Generated {total_frames} frames")
    return total_frames


def composite_video(
    video_path: str,
    frames_dir: Path,
    output_path: str,
    position: str,
    margin: int,
    opacity: float,
):
    """Overlay frames onto video using ffmpeg."""
    overlay_x = {
        "bottom-right": f"W-w-{margin}",
        "bottom-left": str(margin),
        "top-right": f"W-w-{margin}",
        "top-left": str(margin),
    }
    overlay_y = {
        "bottom-right": f"H-h-{margin}",
        "bottom-left": f"H-h-{margin}",
        "top-right": str(margin),
        "top-left": str(margin),
    }

    x, y = overlay_x[position], overlay_y[position]
    alpha_filter = f"format=rgba,colorchannelmixer=aa={opacity}" if opacity < 1.0 else "format=rgba"

    cmd = [
        "ffmpeg", "-y",
        "-i", video_path,
        "-framerate", "1", "-i", f"{frames_dir}/%04d.png",
        "-filter_complex",
        f"[1:v]{alpha_filter}[map];[0:v][map]overlay={x}:{y}:shortest=1",
        "-c:v", "libx264", "-crf", "18", "-preset", "medium",
        "-c:a", "copy",
        output_path,
    ]

    print(f"\nRunning ffmpeg:")
    print(f"  {' '.join(cmd)}\n")
    subprocess.run(cmd, check=True)


def main():
    parser = argparse.ArgumentParser(description="Overlay a GPS map onto dashcam video")
    parser.add_argument("--gpx", required=True, help="GPX track file")
    parser.add_argument("--video", required=True, help="Input video file")
    parser.add_argument("-o", "--output", required=True, help="Output video file")
    parser.add_argument("--speed", type=float, default=1.0, help="Playback speed multiplier (default: 1)")
    parser.add_argument("--size", type=int, default=360, help="Map overlay size in pixels (default: 360)")
    parser.add_argument("--position", default="bottom-right",
                        choices=["top-left", "top-right", "bottom-left", "bottom-right"],
                        help="Overlay position (default: bottom-right)")
    parser.add_argument("--zoom", type=int, default=14, help="Map zoom level 1-19 (default: 14)")
    parser.add_argument("--style", default="satellite", choices=["satellite", "dark", "light"],
                        help="Map tile style (default: satellite)")
    parser.add_argument("--trail", default="none", choices=["none", "growing", "full"],
                        help="Trail mode (default: none)")
    parser.add_argument("--dot-color", default="#ff4444", help="Position dot color as hex (default: #ff4444)")
    parser.add_argument("--margin", type=int, default=20, help="Pixels from video edge (default: 20)")
    parser.add_argument("--opacity", type=float, default=0.85, help="Map opacity 0.0-1.0 (default: 0.85)")
    parser.add_argument("--frames-only", action="store_true", help="Generate frames without compositing")
    args = parser.parse_args()

    cache_dir = Path(".tile_cache")
    frames_dir = Path("frames")

    print(f"Parsing {args.gpx}...")
    points = parse_gpx(args.gpx)
    print(f"  {len(points)} GPS points, {points[0].time} to {points[-1].time}")

    print(f"Getting video duration from {args.video}...")
    duration = get_video_duration(args.video)
    print(f"  {duration:.1f} seconds ({duration / 60:.1f} minutes)")

    print(f"Generating {args.size}x{args.size} map frames (zoom={args.zoom}, style={args.style})...")
    generate_frames(
        points=points, video_duration=duration, speed=args.speed,
        zoom=args.zoom, size=args.size, style=args.style,
        dot_color=args.dot_color, trail_mode=args.trail,
        cache_dir=cache_dir, frames_dir=frames_dir,
    )

    if args.frames_only:
        print(f"\nFrames saved to {frames_dir}/")
        return

    print("Compositing onto video...")
    composite_video(
        video_path=args.video, frames_dir=frames_dir,
        output_path=args.output, position=args.position,
        margin=args.margin, opacity=args.opacity,
    )

    shutil.rmtree(frames_dir)
    print(f"\nDone! Output: {args.output}")


if __name__ == "__main__":
    main()

"""Generate a standalone map video from GPX data.

Produces a ProRes 4444 video with alpha transparency, suitable for
compositing in a video editor. Each GPS point maps to ~1 second of
output video, so the result stays in sync with the original dashcam
footage regardless of recording gaps.
"""

import shutil
import subprocess
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from PIL import Image, ImageDraw
from rich.console import Console
from rich.progress import (
    BarColumn,
    Progress,
    SpinnerColumn,
    TaskProgressColumn,
    TextColumn,
    TimeElapsedColumn,
    TimeRemainingColumn,
)

from vantool.gps import GpsPoint, interpolate_by_index, parse_gpx
from vantool.tiles import TILE_SIZE, fetch_tile, lat_lon_to_pixel


# ---------------------------------------------------------------------------
# Frame rendering
# ---------------------------------------------------------------------------


def _parse_hex_color(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _apply_rounded_corners(img: Image.Image, radius: int) -> Image.Image:
    ss = 4
    w, h = img.size
    mask = Image.new("L", (w * ss, h * ss), 0)
    draw = ImageDraw.Draw(mask)
    draw.rounded_rectangle([0, 0, w * ss, h * ss], radius=radius * ss, fill=255)
    mask = mask.resize((w, h), Image.LANCZOS)
    img.putalpha(mask)
    return img


def _render_frame(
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

    half = size / 2
    left = center_px - half
    top = center_py - half

    tile_x_min = int(left // TILE_SIZE)
    tile_x_max = int((center_px + half) // TILE_SIZE)
    tile_y_min = int(top // TILE_SIZE)
    tile_y_max = int((center_py + half) // TILE_SIZE)

    grid_w = (tile_x_max - tile_x_min + 1) * TILE_SIZE
    grid_h = (tile_y_max - tile_y_min + 1) * TILE_SIZE
    grid = Image.new("RGBA", (grid_w, grid_h))

    for tx in range(tile_x_min, tile_x_max + 1):
        for ty in range(tile_y_min, tile_y_max + 1):
            tile = fetch_tile(style, zoom, tx, ty, cache_dir)
            if tile.size != (TILE_SIZE, TILE_SIZE):
                tile = tile.resize((TILE_SIZE, TILE_SIZE), Image.LANCZOS)
            grid.paste(
                tile, ((tx - tile_x_min) * TILE_SIZE, (ty - tile_y_min) * TILE_SIZE)
            )

    crop_x = int(center_px - tile_x_min * TILE_SIZE - half)
    crop_y = int(center_py - tile_y_min * TILE_SIZE - half)
    frame = grid.crop((crop_x, crop_y, crop_x + size, crop_y + size))

    # Draw trail and dot on a 4x supersampled overlay for anti-aliasing,
    # then composite onto the map at native resolution.
    ss = 4
    overlay = Image.new("RGBA", (size * ss, size * ss), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    # Draw trail
    if trail_mode != "none" and trail_points and len(trail_points) >= 2:
        r, g, b = _parse_hex_color(dot_color)
        projected = [
            (int((px - left) * ss), int((py - top) * ss))
            for pt in trail_points
            for px, py in [lat_lon_to_pixel(pt.lat, pt.lon, zoom)]
        ]
        if trail_mode == "recent":
            for i in range(len(projected) - 1):
                alpha = int(40 + 160 * (i / (len(projected) - 1)))
                draw.line(
                    [projected[i], projected[i + 1]],
                    fill=(r, g, b, alpha),
                    width=3 * ss,
                )
        elif len(projected) >= 2:
            draw.line(projected, fill=(r, g, b, 160), width=2 * ss)

    # Position dot
    cx, cy = size * ss // 2, size * ss // 2
    r, g, b = _parse_hex_color(dot_color)
    draw.ellipse(
        [cx - 10 * ss, cy - 10 * ss, cx + 10 * ss, cy + 10 * ss], fill=(r, g, b, 80)
    )
    draw.ellipse(
        [cx - 6 * ss, cy - 6 * ss, cx + 6 * ss, cy + 6 * ss], fill=(r, g, b, 255)
    )
    draw.ellipse(
        [cx - 2 * ss, cy - 2 * ss, cx + 2 * ss, cy + 2 * ss], fill=(255, 255, 255, 180)
    )

    overlay = overlay.resize((size, size), Image.LANCZOS)
    frame = Image.alpha_composite(frame, overlay)

    return _apply_rounded_corners(frame, radius=16)


# ---------------------------------------------------------------------------
# Parallel frame generation
# ---------------------------------------------------------------------------


def _render_one_frame(args: tuple) -> int:
    """Worker function for parallel frame generation. Returns frame index."""
    (
        i,
        fps,
        points,
        trail_mode,
        trail_duration,
        zoom,
        size,
        style,
        dot_color,
        cache_dir,
        frames_dir,
    ) = args

    idx = i / fps
    pt = interpolate_by_index(points, idx)

    trail_pts = None
    if trail_mode == "recent":
        start_idx = max(0, idx - trail_duration)
        num_samples = min(100, int(trail_duration))
        trail_pts = [
            interpolate_by_index(
                points,
                start_idx + s * (idx - start_idx) / max(1, num_samples),
            )
            for s in range(num_samples + 1)
        ]
    elif trail_mode == "growing":
        step = max(1, int(idx) // 200)
        trail_pts = [points[j] for j in range(0, int(idx) + 1, step)]
    elif trail_mode == "full":
        step = max(1, len(points) // 200)
        trail_pts = points[::step]

    frame = _render_frame(
        lat=pt.lat,
        lon=pt.lon,
        zoom=zoom,
        size=size,
        style=style,
        dot_color=dot_color,
        trail_points=trail_pts,
        trail_mode=trail_mode,
        cache_dir=Path(cache_dir),
    )
    frame.save(Path(frames_dir) / f"{i + 1:06d}.png")
    return i


def _prefetch_tiles(
    points: list[GpsPoint],
    total_frames: int,
    fps: int,
    zoom: int,
    size: int,
    style: str,
    cache_dir: Path,
    progress: Progress,
) -> None:
    """Pre-fetch tiles to warm the cache before parallel render."""
    sample_step = max(1, fps * 2)
    samples = list(range(0, total_frames, sample_step))
    task = progress.add_task("Pre-fetching tiles", total=len(samples))
    half = size / 2

    for i in samples:
        pt = interpolate_by_index(points, i / fps)
        cx, cy = lat_lon_to_pixel(pt.lat, pt.lon, zoom)
        for tx in range(
            int((cx - half) // TILE_SIZE), int((cx + half) // TILE_SIZE) + 1
        ):
            for ty in range(
                int((cy - half) // TILE_SIZE), int((cy + half) // TILE_SIZE) + 1
            ):
                fetch_tile(style, zoom, tx, ty, cache_dir)
        progress.advance(task)


def _generate_frames(
    points: list[GpsPoint],
    total_frames: int,
    fps: int,
    workers: int,
    zoom: int,
    size: int,
    style: str,
    dot_color: str,
    trail_mode: str,
    trail_duration: float,
    cache_dir: Path,
    frames_dir: Path,
    progress: Progress,
) -> None:
    """Render all frames in parallel with progress updates."""
    shared_args = (
        fps,
        points,
        trail_mode,
        trail_duration,
        zoom,
        size,
        style,
        dot_color,
        str(cache_dir),
        str(frames_dir),
    )
    work = [(i, *shared_args) for i in range(total_frames)]
    task = progress.add_task("Rendering frames", total=total_frames)

    with ProcessPoolExecutor(max_workers=workers) as pool:
        for _ in pool.map(
            _render_one_frame,
            work,
            chunksize=max(1, total_frames // (workers * 4)),
        ):
            progress.advance(task)


def _encode_video(
    frames_dir: Path,
    output_path: str,
    fps: int,
    console: Console,
) -> None:
    """Encode PNG frames as ProRes 4444 with alpha transparency."""
    cmd = [
        "ffmpeg",
        "-y",
        "-framerate",
        str(fps),
        "-i",
        f"{frames_dir}/%06d.png",
        "-c:v",
        "prores_ks",
        "-profile:v",
        "4444",
        "-pix_fmt",
        "yuva444p10le",
        output_path,
    ]
    with Progress(
        SpinnerColumn(),
        TextColumn("Encoding video..."),
        TimeElapsedColumn(),
        console=console,
    ) as progress:
        progress.add_task("encode", total=None)
        subprocess.run(cmd, check=True, capture_output=True)


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------


def run(
    gpx: str,
    output: str,
    fps: int,
    workers: int,
    size: int,
    zoom: int,
    style: str,
    trail: str,
    trail_duration: float,
    dot_color: str,
    frames_only: bool,
    console: Console,
) -> None:
    """Generate a standalone map video from GPX data."""
    cache_dir = Path(".tile_cache")
    frames_dir = Path("frames")

    points = parse_gpx(gpx)
    duration = len(points)
    console.print(
        f"Parsed {len(points)} GPS points, ~{duration}s ({duration / 60:.1f} min)"
    )

    total_frames = len(points) * fps
    frames_dir.mkdir(parents=True, exist_ok=True)

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TaskProgressColumn(),
        TimeElapsedColumn(),
        TimeRemainingColumn(),
        console=console,
    ) as progress:
        _prefetch_tiles(
            points,
            total_frames,
            fps,
            zoom,
            size,
            style,
            cache_dir,
            progress,
        )
        _generate_frames(
            points,
            total_frames,
            fps,
            workers,
            zoom,
            size,
            style,
            dot_color,
            trail,
            trail_duration,
            cache_dir,
            frames_dir,
            progress,
        )

    if frames_only:
        console.print(f"Frames saved to {frames_dir}/")
        return

    _encode_video(frames_dir, output, fps, console)
    shutil.rmtree(frames_dir)
    console.print(f"Done! Output: {output}")

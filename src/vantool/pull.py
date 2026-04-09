"""Pull and organize dashcam footage from a Novatek 3-camera system."""

import re
import shutil
import subprocess
import sys
from pathlib import Path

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

from vantool.gps import extract_gps_points, write_gpx

NAME_MAP = {"A": "front", "B": "cabin", "C": "rear"}
FILE_PATTERN = re.compile(r"\d{8}_\d{6}_(\d+)_\w_([ABC])\.MP4$")


def filter_by_timestamp(files: list[Path], timestamp: str) -> list[Path]:
    return [f for f in files if timestamp in f.name]


def filter_by_sequence(files: list[Path], sequence: str) -> list[Path]:
    if "-" in sequence:
        start_s, end_s = sequence.split("-")
        start, end = int(start_s), int(end_s)
    else:
        start, end = int(sequence), float("inf")

    result = []
    for f in files:
        m = FILE_PATTERN.search(f.name)
        if m and start <= int(m.group(1)) <= end:
            result.append(f)
    return result


def group_by_camera(files: list[Path]) -> dict[str, list[Path]]:
    groups: dict[str, list[Path]] = {}
    for f in files:
        m = FILE_PATTERN.search(f.name)
        if m:
            camera = NAME_MAP[m.group(2)]
            groups.setdefault(camera, []).append(f)
    for cam_files in groups.values():
        cam_files.sort(key=lambda p: p.name)
    return groups


def _extract_gps(
    cameras: dict[str, list[Path]],
    base_dir: str,
    combine: bool,
    console: Console,
) -> bool:
    """Extract GPS track from the smallest available camera feed.

    Returns True if GPS points were found and written.
    """
    gps_camera = next((c for c in ("cabin", "rear", "front") if c in cameras), None)
    if not gps_camera:
        return False

    gps_files = cameras[gps_camera]
    gps_points = []

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TaskProgressColumn(),
        TimeElapsedColumn(),
        TimeRemainingColumn(),
        console=console,
    ) as progress:
        task = progress.add_task("Scanning GPS", total=len(gps_files))
        for f in gps_files:
            progress.update(task, description=f"Scanning GPS: {f.name}")
            gps_points.extend(extract_gps_points(f))
            progress.advance(task)

    if not gps_points:
        return False

    if combine:
        gpx_path = Path(f"{base_dir}-track.gpx")
    else:
        gpx_path = Path(base_dir) / "track.gpx"
    write_gpx(gps_points, gpx_path)
    console.print(f"Extracted {len(gps_points)} GPS points to {gpx_path}")
    return True


def _copy_files(
    cameras: dict[str, list[Path]],
    base_dir: str,
    console: Console,
) -> None:
    """Copy files into per-camera directories."""
    total = sum(len(fs) for fs in cameras.values())
    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TaskProgressColumn(),
        TimeElapsedColumn(),
        console=console,
    ) as progress:
        task = progress.add_task("Copying files", total=total)
        for camera, camera_files in cameras.items():
            cam_dir = Path(base_dir) / camera
            cam_dir.mkdir(parents=True, exist_ok=True)
            for f in camera_files:
                progress.update(task, description=f"Copying: {camera}/{f.name}")
                shutil.copy2(f, cam_dir)
                progress.advance(task)


def _combine_files(
    cameras: dict[str, list[Path]],
    base_dir: str,
    console: Console,
) -> None:
    """Combine files per camera using ffmpeg concat."""
    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        TimeElapsedColumn(),
        console=console,
    ) as progress:
        for camera, camera_files in cameras.items():
            task = progress.add_task(f"Combining {camera}", total=None)
            list_file = Path(f"{camera}.txt")
            list_file.write_text("\n".join(f"file '{f}'" for f in camera_files))
            subprocess.run(
                [
                    "ffmpeg",
                    "-f",
                    "concat",
                    "-safe",
                    "0",
                    "-i",
                    str(list_file),
                    "-c",
                    "copy",
                    f"{base_dir}-{camera}.mp4",
                ],
                check=True,
                capture_output=True,
            )
            list_file.unlink()
            progress.update(task, completed=1, total=1)


def run(
    directory: str,
    sequence: str | None,
    timestamp: str | None,
    combine: bool,
    gps_only: bool,
    console: Console,
) -> None:
    """Pull and organize dashcam footage."""
    files = list(Path(directory).rglob("*.MP4"))

    if timestamp:
        files = filter_by_timestamp(files, timestamp)
    if sequence:
        files = filter_by_sequence(files, sequence)

    cameras = group_by_camera(files)

    if not cameras:
        console.print("[red]No files found[/red]")
        sys.exit(1)

    counts = {cam: len(fs) for cam, fs in cameras.items()}
    if len(set(counts.values())) != 1:
        console.print("[yellow]Warning: Cameras have different file counts:[/yellow]")
        for cam, count in counts.items():
            console.print(f"  {cam}: {count} files")
        sys.exit(1)

    base_dir = sequence or timestamp

    has_gps = _extract_gps(cameras, base_dir, combine, console)

    if not has_gps:
        if gps_only:
            console.print("[red]No GPS data found in files[/red]")
            sys.exit(1)
        console.print("[yellow]Warning: No GPS data found in files[/yellow]")

    if not gps_only:
        if combine:
            _combine_files(cameras, base_dir, console)
        else:
            _copy_files(cameras, base_dir, console)

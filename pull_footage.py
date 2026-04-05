#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///

"""Pull and organize dashcam footage from a Novatek 3-camera system."""

import argparse
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

NAME_MAP = {"A": "front", "B": "cabin", "C": "rear"}

FILE_PATTERN = re.compile(r"\d{8}_\d{6}_(\d+)_\w_([ABC])\.MP4$")


@dataclass
class GpsPoint:
    lat: float
    lon: float
    time: str  # ISO 8601
    speed: float  # m/s


def nmea_to_degrees(raw: float, direction: str) -> float:
    """Convert NMEA ddmm.mmmm format to decimal degrees."""
    degrees = int(raw / 100) + (raw % 100) / 60.0
    if direction in ("S", "W"):
        degrees = -degrees
    return degrees


def parse_gnrmc(fields: list[str]) -> GpsPoint:
    t, d = fields[0], fields[8]
    return GpsPoint(
        lat=nmea_to_degrees(float(fields[2]), fields[3]),
        lon=nmea_to_degrees(float(fields[4]), fields[5]),
        time=f"20{d[4:6]}-{d[2:4]}-{d[0:2]}T{t[0:2]}:{t[2:4]}:{t[4:6]}Z",
        speed=float(fields[6]) * 0.514444,
    )


CHUNK_SIZE = 1024 * 1024  # 1 MB read chunks for GPS scanning


def extract_gps_points(path: Path) -> list[GpsPoint]:
    """Scan an MP4 for freeGPS markers and extract GNRMC sentences."""
    points = []
    marker = b"freeGPS "
    pattern = re.compile(rb"\$GN?RMC,([^\r\n\0]*)")
    # Each freeGPS block fits in 256 bytes, so overlap chunks by that much
    # to avoid splitting a marker across read boundaries.
    overlap = 256

    with open(path, "rb") as f:
        carry = b""
        while True:
            chunk = f.read(CHUNK_SIZE)
            if not chunk:
                break
            buf = carry + chunk
            pos = 0
            last_match = 0
            while True:
                pos = buf.find(marker, pos)
                if pos == -1:
                    break
                match = pattern.search(buf, pos, pos + 256)
                if match:
                    fields = (
                        match.group(1).decode("ascii", errors="ignore").split(",")
                    )
                    if len(fields) >= 9 and fields[1] == "A":
                        points.append(parse_gnrmc(fields))
                last_match = pos
                pos += 8
            # Keep the tail that might contain a split marker
            keep_from = max(0, len(buf) - overlap)
            carry = buf[keep_from:]

    return points


def write_gpx(points: list[GpsPoint], path: Path) -> None:
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<gpx version="1.1" creator="pull_footage.py"'
        ' xmlns="http://www.topografix.com/GPX/1/1">',
        "  <trk><name>Dashcam Track</name><trkseg>",
    ]
    for pt in points:
        lines.append(f'    <trkpt lat="{pt.lat:.6f}" lon="{pt.lon:.6f}">')
        lines.append(f"      <time>{pt.time}</time>")
        lines.append(f"      <speed>{pt.speed:.2f}</speed>")
        lines.append("    </trkpt>")
    lines.append("  </trkseg></trk>")
    lines.append("</gpx>")

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n")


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


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Pull and organize dashcam footage",
    )
    parser.add_argument(
        "-d", "--directory", required=True,
        help="Directory containing raw footage",
    )
    parser.add_argument(
        "-s", "--sequence",
        help="Sequence number or range (e.g., 21842 or 21842-21860)",
    )
    parser.add_argument(
        "-t", "--timestamp",
        help="Timestamp filter (e.g., 20260328_1202)",
    )
    parser.add_argument(
        "--combine", action="store_true",
        help="Combine files for each camera using ffmpeg",
    )
    parser.add_argument(
        "--gps-only", action="store_true",
        help="Extract GPS track only, no footage copy/combine",
    )
    args = parser.parse_args()

    if not args.sequence and not args.timestamp:
        parser.print_help()
        sys.exit(1)

    files = list(Path(args.directory).rglob("*.MP4"))

    if args.timestamp:
        files = filter_by_timestamp(files, args.timestamp)
    if args.sequence:
        files = filter_by_sequence(files, args.sequence)

    cameras = group_by_camera(files)

    if not cameras:
        print("No files found", file=sys.stderr)
        sys.exit(1)

    counts = {cam: len(fs) for cam, fs in cameras.items()}
    if len(set(counts.values())) != 1:
        print("Warning: Cameras have different file counts:", file=sys.stderr)
        for cam, count in counts.items():
            print(f"  {cam}: {count} files", file=sys.stderr)
        sys.exit(1)

    base_dir = args.sequence or args.timestamp

    # Extract GPS track from front camera (all cameras share the same GPS)
    if "front" in cameras:
        front_files = cameras["front"]
        gps_points = []
        for i, f in enumerate(front_files, 1):
            print(
                f"  Scanning GPS [{i}/{len(front_files)}] {f.name}",
                file=sys.stderr,
            )
            gps_points.extend(extract_gps_points(f))
        if gps_points:
            if args.combine:
                gpx_path = Path(f"{base_dir}-track.gpx")
            else:
                gpx_path = Path(base_dir) / "track.gpx"
            write_gpx(gps_points, gpx_path)
            print(
                f"Extracted {len(gps_points)} GPS points to {gpx_path}",
                file=sys.stderr,
            )

    if not args.gps_only:
        if args.combine:
            for camera, camera_files in cameras.items():
                list_file = Path(f"{camera}.txt")
                list_file.write_text(
                    "\n".join(f"file '{f}'" for f in camera_files)
                )
                subprocess.run(
                    [
                        "ffmpeg", "-f", "concat", "-safe", "0",
                        "-i", str(list_file), "-c", "copy",
                        f"{base_dir}-{camera}.mp4",
                    ],
                    check=True,
                )
                list_file.unlink()
        else:
            for camera, camera_files in cameras.items():
                cam_dir = Path(base_dir) / camera
                cam_dir.mkdir(parents=True, exist_ok=True)
                for f in camera_files:
                    shutil.copy2(f, cam_dir)


if __name__ == "__main__":
    main()

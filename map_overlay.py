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

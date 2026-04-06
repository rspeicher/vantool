"""GPS types, NMEA parsing, and GPX I/O."""

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


@dataclass
class GpsPoint:
    time: datetime
    lat: float
    lon: float
    speed: float  # m/s


# ---------------------------------------------------------------------------
# NMEA parsing (Novatek freeGPS binary format)
# ---------------------------------------------------------------------------

_CHUNK_SIZE = 1024 * 1024  # 1 MB read chunks
_MARKER = b"freeGPS "
_NMEA_RE = re.compile(rb"\$GN?RMC,([^\r\n\0]*)")


def _nmea_to_degrees(raw: float, direction: str) -> float:
    """Convert NMEA ddmm.mmmm format to decimal degrees."""
    degrees = int(raw / 100) + (raw % 100) / 60.0
    if direction in ("S", "W"):
        degrees = -degrees
    return degrees


def _parse_gnrmc(fields: list[str]) -> GpsPoint:
    t, d = fields[0], fields[8]
    return GpsPoint(
        time=datetime(
            2000 + int(d[4:6]),
            int(d[2:4]),
            int(d[0:2]),
            int(t[0:2]),
            int(t[2:4]),
            int(t[4:6]),
            tzinfo=timezone.utc,
        ),
        lat=_nmea_to_degrees(float(fields[2]), fields[3]),
        lon=_nmea_to_degrees(float(fields[4]), fields[5]),
        speed=float(fields[6]) * 0.514444,
    )


def extract_gps_points(path: Path) -> list[GpsPoint]:
    """Scan an MP4 for freeGPS markers and extract GNRMC sentences.

    Reads in 1 MB chunks with 256-byte overlap to catch markers that
    straddle chunk boundaries.
    """
    points: list[GpsPoint] = []
    overlap = 256

    with open(path, "rb") as f:
        carry = b""
        while True:
            chunk = f.read(_CHUNK_SIZE)
            if not chunk:
                break
            buf = carry + chunk
            pos = 0
            while True:
                pos = buf.find(_MARKER, pos)
                if pos == -1:
                    break
                match = _NMEA_RE.search(buf, pos, pos + 256)
                if match:
                    fields = match.group(1).decode("ascii", errors="ignore").split(",")
                    if len(fields) >= 9 and fields[1] == "A":
                        points.append(_parse_gnrmc(fields))
                pos += 8
            carry = buf[max(0, len(buf) - overlap) :]

    return points


# ---------------------------------------------------------------------------
# GPX I/O
# ---------------------------------------------------------------------------


def write_gpx(points: list[GpsPoint], path: Path) -> None:
    """Write GPS points as a GPX 1.1 track file."""
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<gpx version="1.1" creator="dashcam"'
        ' xmlns="http://www.topografix.com/GPX/1/1">',
        "  <trk><name>Dashcam Track</name><trkseg>",
    ]
    for pt in points:
        lines.append(f'    <trkpt lat="{pt.lat:.6f}" lon="{pt.lon:.6f}">')
        lines.append(f"      <time>{pt.time.strftime('%Y-%m-%dT%H:%M:%SZ')}</time>")
        lines.append(f"      <speed>{pt.speed:.2f}</speed>")
        lines.append("    </trkpt>")
    lines.append("  </trkseg></trk>")
    lines.append("</gpx>")

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n")


def parse_gpx(path: str | Path) -> list[GpsPoint]:
    """Read a GPX 1.1 track file into a list of GpsPoints."""
    tree = ET.parse(path)
    points: list[GpsPoint] = []
    for trkpt in tree.iter("{http://www.topografix.com/GPX/1/1}trkpt"):
        time_el = trkpt.find("{http://www.topografix.com/GPX/1/1}time")
        speed_el = trkpt.find("{http://www.topografix.com/GPX/1/1}speed")
        points.append(
            GpsPoint(
                time=datetime.fromisoformat(time_el.text.replace("Z", "+00:00")),
                lat=float(trkpt.attrib["lat"]),
                lon=float(trkpt.attrib["lon"]),
                speed=float(speed_el.text) if speed_el is not None else 0.0,
            )
        )
    points.sort(key=lambda p: p.time)
    return points


# ---------------------------------------------------------------------------
# Interpolation
# ---------------------------------------------------------------------------


def interpolate_by_index(points: list[GpsPoint], idx: float) -> GpsPoint:
    """Interpolate GPS position at a fractional point index."""
    if idx <= 0:
        return points[0]
    last = len(points) - 1
    if idx >= last:
        return points[last]

    lo = int(idx)
    t = idx - lo
    a, b = points[lo], points[lo + 1]
    return GpsPoint(
        time=a.time,
        lat=a.lat + (b.lat - a.lat) * t,
        lon=a.lon + (b.lon - a.lon) * t,
        speed=a.speed + (b.speed - a.speed) * t,
    )

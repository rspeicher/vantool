"""Map tile fetching, caching, and coordinate math."""

import math
from pathlib import Path

from PIL import Image
import requests

TILE_SIZE = 256

TILE_URLS = {
    "satellite": (
        "https://server.arcgisonline.com/ArcGIS/rest/services/"
        "World_Imagery/MapServer/tile/{z}/{y}/{x}"
    ),
    "dark": "https://basemaps.cartocdn.com/dark_all/{z}/{x}/{y}@2x.png",
    "light": "https://basemaps.cartocdn.com/light_all/{z}/{x}/{y}@2x.png",
}

TILE_STYLES = list(TILE_URLS.keys())


def lat_lon_to_pixel(lat: float, lon: float, zoom: int) -> tuple[float, float]:
    """Convert lat/lon to global pixel coordinates at given zoom level."""
    n = 2**zoom
    px = (lon + 180.0) / 360.0 * n * TILE_SIZE
    lat_rad = math.radians(lat)
    py = (
        (1.0 - math.log(math.tan(lat_rad) + 1.0 / math.cos(lat_rad)) / math.pi)
        / 2.0
        * n
        * TILE_SIZE
    )
    return px, py


def fetch_tile(style: str, z: int, x: int, y: int, cache_dir: Path) -> Image.Image:
    """Fetch a map tile from cache or network."""
    cache_path = cache_dir / style / str(z) / str(x) / f"{y}.png"
    if cache_path.exists():
        return Image.open(cache_path).convert("RGBA")

    url = TILE_URLS[style].format(z=z, x=x, y=y)
    resp = requests.get(url, timeout=10, headers={"User-Agent": "dashcam-map/1.0"})
    resp.raise_for_status()

    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_bytes(resp.content)
    return Image.open(cache_path).convert("RGBA")

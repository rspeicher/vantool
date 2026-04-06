"""Dashcam CLI — tools for working with Novatek dashcam footage."""

import multiprocessing

import click
from rich.console import Console

from dashcam import map as map_cmd
from dashcam import pull as pull_cmd
from dashcam.tiles import TILE_STYLES


@click.group()
@click.pass_context
def cli(ctx: click.Context) -> None:
    """Tools for working with Novatek dashcam footage."""
    ctx.ensure_object(dict)
    ctx.obj["console"] = Console(stderr=True)


@cli.command()
@click.option(
    "-d",
    "--directory",
    required=True,
    type=click.Path(exists=True),
    help="Directory containing raw footage.",
)
@click.option(
    "-s", "--sequence", help="Sequence number or range (e.g., 21842 or 21842-21860)."
)
@click.option("-t", "--timestamp", help="Timestamp filter (e.g., 20260328_1202).")
@click.option("--combine", is_flag=True, help="Combine files per camera using ffmpeg.")
@click.option("--gps-only", is_flag=True, help="Extract GPS track only, no footage.")
@click.pass_context
def pull(
    ctx: click.Context,
    directory: str,
    sequence: str | None,
    timestamp: str | None,
    combine: bool,
    gps_only: bool,
) -> None:
    """Pull and organize footage from the dashcam SD card."""
    if not sequence and not timestamp:
        raise click.UsageError("At least one of --sequence or --timestamp is required.")
    pull_cmd.run(
        directory=directory,
        sequence=sequence,
        timestamp=timestamp,
        combine=combine,
        gps_only=gps_only,
        console=ctx.obj["console"],
    )


@cli.command(name="map")
@click.option(
    "--gpx", required=True, type=click.Path(exists=True), help="GPX track file."
)
@click.option("-o", "--output", required=True, help="Output video file (.mov).")
@click.option("--fps", type=int, default=10, show_default=True, help="Frame rate.")
@click.option(
    "--workers",
    type=int,
    default=multiprocessing.cpu_count(),
    show_default=True,
    help="Parallel render workers.",
)
@click.option(
    "--size", type=int, default=360, show_default=True, help="Map size in pixels."
)
@click.option(
    "--zoom", type=int, default=14, show_default=True, help="Map zoom level (1-19)."
)
@click.option(
    "--style",
    type=click.Choice(TILE_STYLES),
    default="satellite",
    show_default=True,
    help="Map tile style.",
)
@click.option(
    "--trail",
    type=click.Choice(["none", "recent", "growing", "full"]),
    default="none",
    show_default=True,
    help="Trail mode.",
)
@click.option(
    "--trail-duration",
    type=float,
    default=120,
    show_default=True,
    help="Trail duration in seconds for 'recent' mode.",
)
@click.option(
    "--dot-color",
    default="#ff4444",
    show_default=True,
    help="Position dot color as hex.",
)
@click.option(
    "--frames-only", is_flag=True, help="Generate frames without encoding video."
)
@click.pass_context
def generate_map(
    ctx: click.Context,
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
) -> None:
    """Generate a standalone map video from GPX data."""
    map_cmd.run(
        gpx=gpx,
        output=output,
        fps=fps,
        workers=workers,
        size=size,
        zoom=zoom,
        style=style,
        trail=trail,
        trail_duration=trail_duration,
        dot_color=dot_color,
        frames_only=frames_only,
        console=ctx.obj["console"],
    )

# Vantool

[![Certified Shovelware](https://justin.searls.co/img/shovelware.svg)](https://justin.searls.co/shovelware/)

A CLI toolkit for pulling Novatek (Vantrue) multi-camera dashcam footage and
generating animated map overlays from embedded GPS data.

## Features

- **Pull & organize footage** from an SD card by sequence number or timestamp,
  with automatic sorting into front/cabin/rear camera directories
- **Combine clips** into single continuous files per camera via ffmpeg
- **Extract GPS tracks** from Novatek's proprietary `freeGPS` binary format into
  standard GPX files
- **Generate map videos** with animated position tracking, multiple trail modes,
  and satellite/dark/light map styles -- output as ProRes 4444 with alpha for
  compositing over dashcam footage

## Requirements

- Python >= 3.10
- [uv](https://docs.astral.sh/uv/) (package manager)
- [ffmpeg](https://ffmpeg.org/) (for `--combine` and map video encoding)

## Installation

```bash
uv tool install .
```

Or run directly without installing:

```bash
uv run vantool --help
```

## Usage

### Pull footage from the dashcam SD card

```bash
# Copy files for a sequence range, organized by camera
vantool pull -d /Volumes/DASHCAM -s 21842-21860

# Combine into single files per camera
vantool pull -d /Volumes/DASHCAM -s 21842-21860 --combine

# Filter by timestamp prefix
vantool pull -d /Volumes/DASHCAM -t 20260328_1202

# Extract only the GPS track (no footage copied)
vantool pull -d /Volumes/DASHCAM -s 21842-21860 --gps-only
```

GPS extraction happens automatically during every pull. The embedded GPS data is
identical across all three cameras, so the tool prefers the cabin camera
(smallest files) to minimize read time.

#### Pull options

| Option          | Description                                          |
|-----------------|------------------------------------------------------|
| `-d, --directory` | Path to the directory containing raw footage (required) |
| `-s, --sequence`  | Sequence number or range (e.g., `21842` or `21842-21860`) |
| `-t, --timestamp` | Timestamp prefix filter (e.g., `20260328_1202`)      |
| `--combine`       | Combine clips into single files per camera via ffmpeg |
| `--gps-only`      | Extract GPS track only, skip copying footage         |

At least one of `--sequence` or `--timestamp` is required.

### Generate a map overlay video

```bash
# Basic map video
vantool map --gpx track.gpx -o map.mov

# Satellite imagery at zoom 16 with a trailing breadcrumb
vantool map --gpx track.gpx --zoom 16 --trail recent -o map.mov

# Dark style, custom dot color, 30 fps
vantool map --gpx track.gpx --style dark --dot-color "#00ccff" --fps 30 -o map.mov
```

The output is ProRes 4444 with an alpha channel, making it easy to composite
over dashcam footage in any video editor.

#### Map options

| Option             | Default     | Description                                    |
|--------------------|-------------|------------------------------------------------|
| `--zoom`           | 14          | Map zoom level (1-19, higher = closer)         |
| `--style`          | satellite   | Tile style: `satellite`, `dark`, or `light`    |
| `--trail`          | none        | Trail mode: `none`, `recent`, `growing`, `full`|
| `--trail-duration` | 120         | Seconds of trail visible in `recent` mode      |
| `--size`           | 360         | Map viewport size in pixels                    |
| `--fps`            | 10          | Output frame rate                              |
| `--dot-color`      | #ff4444     | Position marker color (hex)                    |
| `--workers`        | CPU count   | Parallel tile-rendering workers                |
| `--frames-only`    | off         | Render frames without encoding video           |

## File naming convention

Raw dashcam files follow the pattern:

```
YYYYMMDD_HHMMSS_SEQNUM_N_[ABC].MP4
```

- **A** = front camera
- **B** = cabin camera
- **C** = rear camera

Each file contains 1 minute of 4K HEVC video at 30 fps.

## How GPS extraction works

Novatek dashcams embed GPS data as `$GNRMC` NMEA sentences inside `free` MP4
boxes -- not as a standard metadata track. Tools like `exiftool` and `ffprobe`
can't see it. This tool scans for the `freeGPS` 8-byte marker in the binary
stream and parses the NMEA data found at a fixed offset within each block.

Since ffmpeg discards this non-standard data when concatenating files, GPS
extraction always runs before any combining step.

## License

[MIT](LICENSE)

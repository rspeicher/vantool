# Dashcam

Tools for working with Novatek dashcam footage (3-camera: front/cabin/rear).

## File naming

Raw files: `YYYYMMDD_HHMMSS_SEQNUM_N_[ABC].MP4` — A=front, B=cabin, C=rear.
Each file is 1 minute of 4K HEVC video at 30fps.

## Commands

```bash
# Extract footage by sequence range into separate dirs per camera
dashcam pull -d /Volumes/DASHCAM -s 21842-21860

# Extract and combine into single files per camera
dashcam pull -d /Volumes/DASHCAM -s 21842-21860 --combine

# Filter by timestamp instead of sequence
dashcam pull -d /Volumes/DASHCAM -t 20260328_1202

# Generate a standalone map video from a GPX track (ProRes 4444 with alpha)
dashcam map --gpx track.gpx --zoom 16 --trail recent -o map.mov
```

## GPS data

`dashcam pull` automatically extracts a `track.gpx` during every pull. All
cameras embed identical GPS data; the script prefers cabin (smallest files),
then rear, then front. GPS data is lost when ffmpeg combines files, so
extraction happens first.

The raw GPS format is Novatek `freeGPS` — `$GNRMC` NMEA sentences stored in
`free` MP4 boxes within the media data (not as a track or standard metadata).
`exiftool` and `ffprobe` cannot see it; the script scans for the `freeGPS `
8-byte marker and parses the ASCII NMEA at offset 0x60 in each block.

## Dependencies

- Python >= 3.10 (via `uv`)
- ffmpeg (for `--combine` and map video encoding)

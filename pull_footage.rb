#!/usr/bin/env ruby

require "optparse"
require "fileutils"

NAME_MAP = {
  "A" => "front",
  "B" => "cabin",
  "C" => "rear"
}

def nmea_to_degrees(raw, direction)
  degrees = (raw / 100).to_i + (raw % 100) / 60.0
  %w[S W].include?(direction) ? -degrees : degrees
end

def parse_gnrmc(fields)
  t, d = fields[0], fields[8]

  {
    lat: nmea_to_degrees(fields[2].to_f, fields[3]),
    lon: nmea_to_degrees(fields[4].to_f, fields[5]),
    time: "20#{d[4, 2]}-#{d[2, 2]}-#{d[0, 2]}T#{t[0, 2]}:#{t[2, 2]}:#{t[4, 2]}Z",
    speed: fields[6].to_f * 0.514444
  }
end

def extract_gps_points(file)
  data = File.binread(file)
  points = []
  pos = 0

  while (pos = data.index("freeGPS ", pos))
    if (match = data[pos, 256].match(/\$GN?RMC,([^\r\n\0]*)/))
      fields = match[1].split(",")
      points << parse_gnrmc(fields) if fields.length >= 9 && fields[1] == "A"
    end
    pos += 8
  end

  points
end

def write_gpx(points, filename)
  File.open(filename, "w") do |f|
    f.puts '<?xml version="1.0" encoding="UTF-8"?>'
    f.puts '<gpx version="1.1" creator="pull_footage.rb" xmlns="http://www.topografix.com/GPX/1/1">'
    f.puts "  <trk><name>Dashcam Track</name><trkseg>"
    points.each do |pt|
      f.puts "    <trkpt lat=\"#{"%.6f" % pt[:lat]}\" lon=\"#{"%.6f" % pt[:lon]}\">"
      f.puts "      <time>#{pt[:time]}</time>"
      f.puts "      <speed>#{"%.2f" % pt[:speed]}</speed>"
      f.puts "    </trkpt>"
    end
    f.puts "  </trkseg></trk>"
    f.puts "</gpx>"
  end
end

def filter_by_timestamp(files, timestamp)
  files.select { |file| file.match?(timestamp) }
end

def filter_by_sequence(files, sequence)
  range = if sequence.include?("-")
    start_seq, end_seq = sequence.split("-").map(&:to_i)
    (start_seq..end_seq)
  else
    start_seq = sequence.to_i
    (start_seq..Float::INFINITY)
  end

  files.select do |file|
    if match = file.match(/\d{8}_\d{6}_(\d+)_\w_[ABC]\.MP4$/)
      seq_num = match[1].to_i
      seq_num >= range.begin && seq_num <= range.end
    else
      false
    end
  end
end

options = {}
parser = OptionParser.new do |opts|
  opts.banner = "Usage: pull_footage.rb -d DIRECTORY [-s SEQUENCE] [-t TIMESTAMP]"

  opts.on("-d", "--directory DIRECTORY", "Directory containing raw footage") do |directory|
    options[:directory] = directory
  end

  opts.on("-s", "--sequence SEQUENCE", "Sequence number, or range of sequence numbers to pull") do |sequence|
    options[:sequence] = sequence
  end

  opts.on("-t", "--timestamp TIMESTAMP", "Timestamp to pull") do |timestamp|
    options[:timestamp] = timestamp
  end

  opts.on("--combine", "Combine files for each camera using ffmpeg") do
    options[:combine] = true
  end

  opts.on("--gps-only", "Extract GPS track only, no footage copy/combine") do
    options[:gps_only] = true
  end
end

begin
  parser.parse!

  raise OptionParser::MissingArgument if options[:directory].nil?
  raise OptionParser::MissingArgument if options[:sequence].nil? && options[:timestamp].nil?

  files = Dir.glob("#{options[:directory]}/**/*.MP4")

  # Apply timestamp filter first if present
  files = filter_by_timestamp(files, options[:timestamp]) if options[:timestamp]

  # Apply sequence filter if present
  files = filter_by_sequence(files, options[:sequence]) if options[:sequence]

  files = files
    .group_by { |file| file.match(/_[ABC]\.MP4$/)[0] }
    .transform_keys { |key| NAME_MAP[key.to_s[1]] }
    .transform_values { |value| value.sort_by! { |f| File.basename(f) } }

  if files.empty?
    warn "No files found"
    exit 1
  end

  # Check if all cameras have the same number of files
  file_counts = files.transform_values(&:count)
  unless file_counts.values.uniq.length == 1
    warn "Warning: Cameras have different file counts:"
    file_counts.each do |camera, count|
      warn "  #{camera}: #{count} files"
    end

    exit 1
  end

  base_dir = options[:sequence] || options[:timestamp]

  # Extract GPS track from front camera files (all cameras share the same GPS)
  if files["front"]
    gps_points = files["front"].flat_map { |f| extract_gps_points(f) }
    unless gps_points.empty?
      gpx_path = options[:combine] ? "#{base_dir}-track.gpx" : File.join(base_dir, "track.gpx")
      FileUtils.mkdir_p(File.dirname(gpx_path))
      write_gpx(gps_points, gpx_path)
      warn "Extracted #{gps_points.length} GPS points to #{gpx_path}"
    end
  end

  unless options[:gps_only]
    if options[:combine]
      files.each do |camera, camera_files|
        File.write("#{camera}.txt", camera_files.map { |file| "file '#{file}'" }.join("\n"))
        `ffmpeg -f concat -safe 0 -i '#{camera}.txt' -c copy #{base_dir}-#{camera}.mp4` && File.delete("#{camera}.txt")
      end
    else
      FileUtils.mkdir_p(base_dir)
      files.each do |camera, camera_files|
        cam_dir = File.join(base_dir, camera)
        FileUtils.mkdir_p(cam_dir)
        camera_files.each do |file|
          FileUtils.cp(file, cam_dir)
        end
      end
    end
  end
rescue OptionParser::InvalidOption, OptionParser::MissingArgument
  puts parser
  exit 1
end

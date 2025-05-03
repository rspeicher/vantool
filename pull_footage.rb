#!/usr/bin/env ruby

require "optparse"
require "fileutils"

NAME_MAP = {
  "A" => "front",
  "B" => "cabin",
  "C" => "rear"
}

options = {}
parser = OptionParser.new do |opts|
  opts.banner = "Usage: pull_footage.rb -s SOURCE -t TIMESTAMP"

  opts.on("-s", "--source SOURCE", "Source to memory card") do |source|
    options[:source] = source
  end

  opts.on("-t", "--timestamp TIMESTAMP", "Timestamp to search for") do |timestamp|
    options[:timestamp] = timestamp
  end

  opts.on("--combine", "Combine files for each camera using ffmpeg") do
    options[:combine] = true
  end
end

begin
  parser.parse!

  raise OptionParser::MissingArgument if options[:source].nil? || options[:timestamp].nil?

  files = Dir.glob("#{options[:source]}/**/*.MP4")
    .select { |file| file.match?(options[:timestamp]) }
    .group_by { |file| file.match(/_[ABC]\.MP4$/)[0] }
    .transform_keys { |key| NAME_MAP[key.to_s[1]] }
    .each { |k, v| v.sort_by! { |f| File.basename(f) } }

  # Check if all cameras have the same number of files
  file_counts = files.transform_values(&:count)
  unless file_counts.values.uniq.length == 1
    warn "Warning: Cameras have different file counts:"
    file_counts.each do |camera, count|
      warn "  #{camera}: #{count} files"
    end

    exit 1
  end

  base_dir = options[:timestamp]
  if options[:combine]
    files.each do |camera, camera_files|
      File.write("#{camera}.txt", camera_files.map { |file| "file '#{file}'" }.join("\n"))
      `ffmpeg -f concat -safe 0 -i '#{camera}.txt' -c copy #{options[:timestamp]}-#{camera}.mp4` && File.delete("#{camera}.txt")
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
rescue OptionParser::InvalidOption, OptionParser::MissingArgument
  puts parser
  exit 1
end

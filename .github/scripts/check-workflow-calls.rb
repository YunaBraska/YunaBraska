# Verify the candidate calls as data. Never load code from the app checkout.
require "yaml"

app, shared, revision = ARGV
prefix = "YunaBraska/YunaBraska/.github/"
action = %r{\A#{Regexp.escape(prefix)}(actions/[\w./-]+)@#{Regexp.escape(revision)}\z}
workflow_call = %r{\A#{Regexp.escape(prefix)}workflows/([\w.-]+\.ya?ml)@#{Regexp.escape(revision)}\z}
actions = Dir.glob("actions/**/action.{yml,yaml}", base: File.dirname(shared)).map { |file| File.dirname(file) }
contracts = {}
Dir.glob(File.join(app, "*.{yml,yaml}")).sort.each do |path|
  next if File.symlink?(path)
  source = File.read(path)
  next unless source.include?(prefix)
  YAML.safe_load(source, aliases: true).fetch("jobs").each do |job, spec|
    spec.fetch("steps", []).each do |step|
      use = action.match(step["uses"].to_s)
      next if !use || actions.include?(use[1])
      abort "#{File.basename(path)}: #{job} -> missing #{use[1]} at #{revision}"
    end
    match = workflow_call.match(spec["uses"].to_s)
    next unless match
    name = match[1]
    contract = contracts[name] ||= begin
      workflow = YAML.safe_load(File.read(File.join(shared, name)), aliases: true)
      # Psych also reads an unquoted YAML 1.1 'on' as true.
      (workflow["on"] || workflow[true]).fetch("workflow_call") || {}
    end
    {"with" => "inputs", "secrets" => "secrets"}.each do |field, declarations|
      given = spec[field] || {}
      next if field == "secrets" && given == "inherit"
      allowed = contract[declarations] || {}
      unknown = given.keys - allowed.keys
      missing = allowed.select { |_, v| v["required"] && !v.key?("default") }.keys - given.keys
      abort "#{File.basename(path)}: #{job} -> #{name}: unknown #{field} #{unknown.join(', ')}" unless unknown.empty?
      abort "#{File.basename(path)}: #{job} -> #{name}: missing #{field} #{missing.join(', ')}" unless missing.empty?
    end
  end
end

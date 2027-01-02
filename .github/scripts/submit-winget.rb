# Run from the directory containing the Windows-tested manifests/ artifact.
require "base64"
require "digest"
require "json"
require "open3"

UPSTREAM = "microsoft/winget-pkgs"
FORK = "YunaBraska/winget-pkgs"

def api(path, body = nil)
  input = body ? ["--input", "-"] : []
  out, status = Open3.capture2("gh", "api", path, *input, stdin_data: body.to_json)
  raise "GitHub API failed: #{path}" unless status.success?
  JSON.parse(out)
end

def graphql(query, variables)
  result = api("graphql", query: query, variables: variables)
  raise result["errors"].to_s if result["errors"]
  result.fetch("data")
end

def submit(folder)
  name, version = folder.split("/").last(2)
  id = "NanoNative.#{name}"
  raise "Invalid package path" unless name.match?(/\A[A-Za-z0-9-]+\z/) && version.match?(/\A20\d\d\.\d{1,2}\.\d{1,2}\z/)
  branch = "bot/winget-#{name}-#{version}"
  puts "#{id} #{version}"
  state = graphql(<<~GRAPHQL, {branch: branch, path: "master:#{File.dirname(folder)}", search: "repo:#{UPSTREAM} is:pr is:open in:title \"#{id}\""})
    query($branch: String!, $path: String!, $search: String!) {
      upstream: repository(owner:"microsoft", name:"winget-pkgs") {
        base: object(expression:"master") { oid }
        versions: object(expression:$path) { ... on Tree { entries { name } } }
        previous: pullRequests(headRefName:$branch, first:1) {
          nodes { number url state isDraft headRefOid headRepository { nameWithOwner } }
        }
      }
      fork: repository(owner:"YunaBraska", name:"winget-pkgs") {
        branch: ref(qualifiedName:$branch) { target { oid } }
      }
      active: search(type:ISSUE, query:$search, first:1) { issueCount }
    }
  GRAPHQL
  upstream = state.fetch("upstream")
  versions = upstream.dig("versions", "entries") || []
  return puts("Already published") if versions.any? { |v| Gem::Version.new(v["name"]) >= Gem::Version.new(version) }
  pr = upstream.fetch("previous").fetch("nodes").first
  return puts(pr["url"]) if pr && (!pr["isDraft"] || pr["state"] != "OPEN")
  return puts("Another submission is pending") if state.fetch("active").fetch("issueCount") > (pr ? 1 : 0)
  files = ["", ".installer", ".locale.en-US"].map do |suffix|
    path = "#{folder}/#{id}#{suffix}.yaml"
    {path: path, contents: Base64.strict_encode64(File.binread(path))}
  end
  title = versions.empty? ? "New package: #{id} version #{version}" : "Update: #{id} to #{version}"
  return puts("Would submit: #{title}") unless ARGV == ["--submit"]
  head = state.fetch("fork").dig("branch", "target", "oid")
  base = upstream.fetch("base").fetch("oid")
  unless head
    api("repos/#{FORK}/git/refs", ref: "refs/heads/#{branch}", sha: base)
    head = base
  end
  if head == base
    result = graphql(<<~GRAPHQL, {input: {branch: {repositoryNameWithOwner: FORK, branchName: branch}, expectedHeadOid: base, message: {headline: title}, fileChanges: {additions: files}}})
      mutation($input: CreateCommitOnBranchInput!) { createCommitOnBranch(input:$input) { commit { oid } } }
    GRAPHQL
    head = result.fetch("createCommitOnBranch").fetch("commit").fetch("oid")
  end
  # A retry may find a branch or draft created before a network interruption.
  # Only advance our own exact three files. Never overwrite a maintainer's edits.
  expected = files.to_h do |file|
    data = Base64.strict_decode64(file[:contents])
    [file[:path], Digest::SHA1.hexdigest("blob #{data.bytesize}\0" + data)]
  end
  unless pr
    body = "Submit #{id} #{version} from the publisher's stable Windows release.\n\n" \
           "- [x] Checked for open submissions and included only this version.\n" \
           "- [x] Validated schema 1.28 and tested install and removal with WinGet on Windows."
    created = api("repos/#{UPSTREAM}/pulls", head: "YunaBraska:#{branch}", base: "master",
                  title: title, body: body, draft: true)
    raise "Expected a draft from our branch" unless created["draft"] && created.dig("head", "sha") == head
    pr = {"number" => created.fetch("number"), "url" => created.fetch("html_url"), "headRefOid" => head,
          "headRepository" => {"nameWithOwner" => created.dig("head", "repo", "full_name")}}
  end
  raise "Unexpected draft" unless pr["headRefOid"] == head && pr.dig("headRepository", "nameWithOwner") == FORK
  diff = api("repos/#{UPSTREAM}/pulls/#{pr.fetch('number')}/files")
  raise "Unexpected PR contents" unless diff.all? { |file| file["status"] == "added" } &&
    diff.to_h { |file| [file["filename"], file["sha"]] } == expected
  puts pr["url"]
  system("gh", "pr", "ready", pr["number"].to_s, "--repo", UPSTREAM, exception: true)
end

folders = Dir.glob("manifests/n/NanoNative/*/*").sort
abort "Missing package manifests" if folders.empty?
failed = folders.map do |folder|
  submit(folder)
  false
rescue StandardError => e
  warn "#{folder}: #{e.message}"
  true
end
exit 1 if failed.any?

# Java CI/CD

Reusable Java workflows use POSIX `sh`. External calls use a full commit SHA from the default branch after its PR is merged; an internal call uses `./.github/workflows/` at the same commit.

```mermaid
flowchart LR
  A[Build and test] --> B[Required native checks if enabled]
  B -->|stable| F[GitHub release]
  B -->|snapshot| D[Distribute packages]
  F --> D
  D --> C[Maven Central]
  D --> E[GitHub Packages]
  D --> H[Docker if enabled]
  F -.-> G[Tap updater]
```

Build resolves one version, writes it only to its workspace POM, and tests it. With `dry_run: true`, it resolves `next_snapshot`. It never reads `project.version` to decide a release. Date versions use UTC.

## External-process tests

- Let a server choose a random port unless the test is specifically proving a configured port.
- Never delete or replace a running server executable: its shutdown path needs that executable to stop the child process.
- A test suite must leave no process for the next repository in the same maintenance runner.

## Test downloads

Maven dependencies already use the Maven cache. For other public files, choose
one of the following options. Keep credentials and private files out of both.

**Your tests download files.** Have them look in `.cache/test-downloads` under
the project root before downloading. Set one input on the common build or
release call. Omit it to keep the current behavior.

```yaml
jobs:
  build:
    uses: YunaBraska/YunaBraska/.github/workflows/wc_java_build_common.yml@<FULL_COMMIT_SHA>
    with:
      download_cache_key: test-tools-v3
```

The build restores that directory before Maven verification. On a miss, a
successful job can save it if the runner permits cache writes. The key changes on a new UTC day, runner OS or
architecture, or upstream version. Change the input when the test files change
within a day. There is no fallback to yesterday's files. An offline run needs a
hit for today's key. The cache service controls when old entries are deleted.

**A step needs one public file.** Use the [download action](.github/actions/cache-download/action.yml)
in a job you control. For example, fetch a license at a fixed revision.

```yaml
- id: license
  uses: YunaBraska/YunaBraska/.github/actions/cache-download@<FULL_COMMIT_SHA>
  with:
    url: https://raw.githubusercontent.com/actions/cache/55cc8345863c7cc4c66a329aec7e433d2d1c52a9/LICENSE
    sha256: 7d070f6b64d9bcc530fe99cc21eaaa4b3c364e0b2d367d7735671fa202a03b32
- run: grep -F 'MIT License' "$FILE"
  env:
    FILE: ${{ steps.license.outputs.path }}
```

Run this step after checkout. The action uses Bash, curl, shasum and
actions/cache. It stores files under `.cache/verified-downloads`. It checks the SHA-256
even on a cache hit. Update the URL and trusted checksum together for a new
release. A moving URL alone does not detect updates. A checksum mismatch
stops the step before it returns a file.

## POM migration baseline

- Use `<version>1.0.0</version>` and define `project.build.outputTimestamp`.
- Keep version properties in one block, grouped as project, test, and build.
- Set `maven-jar-plugin` `outputTimestamp` from that property; the build replaces it with the commit timestamp.
- Use `maven-compiler-plugin` `<release>`, not `<source>` / `<target>`.
- Attach source and Javadoc jars in the normal build.
- Keep profile `central` for GPG and `central-publishing-maven-plugin` `0.12.0`, with `autoPublish` and `waitUntil` set to `validated`. Maven succeeds after Central has accepted and validated the deployment, then Central publishes it asynchronously. The shared publisher does not add a second status poll or upload.

## Migration

1. Create one CI-only PR from the POM baseline and the four standard workflows: pull request, snapshot, release, and maintenance.
2. Add Central and GitHub Packages. Add Homebrew, native, or Docker only when needed. Keep every provider call on the same full commit SHA.
3. Run the PR build, squash merge it, and verify the real snapshot jobs in Central and GitHub Packages. Native projects also verify their one-day matrix artifacts.
4. Dispatch one forced stable release only when a new UTC date version is available. Verify Central, Packages, tag, GitHub Release, JAR, sources, Javadocs, and every enabled native asset or image.

Replace `<FULL_COMMIT_SHA>` below with one full immutable commit SHA from `YunaBraska/YunaBraska`.

## Full GitHub + Maven release

Use one job in `release.yml`. Keep the existing manual switches and weekly opt-in.
Only enable `native` for projects that produce native binaries. For Docker projects,
pass `docker: ${{ inputs.docker }}` and use the same value for `stable_release`
so deselecting a publisher cannot create a partial stable release.

```yml
# yuna-release: true
on:
  workflow_dispatch:
    inputs:
      maven_central: {type: boolean, default: true}
      github_packages: {type: boolean, default: true}
      force: {type: boolean, default: false}

permissions: {}
jobs:
  delivery:
    permissions: {actions: read, contents: write, deployments: write, packages: write}
    uses: YunaBraska/YunaBraska/.github/workflows/wc_java_delivery.yml@<FULL_COMMIT_SHA>
    with:
      stable_release: true
      force: ${{ inputs.force }}
      maven_central: ${{ inputs.maven_central }}
      github_packages: ${{ inputs.github_packages }}
    secrets:
      CENTRAL_USER: ${{ secrets.CENTRAL_USER }}
      CENTRAL_PASS: ${{ secrets.CENTRAL_PASS }}
      GPG_SIGNING_KEY: ${{ secrets.GPG_SIGNING_KEY }}
      GPG_PASSPHRASE: ${{ secrets.GPG_PASSPHRASE }}
```

On the default branch, GitHub gets the verified JARs and native assets before
the registries run independently. A failed registry still makes the run red.
Check the version in the affected registry before using **Re-run failed jobs**
on that run. Do not start a second release or republish accepted coordinates.
The stable build inputs are retained for 14 days. Maven publishers restore
the workspace and still run the Maven deploy lifecycle with tests skipped.
Docker consumes the verified Linux binaries directly.

Snapshot callers use `wc_java_release.yml` without `stable_release` followed by
`wc_java_publish.yml` only for a successful default-branch `-SNAPSHOT` build.
Neither job can write Git contents. Only the Central publisher receives signing secrets.

## Homebrew tap

The tap updater watches public stable GitHub releases; release repositories and
the tap need no Homebrew token. A Cask or formula declares one source and one or
more assets:

```rb
# yuna-release: YunaBraska/my-tool
# yuna-release-asset: my-tool-macos-arm64-{version}.native
url "..."
sha256 "..."
```

The formula's `on_macos`, `on_linux`, and CPU conditions define supported targets.
The updater downloads each declared asset, updates its version, URL, and SHA-256,
then opens one `bot/maintenance-homebrew` PR. See [automation ownership](AUTOMATION.md).

## Version resolution

| Source / Semver strategy | Version |
| --- | --- |
| no `upstream_repository` | UTC release date: `YYYY.M.D` |
| newer upstream release | Exact upstream version |
Common build uses the UTC date for a normal release, the exact upstream release when declared, and `next_snapshot` only for a dry run or when that date has already been released. The SemVer fallback is `0.0.1`.

The shared Java publishers declare their exact Maven credential origins through `actions/setup-java`: `https://central.sonatype.com` for Central and `https://maven.pkg.github.com` for GitHub Packages. Maven 3.10 then never sends either credential to another host. The Central publisher uses each project's Maven Wrapper. `central-publishing-maven-plugin` 0.12.0 removes Maven 3.10 local metadata from the upload bundle.

A date that is not newer than the latest canonical `YYYY.M.D` tag resolves `next_snapshot`; legacy timestamp tags do not participate in date versioning. An upstream repository is read directly from its latest stable GitHub release. Its optional `v` prefix is removed before comparison, tagging, and build resolution. NATS declares only `upstream_repository` and uses that stable version exactly. Its snapshot runs derive `next_snapshot` from the upstream/latest local SemVer base.

Disabling a required publisher selects a snapshot for the remaining targets.
Only the default branch publishes. Force cannot replace an existing version.
A successful Central deployment does not mean that indexing has finished.

## Snapshot contract

Every repository follows one boundary: a snapshot is a build and package channel, never a public release channel. It has no Git tag, GitHub release, Homebrew update or public store release. Java's shared workflow defaults to a snapshot. Only `release.yml` can request a stable version. Java snapshots deploy their stable `*-SNAPSHOT` coordinate to Maven Central's snapshot endpoint and GitHub Packages; Maven metadata advances to the latest snapshot. Swift and .NET snapshots have no shared package registry, so they retain their build or native archives as one-day Actions artifacts. The [weekly release dispatcher](AUTOMATION.md#audit-boundary) checks for release-relevant changes after maintenance. Manual releases remain available.

A GitHub version with a hyphen is a pre-release.

Weekly release discovery requires exactly one `# yuna-release: true` marker and a `workflow_dispatch` trigger with defaults. The [shared product comparison](AUTOMATION.md#stable-release-inputs) checks production changes before publication. Upstream versions must also be unpublished. Maintenance merges `dependabot/*` and `bot/maintenance-*` PRs on Monday morning only after the exact pull-request commit has one successful completed `build-pr.yml` run. A third-party status such as Snyk never substitutes for that build. When the build is missing, maintenance starts it if that commit supports `workflow_dispatch`, then leaves the pull request open for the next run. The `BOT_TOKEN` account must be a branch-protection bypass actor. Maintenance uses that bypass only for these tested automation branches, never for user branches. A blocked or conflicted pull request also remains open without failing organization-wide maintenance. Release dispatch checks release inputs on Monday evening.

Upstream maintenance is repository-owned and calls `wc_java_update_upstream.yml`. Its optional `upstream_property` makes the latest stable upstream `v?X.Y.Z` release the named Maven property. It runs `mvn test` before opening one tested `bot/maintenance-upstream` PR, so generated sources—including Spring configuration metadata and upstream enums—are committed with the dependency update. A repository may set `maintenance_test_property` to one validated `name=value` Java property when a generator must run only in maintenance. Normal PR, snapshot, and release builds must never modify tracked sources. Dependabot must ignore a dependency managed by this workflow; it continues to manage every other Maven and GitHub Actions dependency.

Tests that query an external service must set finite connect and read timeouts. A stalled upstream then fails the maintenance build instead of occupying a runner indefinitely.

```yml
  upstream:
    permissions:
      actions: write
      contents: write
      packages: read
      pull-requests: write
    uses: YunaBraska/YunaBraska/.github/workflows/wc_java_update_upstream.yml@<FULL_COMMIT_SHA>
    with:
      upstream_repository: owner/project
      upstream_property: project.version # omit when tests discover the upstream
      maintenance_test_property: source.generator.update=true # optional, maintenance only
      dry_run: ${{ github.event_name == 'workflow_dispatch' && inputs.dry_run || false }}
```

## Maven Wrapper

Dependabot does not support Maven Wrapper files. The workflow below is a legacy caller-owned writer. Do not add it to another repository: it is the remaining maintenance centralisation migration described in [automation ownership](AUTOMATION.md). It reuses an existing maintenance branch without force-pushing and explicitly dispatches its normal pull-request build.

```yml
name: 🛠️ CI · Maintenance

on:
  schedule:
    - cron: '0 6 * * 0'
  workflow_dispatch:
    inputs:
      dry_run:
        description: Dry run.
        required: true
        default: true
        type: boolean

permissions: {}

jobs:
  maven_wrapper:
    permissions:
      actions: write
      contents: write
      pull-requests: write
    uses: YunaBraska/YunaBraska/.github/workflows/wc_java_update_maven_wrapper.yml@<FULL_COMMIT_SHA>
    with:
      dry_run: ${{ github.event_name == 'workflow_dispatch' && inputs.dry_run || false }}
```

## Building blocks

| Workflow | Purpose |
| --- | --- |
| `wc_java_build_common.yml` | Resolve, build, test, and optionally upload `build-workspace`; always checks out submodules, reads GitHub Packages, and supports Playwright. |
| `wc_java_delivery.yml` | Order the verified build, GitHub release and package distribution. |
| `wc_java_publish.yml` | Send packages to the selected registries independently. |
| `wc_java_release.yml` | Resolve the version and run required builds. Outputs `commit_sha`, `dry_run`, and `version`. |
| `wc_java_publish_central.yml` | Deploy the build workspace to Maven Central. |
| `wc_java_publish_github_packages.yml` | Deploy the build workspace to GitHub Packages. |
| `wc_java_create_github_release.yml` | Create/update a GitHub release and upload build plus `release-assets-*` assets. |
| `wc_java_build_native.yml` | Build five native assets on their target architecture; no QEMU. |
| `wc_java_publish_docker.yml` | Publish a multi-platform GHCR image from the Linux native assets; no native recompilation. |
| `wc_java_update_maven_wrapper.yml` | Update Maven Wrapper and open a maintenance PR. |

## Native

Native projects add `native` after the resolved Java build. Maven Central and GitHub Packages wait for it, so a native failure stops every publisher before publication. The native workflow always uses Maven profile `native` and `Dockerfile_Native`, then uploads each matrix file as `release-assets-*`. Snapshots keep those assets for one day; stable releases attach them to the GitHub release.

### Runner matrix

| Asset | Runner | Build route | Decision |
| --- | --- | --- | --- |
| Linux AMD64 | `ubuntu-24.04` | `Dockerfile_Native` | Standard Linux target. |
| Linux ARM64 | `ubuntu-24.04-arm` | `Dockerfile_Native` | Native ARM runner; avoids QEMU. |
| macOS Intel | `macos-15-intel` | Maven `-Pnative` | Supports Intel Macs. |
| macOS Apple Silicon | `macos-latest` | Maven `-Pnative` | Supports Apple Silicon Macs. |
| Windows x64 | `windows-latest` | Maven `-Pnative` + runner MSVC | `vswhere` discovers the hosted Visual Studio toolchain; no setup action. |

The matrix has `fail-fast: false` so every platform reports its result. Linux still uses Buildx to run its project Dockerfile, but the target runner matches the image architecture and the workflow does not configure QEMU. Windows ARM64 is not enabled: its hosted runner remains preview and no current release needs that extra artifact.

Shared workflows pin their Linux jobs to `ubuntu-24.04`, not `ubuntu-latest`. A hosted-image change must be an intentional, tested migration in the reusable workflow before it reaches every consumer.

Any workflow can add release files by uploading a `release-assets-*` artifact. A repository can also commit static files in `release-assets/`; the build workspace carries them to the GitHub release. No release input is needed.

```yml
with:
  name: release-assets-my-files
  path: release-assets/*
```

## Docker

Docker projects request native qualification and Docker distribution. `wc_java_publish_docker.yml` downloads exactly one Linux AMD64 and one Linux ARM64 asset from the current run, creates a minimal architecture-selected image, and pushes `ghcr.io/<owner>/<repository>:<version>`. It does not check out source, run `Dockerfile_Native`, compile a native image, or configure QEMU. Buildx only assembles the two-image manifest from the already-built binaries.

This keeps Docker consistent with the GitHub release assets, removes the duplicate ARM64 compilation, and makes Docker publish independent of the Maven publishers after the GitHub release or a successful snapshot build. Versions with a hyphen—including snapshots—never move `latest`; a stable version also updates `latest`.

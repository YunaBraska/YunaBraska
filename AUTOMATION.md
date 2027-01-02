# Automation ownership

`YunaBraska/YunaBraska` owns organisation-wide scheduling. `BOT_TOKEN` merges
the green maintenance pull requests it discovers in other repositories; each
repository owns its own narrow writer. Most operations use its scoped `GITHUB_TOKEN`.

```mermaid
flowchart LR
  N[Repository Node maintenance] -->|GITHUB_TOKEN| R[bot/maintenance-node PR]
  N -->|dispatch exact branch| V[Repository CI]
  U[Repository upstream maintenance] -->|GITHUB_TOKEN| UPR[bot/maintenance-upstream PR]
  U -->|Maven test then dispatch exact branch| V
  V -->|green| M[Central weekly merge]
  T[Homebrew tap updater] -->|GITHUB_TOKEN| P[Homebrew PR]
  T -->|exact commit| H[Tap CI]
  H -->|green| TM[Tap merge]
  C[YunaBraska/YunaBraska] -->|BOT_TOKEN| M
  C -->|BOT_TOKEN| D[Release dispatch]
  D --> L[Repository release and publish]
```

| Work | Runs in | Writer | Reason |
| --- | --- | --- | --- |
| Update Node dependencies | Source repository | Its scoped `GITHUB_TOKEN` | It rebuilds and tests that repository's `dist`, opens or recovers `bot/maintenance-node`, then dispatches its exact branch to `build-pr.yml`. |
| Update shared workflow references | `YunaBraska/YunaBraska` | `BOT_TOKEN` | One `bot/maintenance-workflow-pins-*` PR per repository triggers the normal PR build. |
| Sync an upstream Maven property or generated source | Source repository | Its scoped `GITHUB_TOKEN` | The shared upstream workflow reads a stable upstream release when a Maven property is configured, then always runs `mvn test` before it opens or safely recovers `bot/maintenance-upstream`. |
| Merge green Dependabot and maintenance PRs | `YunaBraska/YunaBraska` | `BOT_TOKEN` | One authority across the organisation. |
| Dispatch releases | `YunaBraska/YunaBraska` | `BOT_TOKEN` | Discovery and scheduling are central. |
| Create tags, GitHub releases, packages, and Central coordinates | Source repository | Its scoped `GITHUB_TOKEN` | The release owns its own artifacts. |
| Submit an existing Windows release asset to Chocolatey | Source repository | Its scoped `CHOCOLATEY_API_KEY` | The reusable publisher verifies the release checksum and performs a real local install before it pushes a package. |
| Publish a tested app release | App repository | [GitHub App in the main-only release environment](GITHUB_RELEASES.md#app-publication) | One temporary token for the current repository. |
| Update Homebrew casks and formulae | `YunaBraska/homebrew-tap` | Its `GITHUB_TOKEN` | The updater and tap are the same repository. |
| Update Scoop manifests | `YunaBraska/YunaBraska` | `BOT_TOKEN` | The bucket runs its normal Windows PR check without the cross-repository credential. |
| Submit WinGet manifests | `YunaBraska/YunaBraska` | `BOT_TOKEN` | Only the scheduled main workflow can open a Microsoft PR from the publisher's fork after native install tests. |
| Validate a maintenance PR | Source repository | Its `GITHUB_TOKEN` | The updater dispatches its existing PR-build workflow for the exact commit. |

Node and Maven Wrapper share [one maintenance action](.github/actions/maintenance-pr/action.yml). It reuses open PRs and dispatches `build-pr.yml` on their exact branch because PRs created with `GITHUB_TOKEN` may not start checks. Only this dispatch requires `actions: write`. Central maintenance checks the exact commit before merging. Dependabot and human PRs still use ordinary PR checks.

## Draft pull requests

Drafts run `wc_draft.yml` on Linux. It parses the workflow files without running
project code or using publishing credentials. This check is not a build result.
The caller listens for `ready_for_review` even when the commit did not change.
It gates the entire build call, not the required jobs inside it. Ready PRs use the
normal path filters and cancel superseded PR runs. Manual builds stay available.
Weekly maintenance updates pins without rewriting triggers. Archived repositories are excluded.

## Shared workflow references

Dependabot groups central GitHub Actions updates on Sundays. Weekly maintenance
refreshes a repository's full commit pins together only when a referenced workflow,
nested workflow, shared action or runtime helper changed. Missing history triggers
a refresh. Repositories without `build-pr.yml` are skipped.
For new and existing app PRs, it checks the default branch's protection before pushing
or merging. Only the GitHub Actions `CI` check should be required. A manual run
reports `Verification` and cannot substitute for a PR build.

Existing pin PRs incorporate the latest default branch first. Only pin conflicts
are resolved automatically. Missing shared actions, incompatible workflow inputs
or incompatible secret names block the push. Merge new shared actions first.
The normal PR trigger runs once. Only the checked head can merge, without overrides.
Use `workflow_refs_only` to skip merges.

For shared Apple jobs, weekly maintenance compares [Apple releases](https://developer.apple.com/news/releases/rss/)
with [GitHub runner images](https://github.com/actions/runner-images). A new `xcode-N` label
needs a matching stable build on that image. A dry run shows the proposed diff.
Otherwise maintenance opens a draft for review. The automatic merge queue ignores it.
Missing evidence keeps the current runner. The Intel build stays separate.

Java releases have one versioning contract. Normal projects use the UTC date and
NATS uses its declared upstream release. The shared Java workflow defaults to a
snapshot. Only the standard `release.yml` requests stable delivery. Java callers
use [the shared delivery workflow](JAVA_CI_CD.md#full-github--maven-release).
Pin updates validate workflow inputs instead of rewriting permissions or release policy.

The weekly release must find exactly one marked workflow. If a listed workflow
cannot be read, that repository is skipped rather than guessing which one to run.

App changes merged to main produce snapshot builds. Java snapshots publish only the reusable `*-SNAPSHOT` coordinate to Maven Central's snapshot endpoint and GitHub Packages. Native snapshots remain one-day Actions artifacts. After a successful snapshot, configured Apple apps send a separate signed build to internal TestFlight. This does not submit the app for public review. Tags, GitHub releases, Homebrew updates and Sparkle feeds are reserved for stable releases.

## Product pages

Ready app PRs always report `CI`. A site-only change builds the Pages preview without
compiling the app. A mixed change requires both checks. After merge, site-only
changes deploy Pages without a snapshot or TestFlight upload.

The [product catalog](.github/product-pages/_data/product_catalog.yml) supplies
each site's platform labels and **More apps** menu. Describe what a person can
do with the product. List operating systems separately from an optional CLI
label (for example, `CLI host`). Both appear as icons with accessible names and
hover text. A project status such as `Personal project`
is visible text, not a disabled link. The menu sorts by name and omits the
current product. Pages stages the data, templates and assets from its pinned
workflow revision. Update the product sites’ pins together when these change.

## Stable release inputs

The Monday dispatcher and the release workflows use [one comparison](.github/actions/app-version/changes.py).
Compare the last published GitHub release (excluding drafts and prereleases) to the target commit, not the last push.
Renames include the old path. A reverted change does not count. Missing history stops the check.
The first release and explicit manual `force` do not need a product diff. Branch, version and publication checks still apply.

- Count sources, runtime resources, packaged notices, delivery inputs and production dependencies.
  This includes bundled files under `docs/third-party/` and the OAuth configuration used by packaging.
- Skip standalone docs, CI, tests, wrappers, local formatting and development tools.
  Maven test dependencies and npm dev dependencies alone do not count. A changed bundled `dist` still does.
- This is an input check, not a byte comparison. Changes inside mixed build or source files can still qualify.
  When introducing a new product input, verify it in the shared release tests. Never add a caller-specific filter.

PR checks and snapshots have separate triggers. Preview with **Weekly Releases** and `dry_run`.
The matrix spreads repositories across at most four runners. A bad comparison fails
its batch after the other repositories have been checked. Never retry the entire
batch after a partial dispatch. Preview the affected product first.

## Homebrew updates

To publish a single product through the same pipeline, run
[Weekly Releases](https://github.com/YunaBraska/YunaBraska/actions/workflows/weekly-releases.yml)
on main with the exact repository name, for example `podlord`. Preview first,
then turn off `dry_run` to dispatch. The literal `*` selects the whole batch.

The tap checks stable packages at 11:47, 14:47 and 17:47 UTC on Mondays
and at 20:37 UTC daily. No runner waits for a product build.

The tap is the only writer. Its scoped token creates a content-addressed update
branch and a PR. The updater calls the normal formula CI read-only on the exact
commit and merges its own PR only on success and an unchanged base and head.
It never imports the central bot credential or waits for Monday maintenance.

## Scoop updates

Monday distribution reconciles the dispatched Windows
products with their existing `scoop-bucket` manifests. Only a newer date from
the release publisher and the declared ZIP with a GitHub SHA-256 are eligible.
An unchanged package needs no PR. The central bot merges a manifest update only
after the bucket's Windows installation, version and removal test passes on that
revision. GitHub runs the bucket workflow directly without the central bot token
or a polling runner. Both base and head must still match. Microsoft Store
review and Scoop do not wait for each other's approval.

## WinGet manifests

After the Scoop install test, [WinGet](.github/workflows/wc_winget.yml) uses
the same bucket revision and verifies each product's privacy URL. A Windows
runner validates, installs and removes the resulting `winget-manifests`
artifact without publishing credentials. Pull requests stop here.

On scheduled main runs, the [publisher](.github/scripts/submit-winget.rb)
rechecks the latest release and checksum. It needs permission to write branches
in `YunaBraska/winget-pkgs` and open PRs against `microsoft/winget-pkgs`.
It opens one draft per package version and requests review only after comparing
all three files with the tested artifact. Existing submissions are not replaced.
Rerun the failed job to resume an unchanged draft. For a read-only preview,
download the artifact into `manifests/` and run `ruby .github/scripts/submit-winget.rb`.

Only add `winget: Publisher.Product` to the product catalog after the package
appears in `winget show --id Publisher.Product --exact --source winget`.
The Microsoft Store link and its `msstore` command are independent.

## Microsoft Store updates

The first scheduled dispatch records Windows run IDs and previous tags for two days.
[Monday distribution](.github/workflows/weekly-distribution.yml) checks today's
records at 11:47, 14:47, 17:47 and 20:47 UTC. Pending releases wait for the next slot.
If a prerequisite blocked publication, distribution warns and skips that run.
Failure of the publication job itself still fails the check.
Only a new tag on the original commit with successful publication and installed MSIX
jobs can trigger [Store submission](GITHUB_RELEASES.md#send-an-existing-release-to-a-store).
The checked package gets a two-day receipt keyed by product and artifact ID before
contacting Partner Center. Later checks skip that package regardless of run titles.
Manual release dispatches, cancellations and reruns do not authorize a submission.
After a missed slot or a failed submission check Partner Center and the Store
workflow before retrying manually.

## Homebrew asset contract

Each Cask or formula declares the release and every downloaded asset:

```rb
# yuna-release: YunaBraska/example
# yuna-release-asset: Example-{version}.zip
```

The tap updater downloads each changed release asset, verifies the SHA-256 it writes, runs
`brew style`, and changes nothing when all declarations already match the latest
stable release. The Cask or formula itself selects operating systems and CPU
architectures with Homebrew's normal conditions.

## Audit boundary

Central release discovery and weekly merging follow this model. Upstream,
Homebrew, Maven Wrapper, and Node dependency maintenance intentionally
open their own narrow pull requests with `GITHUB_TOKEN`; their repositories must
enable **Allow GitHub Actions to create and approve pull requests**. Node
maintenance runs at 06:00 UTC Sunday, central maintenance starts at 04:23 UTC
Monday and release discovery at 10:17 UTC. The 16:17 UTC backup checks whether
the weekly dispatch step already ran, including partial dispatches. A failed
individual release needs its own retry. Scheduled GitHub jobs may start late. When a repository
follows the weekly Dependabot schedule, its `.github/dependabot.yml` sets Sunday
00:00 UTC so checks can finish before Monday's merge pass. A repository's own
configuration is authoritative.

Every scheduled workflow supports a manual dry run. A dry run may read, build,
test, style, and print its intended mutation; it never creates a branch, pull
request, tag, release, deployment, or package.

Upstream maintenance does not pass its writer token to Maven or project tests.
Maven resolves private packages through the scoped GitHub Packages server;
tests querying public GitHub APIs remain anonymous.

## Branch and release gates

Protect `main` against direct pushes, deletion and history rewrites. Require
an up-to-date pull request before merging.

Apps using [app-check](.github/actions/app-check/check.py) require only `CI`
from GitHub Actions. It verifies the jobs selected for the change. Requiring
individual platform jobs would block site-only changes that skip those jobs.
For other repositories, keep required checks in sync with the production matrix.

Release only a checked commit from `main`. Delete a failed or cancelled run
only after a successful replacement has produced the same intended result.

## Pull request review

Each maintained repository calls the shared pull-request-review workflow when a
same-repository pull request to `main` becomes ready for review. It requests
one Codex review for that exact head commit. The workflow neither checks out
nor executes pull-request code, and later pushes do not create another review.
See [pull request review](PR_REVIEW.md) for the caller and deliberate re-review
path.

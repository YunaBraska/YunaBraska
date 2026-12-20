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
| Update shared workflow references | `YunaBraska/YunaBraska` | `BOT_TOKEN` | It opens one `bot/maintenance-workflow-pins-*` PR per repository, dispatches its normal PR build, and leaves the central weekly merge gate unchanged. |
| Sync an upstream Maven property or generated source | Source repository | Its scoped `GITHUB_TOKEN` | The shared upstream workflow reads a stable upstream release when a Maven property is configured, then always runs `mvn test` before it opens or safely recovers `bot/maintenance-upstream`. |
| Merge green Dependabot and maintenance PRs | `YunaBraska/YunaBraska` | `BOT_TOKEN` | One authority across the organisation. |
| Dispatch releases | `YunaBraska/YunaBraska` | `BOT_TOKEN` | Discovery and scheduling are central. |
| Create tags, GitHub releases, packages, and Central coordinates | Source repository | Its scoped `GITHUB_TOKEN` | The release owns its own artifacts. |
| Submit an existing Windows release asset to Chocolatey | Source repository | Its scoped `CHOCOLATEY_API_KEY` | The reusable publisher verifies the release checksum and performs a real local install before it pushes a package. |
| Publish a Swift release whose workflow files differ from current `main` | Source repository | Its existing `RELEASE_TOKEN` | GitHub requires workflow-write authorization for the tested historical commit. See [Swift publisher authentication](SWIFT_CI_CD.md). |
| Update Homebrew casks and formulae | `YunaBraska/homebrew-tap` | Its `GITHUB_TOKEN` | The updater and tap are the same repository. |
| Validate a maintenance PR | Source repository | Its `GITHUB_TOKEN` | The updater dispatches its existing PR-build workflow for the exact commit. |

Node maintenance follows the same explicit-check pattern as Maven Wrapper: GitHub may suppress the automatic pull-request event created by `GITHUB_TOKEN`, so it dispatches the repository's existing `🧪 CI · Pull Request` for the exact maintenance branch. These maintenance jobs grant `actions: write` only for that dispatch; they never start a release or publish artifacts. Central weekly maintenance recognizes a successful dispatched `build-pr.yml` run for the exact `bot/maintenance-*` commit as its green check; ordinary PR checks remain the gate for Dependabot and human PRs.

## Draft pull requests

Drafts run `wc_draft.yml` on Linux. It parses the workflow files without running
project code or using publishing credentials. This check is not a build result.
The caller listens for `ready_for_review` even when the commit did not change.
It gates the entire build call, not the required jobs inside it. Ready PRs use the
normal path filters and cancel superseded PR runs. Manual builds stay available.
Weekly pin PRs migrate the original Java and Node callers once. Custom callers
keep their own triggers. Archived repositories are excluded.

## Shared workflow references

Shared workflow references are immutable full commit IDs. Weekly maintenance updates
them through the same tested maintenance-PR path instead of using a mutable branch
reference. A repository without `build-pr.yml` is deliberately left untouched until
it has the standard PR build. This keeps every workflow update reviewable and
prevents a central change from bypassing the repository's own checks. An open
workflow-reference PR first incorporates the app's current default branch. If
only the old pins conflict, the app's current workflow is kept and repinned.
A conflict involving product changes stays open for manual resolution. Before
pushing, maintenance checks the actual app inputs and explicit secret names
against the candidate reusable workflows. An incompatible update stays local. Updates
use a normal push. The merge gate uses the latest PR-build result for that
exact head and respects the app's branch rules without an administrator override.

For shared Apple jobs, weekly maintenance compares [Apple releases](https://developer.apple.com/news/releases/rss/)
with [GitHub runner images](https://github.com/actions/runner-images). A new `xcode-N` label
needs a matching stable build on that image. A dry run shows the proposed diff.
Otherwise maintenance opens a draft for review. The automatic merge queue ignores it.
Missing evidence keeps the current runner. The Intel build stays separate.

Java releases have one versioning contract. Normal projects use the UTC date and
NATS uses its declared upstream release. The shared Java workflow defaults to a
snapshot. Only the standard `release.yml` passes `stable_release: true`. The
synchronization removes the obsolete `semver_strategy: snapshot` caller setting,
so an old workflow cannot preserve a conflicting version rule.

The organization-level pin synchronizer pushes with `BOT_TOKEN`, so GitHub's
normal pull-request event starts `build-pr.yml`; it never starts a duplicate
manual run. A manual dispatch is reserved for an existing pull request with no
build, or a maintenance writer that uses `GITHUB_TOKEN`. It targets the
maintenance branch itself, uses `github.sha` outside a pull-request event, and
has no custom inputs.

Manual maintenance can set `workflow_refs_only` to update those references
without merging unrelated maintenance pull requests. Scheduled maintenance always
runs both phases.

App changes merged to main produce snapshot builds. Java snapshots publish only the reusable `*-SNAPSHOT` coordinate to Maven Central's snapshot endpoint and GitHub Packages. Native snapshots remain one-day Actions artifacts. After a successful snapshot, configured Apple apps send a separate signed build to internal TestFlight. This does not submit the app for public review. Tags, GitHub releases, Homebrew updates and Sparkle feeds are reserved for stable releases.

## Product pages

Each product's `product-pages.yml` defines its product-page inputs. Every
automatic code, test, package, PR-build, and snapshot caller ignores exactly
that same path set. The Pages workflow alone validates those changes and deploys
them after a merge. A pull request that changes source and product-page inputs
runs both workflows. This keeps page editing fast without reducing code or
package validation.

The [product catalog](.github/product-pages/_data/product_catalog.yml) supplies
each site's platform labels and **More apps** menu. Describe what a person can
do with the product. List operating systems separately from an optional CLI
label (for example, `CLI host`). Both appear as icons with accessible names and
hover text. A project status such as `Personal project`
is visible text, not a disabled link. The menu sorts by name and omits the
current product. Pages stages the data, templates and assets from its pinned
workflow revision. Update the product sites’ pins together when these change.

## Homebrew updates

To publish a single product through the same pipeline, run
[Weekly Releases](https://github.com/YunaBraska/YunaBraska/actions/workflows/weekly-releases.yml)
on main with the exact repository name, for example `podlord`. Preview first,
then turn off `dry_run` to dispatch. The literal `*` selects the whole batch.

One Linux job watches dispatched releases once per minute. For products listed
in the tap, it starts the tap updater as soon as new stable releases appear.
The tap also reconciles direct releases and missed notifications at 20:37 UTC.

The tap is the only writer. Its scoped token creates a content-addressed update
branch and a PR. The updater calls the normal formula CI read-only on the exact
commit and merges its own PR only on success and an unchanged base and head.
It never imports the central bot credential or waits for Monday maintenance.

## Microsoft Store updates

On the first attempt of a scheduled Monday run, PodLord and SquadSpeak also
trigger [Microsoft Store submission](GITHUB_RELEASES.md#send-an-existing-release-to-a-store).
The dispatcher waits for the full release to succeed, including the MSIX build,
and matches the new tag to the run's commit. The separate Store run reports the
submission result. A manual dispatch or rerun never automatically submits.
If the four-hour watch expires, the build continues. Check Partner Center and
the Store run before submitting a missed update manually.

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

Every maintained product repository must protect `main` with a repository
ruleset:

- Pull requests are required. Direct pushes, branch deletion, and history
  rewrites are blocked.
- All jobs in that repository's production build matrix are required before a
  pull request may merge. The required names come from the workflow run, not a
  guessed generic list.
- A release workflow runs only from the merged `main` commit. It starts after
  the required checks succeed. A cancelled or failed release run is deleted
  only after a green replacement has produced the same intended result.

The exact job matrix differs between Java, Node, and native products. The
policy does not: each repository must require every job that produces or
validates its shipping artifacts. When a workflow adds, removes, or renames a
production job, update that repository's ruleset in the same pull request.

## Pull request review

Each maintained repository calls the shared pull-request-review workflow when a
same-repository pull request to `main` becomes ready for review. It requests
one Codex review for that exact head commit. The workflow neither checks out
nor executes pull-request code, and later pushes do not create another review.
See [pull request review](PR_REVIEW.md) for the caller and deliberate re-review
path.

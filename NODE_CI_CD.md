# Node CI/CD

Reusable Node workflows use POSIX `sh`, Node 24, full commit-SHA action pins, and
the same four repository workflows as Java: pull request, main build, release,
and maintenance.

```mermaid
flowchart LR
  A[Pull request] --> B[Build and test]
  C[Merge] --> D[Snapshot build]
  E[Sunday dependency update] --> F[bot/maintenance-node PR]
  F --> G[Monday merge]
  G --> H[Monday release check]
  H --> I[Exact SemVer tag and GitHub release]
```

## Decisions

- A GitHub Action releases from its committed `dist`; it does not publish to npm.
- A merge runs the shared snapshot build. It creates no tag, GitHub release, or
  package publication because these actions have no package registry. The run
  is still the tested snapshot boundary before the weekly stable release.
- The build runs `npm ci`, `npm test`, then rejects any tracked generated-file
  change. A release therefore always tags tested source and tested `dist`.
- Use the [shared release inputs](AUTOMATION.md#stable-release-inputs) and the selected
  `next_<semver_strategy>` from the last published release. Moving major aliases are ignored.
  The committed action, runtime dependencies and generated output count, not test-only changes.
- Dependabot maintains GitHub Action references. `bot/maintenance-node` owns npm
  updates because each dependency update must rebuild and commit `dist` in the
  same change. Its repository must enable **Allow GitHub Actions to create and
  approve pull requests** so the scoped `GITHUB_TOKEN` can open that PR; central
  weekly maintenance merges it on Monday when repository CI is green. See
  [automation ownership](AUTOMATION.md).

## Repository workflows

Replace `<FULL_COMMIT_SHA>` with the immutable revision containing the reusable
workflows.

```yml
# build-pr.yml
name: 🧪 CI · Pull Request
on:
  pull_request:
    branches: [main]
    types: [opened, synchronize, reopened, ready_for_review, converted_to_draft]
permissions: {}
jobs:
  draft:
    if: github.event.pull_request.draft
    permissions:
      contents: read
    uses: YunaBraska/YunaBraska/.github/workflows/wc_draft.yml@<FULL_COMMIT_SHA>
  build:
    if: github.event.pull_request.draft != true
    permissions:
      contents: read
    uses: YunaBraska/YunaBraska/.github/workflows/wc_node_build_common.yml@<FULL_COMMIT_SHA>
```

```yml
# build-merge.yml
name: 🔄 CD · Snapshot
on:
  push:
    branches: [main]
  workflow_dispatch:
permissions: {}
jobs:
  snapshot:
    permissions:
      contents: read
    uses: YunaBraska/YunaBraska/.github/workflows/wc_node_build_common.yml@<FULL_COMMIT_SHA>
```

```yml
# release.yml
# yuna-release: true
name: 🏷️ CD · Release
on:
  workflow_dispatch:
    inputs:
      semver_strategy:
        description: Version.
        required: true
        default: patch
        type: choice
        options: [patch, minor, major]
      force:
        description: Force.
        required: true
        default: false
        type: boolean
permissions: {}
jobs:
  release:
    permissions:
      contents: read
    uses: YunaBraska/YunaBraska/.github/workflows/wc_node_release.yml@<FULL_COMMIT_SHA>
    with:
      semver_strategy: ${{ inputs.semver_strategy }}
      force: ${{ inputs.force }}
  github:
    needs: release
    if: ${{ needs.release.outputs.release == 'true' }}
    permissions:
      contents: write
    uses: YunaBraska/YunaBraska/.github/workflows/wc_node_create_github_release.yml@<FULL_COMMIT_SHA>
    with:
      commit_sha: ${{ needs.release.outputs.commit_sha }}
      version: ${{ needs.release.outputs.version }}
```

```yml
# maintenance.yml — legacy; do not add to new repositories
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
  node:
    permissions:
      contents: write
      pull-requests: write
    uses: YunaBraska/YunaBraska/.github/workflows/wc_node_update_dependencies.yml@<FULL_COMMIT_SHA>
    with:
      dry_run: ${{ github.event_name == 'workflow_dispatch' && inputs.dry_run || false }}
```

```yml
# dependabot.yml
version: 2
updates:
  - package-ecosystem: github-actions
    directory: /
    schedule:
      interval: weekly
```

## Building blocks

| Workflow | Purpose |
| --- | --- |
| `wc_node_build_common.yml` | Install, build, test, and verify committed generated output. |
| `wc_node_release.yml` | Resolve exact SemVer, decide whether production changed, and build. |
| `wc_node_create_github_release.yml` | Create the tag and GitHub release after a successful release decision. |
| `wc_node_update_dependencies.yml` | Update npm dependencies, regenerate `dist`, test, and open one maintenance PR. |

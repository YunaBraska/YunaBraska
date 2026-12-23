# Chocolatey publishing

Chocolatey packages only publish stable Windows ZIP assets that already belong
to a public GitHub release. The reusable publisher reads the release's
`SHA256SUMS`, verifies the downloaded archive during a real local Chocolatey
install, checks the installed app's version and pushes the identical `.nupkg` to Chocolatey's
community repository.

```mermaid
flowchart LR
  R[Stable GitHub release] --> S[SHA256SUMS]
  R --> Z[Windows ZIP]
  S --> C[Reusable Chocolatey publisher]
  Z --> C
  C --> V[Build and local install check]
  V --> P[Chocolatey Community Repository]
```

Snapshots never call this workflow. Chocolatey packages point only at immutable
stable release assets, so a package never changes under an already published
version.

## One organisation secret

Create one `CHOCOLATEY_API_KEY` organisation secret and scope it only to the
Windows products that publish packages. If a submission needs a key and none
is configured, only the Chocolatey job fails. Its tested package remains available.

The Community Repository moderates new packages. A successful push means the
package was submitted. Add a Chocolatey install link to the product page only
after the package is publicly searchable.

Chocolatey uses the public GitHub repository description. Write a description
that explains the app in at least 30 characters. The publisher also links the
source repository, pinned caller workflow and release notes. If moderation
rejects package metadata, correct it and resubmit the same unapproved version
against the same stable Windows ZIP. Never replace an approved version.

## Product call

The public publisher defaults to `NanoNative`. Set `publisher` only if the
package should display a different public name.

Call this from the app's [distribution workflow](GITHUB_RELEASES.md#retry-one-destination).
Only a stable tag matching the protected publisher's commit can supply new binaries.
An approved or submitted version linked to that release is skipped. Resolve ambiguous
responses and moderation failures before retrying.

```yaml
  chocolatey:
    uses: YunaBraska/YunaBraska/.github/workflows/wc_chocolatey_publish.yml@<FULL_COMMIT_SHA>
    with:
      package_id: example
      display_name: Example
      version: ${{ github.event.release.tag_name || inputs.version }}
      asset_name: example-windows-x64.zip
      executable_path: bin/example.exe
      project_url: https://example.org/
      license_expression: MIT
    secrets:
      CHOCOLATEY_API_KEY: ${{ secrets.CHOCOLATEY_API_KEY }}
```

The exact release asset and executable path remain product facts. The common
workflow owns verification, package layout, installation test, publishing and
the optional secret.

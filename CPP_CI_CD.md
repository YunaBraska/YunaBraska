# C++ CI/CD

```mermaid
flowchart LR
  PR[Pull request] --> V[Product verification]
  M[Merge] --> S[Snapshot verification]
  R[Manual or weekly release] --> P[Platform packages]
  V --> L[Linux worker]
  V --> A[macOS worker]
  V --> W[Windows worker]
  P --> G[GitHub release]
```

The native build verifies the product on pull requests and main. A snapshot never publishes a Git tag, GitHub release, Homebrew update or Sparkle feed. A successful main snapshot can trigger [internal TestFlight delivery](IOS_APP_STORE.md) without submitting the build for public review.

## Reusable workers

| Workflow | Owns | Product owns |
| --- | --- | --- |
| `wc_cpp_linux_build.yml` | checkout, container cache, compiler cache, reports and artifacts | Docker image, build, integration and package commands |
| `wc_cpp_macos_build.yml` | native ARM and Intel runners, keychain setup, Developer ID credentials, caches and artifacts | toolchain preparation, tests and app archive command |
| `wc_cpp_windows_build.yml` | MSVC, Qt setup, caches, reports and artifacts | dependency preparation, tests and package command |
| `wc_windows_msix.yml` | x64 MSIX manifest, SDK packaging, installation and registered launch | tested Store-channel ZIP, app icon and Partner Center identity |

The inputs deliberately carry the product build commands. Qt, CMake, Rust bridges, deployment targets, runtime libraries and package layouts are not interchangeable. The worker owns the repeated CI mechanics; the product owns the commands that define its executable behavior.

Use native runners for architectures that execute tests. Do not add QEMU as a substitute for macOS or Linux ARM runtime verification. The worker matrix uses `fail-fast: false` so every platform reports its own result.

The ARM check stays named `🍎 macos-latest` for branch protection when the
managed `xcode-N` runner advances. The job still runs the native build, tests
and packaging on the selected Xcode image. Intel retains its own check.

## Rust in app builds

The C++, Swift and Apple Store build jobs run [app-rust](.github/actions/app-rust/action.yml) after checkout. A `Cargo.toml`, `rust-toolchain.toml` or `rust-toolchain` anywhere in the checkout enables Rust. Other projects skip the install.

CI sets `RUSTUP_TOOLCHAIN=stable` for the job. For example, a project can pin 1.96.0 locally while CI builds with the latest stable compiler. The pin stays in Git. Native build caches include the compiler version. The runner needs Python 3 and access to `static.rust-lang.org` for a fresh toolchain.

Use plain `cargo build` and `rustup target add <target>`. An explicit `cargo +version` selects that version. The Linux workflow passes the resolved version as a Docker build argument. Declare `ARG RUST_VERSION=stable` and use it to install the compiler in your build stage. Standalone jobs can call the same action after checkout.

## Signing and publication

Only the separate Store jobs sign and upload internal Apple builds after a snapshot. A stable macOS release may import the existing Developer ID certificate, notarize its final archive and sign its direct-update feed. The product release coordinator verifies its exact assets and creates the Homebrew cask input before publication. This prevents a generic workflow from guessing product names, archive contents, update paths or package commands.

Use the [shared app publisher](GITHUB_RELEASES.md#app-publication) for tested artifacts. `apple-toolchain` selects the latest stable Xcode with its matching Swift compiler. Keep SDK minimum checks and record the actual compiler in native cache keys. Qt source patches and download checksums must match the selected SDK.

The Microsoft Store worker consumes a Windows build with direct-channel donation, paid features and updater entry points disabled. Its ZIP must include app-local runtime DLLs and no separate redistributable installer. The worker installs a signed test copy on a hosted Windows runner and retains the original unsigned MSIX only if activation produces an application window. Microsoft signs the accepted MSIX. A successful package job does not submit or publish the app.

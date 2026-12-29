"""Install stable in the job, leaving the runner's Rust default and profile alone."""

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from urllib.request import urlopen


temp = Path(os.environ["RUNNER_TEMP"])
os.environ.update(RUSTUP_TOOLCHAIN="stable", RUSTUP_HOME=str(temp / "app-rust"))

# A standalone system compiler earlier on PATH ignores RUSTUP_TOOLCHAIN.
commands = ("cargo", "rustc", "rustdoc")
manager = shutil.which("rustup")
if not manager or not all((path := shutil.which(cmd)) and os.path.samefile(manager, path) for cmd in commands):
    arch = {"X64": "x86_64", "ARM64": "aarch64"}[os.environ["RUNNER_ARCH"]]
    target = {"macOS": "apple-darwin", "Linux": "unknown-linux-gnu", "Windows": "pc-windows-msvc"}[os.environ["RUNNER_OS"]]
    ext = ".exe" if os.name == "nt" else ""
    url = f"https://static.rust-lang.org/rustup/dist/{arch}-{target}/rustup-init{ext}"
    with urlopen(url + ".sha256", timeout=60) as response:
        checksum = response.read().decode("ascii").split()[0]
    with urlopen(url, timeout=60) as response:
        binary = response.read()
    if hashlib.sha256(binary).hexdigest() != checksum:
        raise SystemExit("rustup-init checksum mismatch")

    # rustup selects its command by filename. Running it as rustup-init would
    # register an installation on Windows even with --no-modify-path.
    tools = Path(tempfile.mkdtemp(prefix="rust-bin-", dir=temp))
    rustup = tools / ("rustup" + ext)
    rustup.write_bytes(binary)
    rustup.chmod(0o700)
    for tool in commands:
        os.link(rustup, tools / (tool + ext))
    os.environ["PATH"] = str(tools) + os.pathsep + os.environ["PATH"]
    with open(os.environ["GITHUB_PATH"], "a", encoding="utf-8") as path:
        print(tools, file=path)

subprocess.run(["rustup", "toolchain", "install", "stable", "--profile", "minimal", "--no-self-update"], check=True)
version = subprocess.check_output(["rustc", "--version"], text=True).strip()
print(version)
with open(os.environ["GITHUB_ENV"], "a", encoding="utf-8") as env:
    for key in ("RUSTUP_HOME", "RUSTUP_TOOLCHAIN"):
        print(f"{key}={os.environ[key]}", file=env)
with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
    release = version.split()[1]
    print(f"version={release}", file=output)
    print(f"cache-key=-rust-{release}", file=output)

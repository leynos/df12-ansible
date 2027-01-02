"""The `uv` stand-in the admission install tests run in place of the real tool."""

# A stand-in for the installed `uv` binary. Every invocation is logged beside
# the stub, because the role's task environment carries no test-specific
# variables. `tool install` mimics what matters to the role: it writes the
# receipt, creates the tool environment's executables and links them into
# `UV_TOOL_BIN_DIR`, and, like the real tool, refuses to replace an executable
# that already exists unless `--force` is given.
UV_STUB = """#!/usr/bin/env python3
import os
import shutil
import subprocess
import sys
from pathlib import Path

here = Path(sys.argv[0]).resolve().parent
with (here / "uv.log").open("a", encoding="utf-8") as log:
    log.write(" ".join(sys.argv[1:]) + "\\n")

default_tools = here.parent / "share/uv/tools"
tools = Path(os.environ.get("UV_TOOL_DIR", default_tools))
adapters = [here / "build-limits-rustc", here / "build-limits-rustdoc"]
# A test that has installed the adapters says so; one that has since gone
# missing is then a failure rather than something to skip.
required = (here / "require-adapters").exists()
present = [adapter for adapter in adapters if required or adapter.exists()]


def probe(step):
    # A compile that starts now: every adapter that worked before must run.
    for adapter in present:
        try:
            failed = subprocess.run([adapter], check=False).returncode != 0
        except OSError:
            failed = True
        if failed:
            with (here / "probe.log").open("a", encoding="utf-8") as log:
                log.write(f"{step}: {adapter.name}\\n")


arguments = sys.argv[1:]
if arguments[:2] == ["tool", "dir"]:
    alias = default_tools.parent / "tools-alias"
    print(alias if alias.is_symlink() else default_tools)
elif arguments[:2] == ["tool", "install"]:
    if (here / "fail-install").exists():
        sys.exit("error: interrupted before the install completed")
    refused = here / "fail-rev"
    if refused.exists() and refused.read_text() in arguments[-1]:
        sys.exit("error: this revision does not build")
    force = "--force" in arguments
    python = arguments[arguments.index("--python") + 1]
    requirement = arguments[-1]
    name, _, source = requirement.partition(" @ ")
    url, _, revision = source.removeprefix("git+").rpartition("@")
    environment = tools / name
    bin_dir = Path(os.environ["UV_TOOL_BIN_DIR"])
    # uv 0.11 with --force removes the tool environment and its links before it
    # builds the new one.
    if force and environment.exists():
        for old in (environment / "bin").iterdir():
            if (bin_dir / old.name).is_symlink():
                (bin_dir / old.name).unlink()
        shutil.rmtree(environment)
    probe("environment removed")
    (environment / "bin").mkdir(parents=True, exist_ok=True)
    bin_dir.mkdir(parents=True, exist_ok=True)
    entry_points = environment / "lib/python3.14/site-packages"
    entry_points.mkdir(parents=True, exist_ok=True)
    (entry_points / "buildlimits-1.0.dist-info").mkdir(exist_ok=True)
    declared = ["[console_scripts]"]
    for executable in %(executables)r:
        target = environment / "bin" / executable
        target.write_text("#!/bin/sh\\n", encoding="utf-8")
        target.chmod(0o755)
        probe(f"building {executable}")
        declared.append(f"{executable} = buildlimits.cli:main")
        link = bin_dir / executable
        if link.is_symlink() or link.exists():
            if not force:
                sys.exit(f"error: executable already exists: {executable}")
            link.unlink()
        link.symlink_to(target)
    (entry_points / "buildlimits-1.0.dist-info/entry_points.txt").write_text(
        "\\n".join(declared) + "\\n", encoding="utf-8"
    )
    # uv writes the receipt last, once every executable is linked.
    entries = ", ".join(f'{{ name = "{item}" }}' for item in %(executables)r)
    (environment / "uv-receipt.toml").write_text(
        "[tool]\\n"
        f'requirements = [{{ name = "{name}", git = "{url}?rev={revision}" }}]\\n'
        f'python = "{python}"\\n'
        f"entrypoints = [{entries}]\\n",
        encoding="utf-8",
    )
"""

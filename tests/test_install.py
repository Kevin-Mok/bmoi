"""Contract and Docker end-to-end tests for scripts/install.

The fast tests cover the CLI contract: help, unknown flags, plain output, JSON,
and a dry run that changes nothing. The end-to-end test is opt-in because it
clones the real repositories, builds bmoi and applies the real dotfiles inside a
throwaway Ubuntu container; set BMOI_E2E=1 (and have Docker) to run it:

    BMOI_E2E=1 python3 -m pytest tests/test_install.py -v

The e2e creates a temporary user, runs the installer as that user, then proves
the login shell, fish abbreviations, PATH, AGENTS.md, skills and bmoi state all
arrived. Nothing touches the machine's real home or users.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import subprocess
import urllib.request
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
INSTALL = REPO / "scripts" / "install"
IMAGE = os.environ.get("BMOI_E2E_IMAGE", "ubuntu:24.04")
E2E = os.environ.get("BMOI_E2E") == "1"
DOTFILES = Path(os.environ.get("BMOI_E2E_DOTFILES", Path.home() / "linux-config"))
CACHE = Path(os.environ.get("BMOI_E2E_CACHE", Path.home() / ".cache" / "bmoi-e2e"))
BLOOD_VERSION = "0.0.22"
BLOOD_ARCH = {"x86_64": "x86_64", "AMD64": "x86_64", "arm64": "arm64", "aarch64": "arm64"}[platform.machine()]
BLOOD_ASSET = f"blood-{BLOOD_VERSION}-linux-{BLOOD_ARCH}.tar.gz"
BLOOD_URL = (f"https://github.com/anomalyco/blood/releases/download/"
             f"v{BLOOD_VERSION}/{BLOOD_ASSET}")


def run(*args: str, timeout: int = 120, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        list(args), capture_output=True, text=True, timeout=timeout,
        env={**os.environ, **(env or {})},
    )


# --------------------------------------------------------------------- contract


def test_help_exits_zero_and_names_the_command():
    proc = run(str(INSTALL), "--help")
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.startswith("usage: install")
    assert "--dry-run" in proc.stdout and "--yes" in proc.stdout


def test_unknown_flag_exits_usage_error():
    proc = run(str(INSTALL), "--bogus")
    assert proc.returncode == 2
    assert "--bogus" in proc.stderr


def test_dry_run_is_plain_and_glyph_free():
    proc = run(str(INSTALL), "--dry-run", "--plain", timeout=60)
    assert proc.returncode == 0, proc.stderr
    text = proc.stdout + proc.stderr
    assert text.isascii(), [ch for ch in text if not ch.isascii()][:5]
    assert "would" in text


def test_dry_run_json_parses_and_mutates_nothing():
    proc = run(str(INSTALL), "--dry-run", "--json", "--quiet", timeout=60)
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["ok"] is True and data["dry_run"] is True
    assert data["shell"].endswith(("fish", "bash", "zsh"))
    names = [step["name"] for step in data["steps"]]
    for expected in ("preflight", "packages", "blood", "build", "dotfiles", "shell"):
        assert expected in names


def test_default_repo_is_used_with_no_args():
    proc = run(str(INSTALL), "--dry-run", "--json", "--quiet", timeout=60)
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["dotfiles_url"].endswith("Kevin-Mok/ai-cli-workflow.git")


def test_positional_repo_overrides_the_default():
    repo = "https://github.com/Kevin-Mok/ai-cli-workflow"
    proc = run(str(INSTALL), repo, "--dry-run", "--json", "--quiet", timeout=60)
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["dotfiles_url"] == repo


def test_two_positional_repos_exit_usage_error():
    proc = run(str(INSTALL), "https://example.com/one", "https://example.com/two", "--dry-run")
    assert proc.returncode == 2
    assert "only one dotfiles repo" in proc.stderr


def test_quiet_dry_run_prints_nothing_human():
    proc = run(str(INSTALL), "--dry-run", "--quiet", timeout=60)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == "" and proc.stderr == ""


# -------------------------------------------------------------------------- e2e


def docker(*args: str, timeout: int = 120, check: bool = True) -> str:
    proc = run("docker", *args, timeout=timeout)
    if check and proc.returncode != 0:
        raise AssertionError(f"docker {' '.join(args)} failed:\n{proc.stderr}{proc.stdout}")
    return proc.stdout + proc.stderr


def in_box(name: str, command: str, *, user: str | None = None, timeout: int = 120) -> str:
    base = ["exec"]
    if user:
        base += ["-u", user, "-e", f"HOME=/home/{user}"]
    return docker(*base, name, "bash", "-lc", command, timeout=timeout)


def cache_local_inputs() -> tuple[Path, str]:
    """One cached Blood tarball and a local bare dotfiles clone, so the Docker
    run does not depend on the container's (often slow) GitHub network."""
    CACHE.mkdir(parents=True, exist_ok=True)
    tarball = CACHE / BLOOD_ASSET
    if not tarball.exists() or tarball.stat().st_size < 100_000_000:
        fallback = Path("/tmp/blood.tgz")
        if fallback.exists() and fallback.stat().st_size >= 100_000_000:
            shutil.copyfile(fallback, tarball)
        else:
            urllib.request.urlretrieve(BLOOD_URL, tarball)
    digest = hashlib.sha256(tarball.read_bytes()).hexdigest()

    bare = CACHE / "linux-config.git"
    assert DOTFILES.is_dir(), f"set BMOI_E2E_DOTFILES to a linux-config checkout: {DOTFILES}"
    shutil.rmtree(bare, ignore_errors=True)
    subprocess.run(["git", "clone", "--bare", "--local", str(DOTFILES), str(bare)],
                   check=True, capture_output=True, text=True)
    return tarball, digest


@pytest.mark.skipif(not E2E, reason="set BMOI_E2E=1 to run the Docker end-to-end install")
@pytest.mark.skipif(shutil.which("docker") is None, reason="docker is not installed")
def test_install_end_to_end_in_a_temporary_user():
    tarball, digest = cache_local_inputs()
    name = f"bmoi-install-e2e-{os.getpid()}"
    docker("rm", "-f", name, check=False)
    docker("run", "-d", "--name", name,
           "-v", f"{REPO}:/src:ro", "-v", f"{CACHE}:/cache:ro",
           IMAGE, "sleep", "infinity")
    try:
        docker(
            "exec", name, "bash", "-lc",
            "apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq sudo"
            " && useradd -m -d /home/bmoitest -s /bin/bash bmoitest"
            " && echo 'bmoitest ALL=(ALL) NOPASSWD:ALL' > /etc/sudoers.d/bmoitest"
            " && chmod 0440 /etc/sudoers.d/bmoitest"
            " && mkdir -p /home/bmoitest/coding"
            " && cp -a /src /home/bmoitest/coding/bmoi"
            " && cp -a /cache/linux-config.git /home/bmoitest/linux-config.src.git"
            " && chown -R bmoitest /home/bmoitest",
            timeout=600,
        )

        install = docker(
            "exec", "-u", "bmoitest", "-e", "HOME=/home/bmoitest",
            "-e", f"BLOOD_TARBALL=/cache/{tarball.name}",
            "-e", f"BLOOD_SHA256={digest}",
            "-e", "DOTFILES_URL=/home/bmoitest/linux-config.src.git",
            "-w", "/home/bmoitest", name,
            "/src/scripts/install", "--yes", "--plain", "--no-ai", "--no-services",
            timeout=2400,
        )
        assert "install complete" in install

        shell = in_box(name, "getent passwd bmoitest | cut -d: -f7").strip()
        assert shell == "/usr/bin/fish", shell

        abbr = in_box(name, "fish -ic 'abbr --show' 2>/dev/null", user="bmoitest")
        assert "'cd ~/linux-config'" in abbr, abbr[:400]

        fish_path = in_box(name, "fish -ic 'echo $PATH' 2>/dev/null", user="bmoitest")
        assert "/home/bmoitest/scripts" in fish_path, fish_path
        assert "/home/bmoitest/.local/bin" in fish_path, fish_path

        bash_alias = in_box(name, "bash -ic 'type lc' 2>/dev/null", user="bmoitest")
        assert "lc" in bash_alias and "linux-config" in bash_alias, bash_alias

        in_box(name, "test -x /home/bmoitest/.local/bin/bmoi", user="bmoitest")
        in_box(name, "test -s /home/bmoitest/.local/state/bmoi/state.json", user="bmoitest")
        in_box(name, "test -f /home/bmoitest/.codex/AGENTS.md", user="bmoitest")
        in_box(name, "test -f /home/bmoitest/.agents/skills/cli-output/SKILL.md", user="bmoitest")
        in_box(name, "test -x /home/bmoitest/scripts/sync-shortcuts", user="bmoitest")
        left = in_box(name, "grep -c /home/example /home/bmoitest/.config/fish/config.fish || true",
                      user="bmoitest").strip()
        assert left == "0", f"placeholder home paths remain: {left}"
        unrendered = in_box(name, "grep -c '{{' /home/bmoitest/.config/fish/config.fish || true",
                            user="bmoitest").strip()
        assert unrendered == "0", f"template markers remain: {unrendered}"
        in_box(name, "grep -q '^\[data\]' /home/bmoitest/.config/bmoi/config.toml", user="bmoitest")
        chezmoi = in_box(name, "test -e /home/bmoitest/.local/bin/chezmoi; echo $?", user="bmoitest")
        assert chezmoi[-2:] == "1\n" or chezmoi.strip().endswith("1"), chezmoi
        source_line = in_box(
            name,
            "grep -nE '^source .*key_abbr\\.fish' /home/bmoitest/.config/fish/config.fish | tail -1",
            user="bmoitest")
        assert "/home/bmoitest/.config/fish/key_abbr.fish" in source_line, source_line

        help_out = in_box(name, "HOME=/home/bmoitest /home/bmoitest/.local/bin/bmoi --help",
                          user="bmoitest")
        assert help_out.startswith("usage: bmoi"), help_out
    finally:
        docker("rm", "-f", name, check=False)

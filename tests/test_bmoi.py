"""End-to-end tests for `bmoi`: the real binary in a throwaway home.

The only shim is a `chezmoi` launcher in `real-bin/` that adds isolated global
flags. Nothing here reads or writes the machine's real home.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
BLOOD_DIR = Path.home() / ".blood" / "bin"
UPDATED = "updated"
SAVED = "saved"
MERGED = "merged"
LEFT_ALONE = "left alone"
CHECKED = " checked in "


@pytest.fixture(scope="session")
def bmoi(tmp_path_factory):
    """The binary under test: `BMOI_BIN` if set, else built from this checkout."""
    override = os.environ.get("BMOI_BIN")
    if override:
        binary = Path(override)
        assert binary.is_file(), f"BMOI_BIN is not a file: {binary}"
        return binary
    assert shutil.which("chezmoi"), "chezmoi is required"
    assert shutil.which("git"), "git is required for template merges"
    binary = tmp_path_factory.mktemp("bmoi-build") / "bmoi"
    env = dict(os.environ, PATH=f"{BLOOD_DIR}:{os.environ.get('PATH', '')}",
               BLOOD_CC=os.environ.get("BLOOD_CC", "clang-19"))
    built = subprocess.run(["blood", "build", "--release", "-o", str(binary)],
                           cwd=REPO / "src", env=env,
                           capture_output=True, text=True)
    if built.returncode != 0:
        pytest.fail(f"blood build failed:\n{built.stdout}{built.stderr}")
    return binary


class Sandbox:
    """One throwaway home, chezmoi source, isolated cache and state."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.repo = root / "source"
        self.home = root / "home"
        self.state = root / "state"
        self.cache = root / "cache"
        self.real_bin = root / "real-bin"
        self.log = root / "chezmoi-calls"
        for folder in (self.repo, self.home, self.state, self.cache, self.real_bin):
            folder.mkdir(parents=True, exist_ok=True)
        self.log.write_text("")
        config = root / "chezmoi.toml"
        config.write_text("")
        globals_ = [shutil.which("chezmoi"), "--config", str(config),
                    "--source", str(self.repo), "--destination", str(self.home),
                    "--cache", str(self.cache), "--persistent-state",
                    str(root / "chezmoi-state.db")]
        launcher = self.real_bin / "chezmoi"
        launcher.write_text(
            "#!/bin/sh\n"
            "printf 'chezmoi:%s\\n' \"$*\" >> \"$TEST_LOG\"\n"
            'if [ -n "${TEST_SLOW_CHEZMOI:-}" ]; then sleep "$TEST_SLOW_CHEZMOI"; fi\n'
            "exec " + shlex.join(globals_) + ' "$@"\n')
        launcher.chmod(0o755)

    def env(self, **extra: str) -> dict[str, str]:
        env = dict(os.environ, HOME=str(self.home),
                   PATH=f"{self.real_bin}:{os.environ.get('PATH', '')}",
                   XDG_STATE_HOME=str(self.state), TEST_LOG=str(self.log))
        env.update(extra)
        return env

    def run(self, binary: Path, *args: str, cwd: Path | None = None,
            umask: int | None = None, timeout: float = 60,
            **extra: str) -> subprocess.CompletedProcess:
        command = [str(binary), *args]
        if umask is not None:
            command = ["sh", "-c", f'umask {umask:03o}; exec "$@"', "sh", *command]
        return subprocess.run(command, cwd=cwd or self.home, env=self.env(**extra),
                              capture_output=True, text=True, timeout=timeout)

    def source(self, name: str, text: str, mode: int = 0o644) -> Path:
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        path.chmod(mode)
        return path

    def live(self, name: str) -> Path:
        return self.home / name

    def write_live(self, name: str, text: str, mode: int = 0o644) -> Path:
        path = self.home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        path.chmod(mode)
        return path

    def calls(self) -> list[str]:
        return [line for line in self.log.read_text().splitlines() if line]

    def clear_calls(self) -> None:
        self.log.write_text("")

    def backups(self) -> list[Path]:
        folder = self.state / "bmoi" / "backups"
        return sorted(path for path in folder.rglob("*") if path.is_file()) if folder.exists() else []


@pytest.fixture
def sandbox(tmp_path: Path) -> Sandbox:
    return Sandbox(tmp_path)


def expect(proc: subprocess.CompletedProcess, code: int, note: str = "") -> None:
    assert proc.returncode == code, (
        f"{note}\nexit={proc.returncode}\nstdout={proc.stdout}\nstderr={proc.stderr}")


def assert_checked(proc: subprocess.CompletedProcess) -> None:
    assert CHECKED in proc.stdout, f"missing checked summary: {proc.stdout!r}"


def tree(path: Path) -> dict[str, tuple]:
    """Every path under `path` with its bytes or link text and its permission bits."""
    snapshot: dict[str, tuple] = {}
    for entry in sorted(path.rglob("*")):
        relative = entry.relative_to(path).as_posix()
        if entry.is_symlink():
            snapshot[relative] = ("link", os.readlink(entry))
        elif entry.is_dir():
            snapshot[relative] = ("dir", stat.S_IMODE(entry.lstat().st_mode))
        else:
            snapshot[relative] = ("file", entry.read_bytes(),
                                  stat.S_IMODE(entry.lstat().st_mode))
    return snapshot


def mode_of(path: Path) -> int:
    return stat.S_IMODE(path.lstat().st_mode)


# Row 1: live path and repo path are the same inode.
def test_row1_same_inode_is_left_alone(sandbox, bmoi):
    source = sandbox.source("dot_plain", "hardlinked\n")
    live = sandbox.live(".plain")
    os.link(source, live)
    inode = live.stat().st_ino
    proc = sandbox.run(bmoi)
    expect(proc, 0, "same inode must be a no-op")
    assert live.stat().st_ino == inode == source.stat().st_ino
    assert live.read_text() == "hardlinked\n"
    assert_checked(proc)


# Row 2: repo file is empty.
def test_row2_empty_repo_file_creates_nothing(sandbox, bmoi):
    sandbox.source("dot_empty", "")
    proc = sandbox.run(bmoi)
    expect(proc, 0, "chezmoi does not create empty sources, so bmoi must not either")
    assert not sandbox.live(".empty").exists()
    assert UPDATED not in proc.stdout.lower()
    assert_checked(proc)


# Row 3: unsupported attribute.
def test_row3_encrypted_attribute_leaves_live_alone(sandbox, bmoi):
    sandbox.source("encrypted_dot_creds.age", "ciphertext\n")
    live = sandbox.write_live(".creds.age", "local ciphertext\n")
    proc = sandbox.run(bmoi)
    expect(proc, 3, "unsupported source must be reported, not written")
    assert live.read_text() == "local ciphertext\n"
    assert LEFT_ALONE in proc.stdout and ".creds.age" in proc.stdout
    assert_checked(proc)


def test_row3_modify_attribute_leaves_live_alone(sandbox, bmoi):
    sandbox.source("modify_dot_merged", "#!/bin/sh\n")
    live = sandbox.write_live(".merged", "local script\n")
    proc = sandbox.run(bmoi)
    expect(proc, 3, "modify_ sources are unsupported for bmoi")
    assert live.read_text() == "local script\n"
    assert LEFT_ALONE in proc.stdout and ".merged" in proc.stdout


# Row 4: live file is missing.
def test_row4_missing_live_is_written_with_umask_mode(sandbox, bmoi):
    sandbox.source("dot_plain", "from repo\n")
    proc = sandbox.run(bmoi, umask=0o027)
    expect(proc, 0, "missing live file must be written")
    live = sandbox.live(".plain")
    assert live.read_text() == "from repo\n"
    assert mode_of(live) == 0o640
    assert UPDATED in proc.stdout.lower()


def test_row4_creates_parent_folders(sandbox, bmoi):
    sandbox.source("dot_config/dot_app.conf", "app\n")
    proc = sandbox.run(bmoi)
    expect(proc, 0)
    live = sandbox.live(".config/.app.conf")
    assert live.is_file() and live.read_text() == "app\n"
    assert sandbox.live(".config").is_dir()


# Row 5: live is a folder, or one side is a symlink and the other a file.
def test_row5_live_folder_is_left_alone(sandbox, bmoi):
    sandbox.source("dot_blocked", "file wins\n")
    folder = sandbox.live(".blocked")
    folder.mkdir()
    child = folder / "child"
    child.write_text("child\n")
    proc = sandbox.run(bmoi)
    expect(proc, 3)
    assert folder.is_dir() and child.read_text() == "child\n"
    assert LEFT_ALONE in proc.stdout and ".blocked" in proc.stdout


def test_row5_symlink_with_same_content_is_untouched(sandbox, bmoi):
    sandbox.source("dot_linky", "same bytes\n")
    target = sandbox.write_live("payload", "same bytes\n")
    link = sandbox.live(".linky")
    link.symlink_to(target)
    proc = sandbox.run(bmoi)
    expect(proc, 0, "same content through a symlink is a no-op")
    assert link.is_symlink() and os.readlink(link) == str(target)
    assert target.read_text() == "same bytes\n"
    assert LEFT_ALONE not in proc.stdout
    assert_checked(proc)


def test_row5_symlink_with_different_content_is_left_alone(sandbox, bmoi):
    sandbox.source("dot_linky", "repo bytes\n")
    target = sandbox.write_live("payload", "other bytes\n")
    link = sandbox.live(".linky")
    link.symlink_to(target)
    proc = sandbox.run(bmoi)
    expect(proc, 3)
    assert link.is_symlink() and target.read_text() == "other bytes\n"
    assert LEFT_ALONE in proc.stdout


def test_symlink_source_is_created_and_updated_as_a_link(sandbox, bmoi):
    source = sandbox.source("symlink_dot_link", "first-target\n")
    expect(sandbox.run(bmoi), 0)
    assert os.readlink(sandbox.live(".link")) == "first-target"
    source.write_text("second-target\n")
    expect(sandbox.run(bmoi), 0)
    assert os.readlink(sandbox.live(".link")) == "second-target"
    assert source.read_text() == "second-target\n"


def test_link_chezmoi_wrote_is_not_a_live_edit(sandbox, bmoi):
    """chezmoi records a hash of a link's text, so the first run must convert it."""
    source = sandbox.source("symlink_dot_link", "old-target\n")
    subprocess.run(["chezmoi", "apply", "--no-tty"], env=sandbox.env(), cwd=sandbox.home, check=True)
    assert os.readlink(sandbox.live(".link")) == "old-target"
    source.write_text("new-target\n")
    expect(sandbox.run(bmoi), 0)
    assert os.readlink(sandbox.live(".link")) == "new-target"
    assert source.read_text() == "new-target\n"


def test_live_link_edit_is_imported_as_link_text(sandbox, bmoi):
    source = sandbox.source("symlink_dot_link", "repo-target\n")
    expect(sandbox.run(bmoi), 0)
    sandbox.live(".link").unlink()
    sandbox.live(".link").symlink_to("live-target")
    expect(sandbox.run(bmoi), 0)
    assert not source.is_symlink() and source.read_text().strip() == "live-target"
    assert os.readlink(sandbox.live(".link")) == "live-target"


# Row 6: same content, mode settled.
def test_row6_missing_execute_bit_is_added(sandbox, bmoi):
    sandbox.source("executable_tool", "#!/bin/sh\n", mode=0o755)
    live = sandbox.write_live("tool", "#!/bin/sh\n", mode=0o644)
    proc = sandbox.run(bmoi)
    expect(proc, 0)
    assert live.read_text() == "#!/bin/sh\n"
    assert mode_of(live) == 0o755


def test_row6_private_file_is_tightened_to_owner_only(sandbox, bmoi):
    sandbox.source("private_dot_key", "secret\n", mode=0o600)
    live = sandbox.write_live(".key", "secret\n", mode=0o644)
    proc = sandbox.run(bmoi)
    expect(proc, 0)
    assert live.read_text() == "secret\n"
    assert mode_of(live) == 0o600


def test_row6_other_permission_differences_are_ignored(sandbox, bmoi):
    sandbox.source("dot_mode", "same\n", mode=0o644)
    live = sandbox.write_live(".mode", "same\n", mode=0o600)
    proc = sandbox.run(bmoi)
    expect(proc, 0, "an owner-only live copy of a non-private file must stay owner-only")
    assert mode_of(live) == 0o600
    assert LEFT_ALONE not in proc.stdout
    assert_checked(proc)


# Row 7: live file is empty, repo file is not.
def test_row7_empty_live_file_is_refilled(sandbox, bmoi):
    sandbox.source("dot_refill", "content\n")
    live = sandbox.write_live(".refill", "", mode=0o644)
    proc = sandbox.run(bmoi)
    expect(proc, 0)
    assert live.read_text() == "content\n"
    assert UPDATED in proc.stdout.lower()


# Row 8: live is unchanged since the last refresh.
def test_row8_unchanged_live_file_is_overwritten(sandbox, bmoi):
    source = sandbox.source("dot_flow", "first\n")
    first = sandbox.run(bmoi)
    expect(first, 0)
    assert sandbox.live(".flow").read_text() == "first\n"
    source.write_text("second\n")
    second = sandbox.run(bmoi)
    expect(second, 0)
    assert sandbox.live(".flow").read_text() == "second\n"
    assert UPDATED in second.stdout.lower()


# Row 9: live was edited and the repo file is a template.
def test_row9_clean_template_merge_is_written(sandbox, bmoi):
    source = sandbox.source("dot_merged.tmpl", "value = 1\n")
    live = sandbox.write_live(".merged", "value = 1\n# local note\n")
    proc = sandbox.run(bmoi)
    expect(proc, 0)
    assert live.read_text() == "value = 1\n# local note\n"
    assert MERGED in proc.stdout and ".merged" in proc.stdout
    merged = source.read_text()
    assert "value = 1" in merged and "# local note" in merged
    assert any(path.read_text() == "value = 1\n" for path in sandbox.backups()), \
        "the previous template must be backed up"


def test_row9_template_render_mismatch_is_left_alone(sandbox, bmoi):
    source = sandbox.source("dot_guard.tmpl", "os = {{ .chezmoi.os }}\n")
    live = sandbox.write_live(".guard", "os = {{ .chezmoi.os }}\n")
    before = source.read_text()
    proc = sandbox.run(bmoi)
    expect(proc, 3, "a merge that does not render to the live bytes must be refused")
    assert source.read_text() == before
    assert live.read_text() == "os = {{ .chezmoi.os }}\n"
    assert LEFT_ALONE in proc.stdout and "template" in proc.stdout.lower()
    assert not list((sandbox.state / "bmoi" / "backups").glob("run.*")), \
        "a refused merge must not leave a folder behind on every run"


# Row 10: live was edited.
def test_row10_live_edit_is_imported_with_backup_and_no_rename(sandbox, bmoi):
    source = sandbox.source("dot_reviewed", "repo version\n")
    live = sandbox.write_live(".reviewed", "live edit\n")
    proc = sandbox.run(bmoi)
    expect(proc, 0)
    assert SAVED in proc.stdout and ".reviewed" in proc.stdout
    assert source.name == "dot_reviewed"
    assert source.read_text() == "live edit\n"
    assert not (sandbox.repo / "private_dot_reviewed").exists(), \
        "the repo file must never be renamed"
    assert live.read_text() == "live edit\n"
    assert any(path.read_bytes() == b"repo version\n" for path in sandbox.backups()), \
        "the replaced repo bytes must be backed up"
    run_dir, = (sandbox.state / "bmoi" / "backups").glob("run.*")
    assert mode_of(run_dir) == 0o700


# Empty leftover source folder from a culled skill.
def test_leftover_empty_source_folder_is_ignored(sandbox, bmoi):
    leftover = sandbox.repo / "dot_leftover"
    leftover.mkdir()
    proc = sandbox.run(bmoi)
    expect(proc, 0, "an empty source folder must not stop the run")
    assert not sandbox.live(".leftover").exists(), "folders are only created for files"
    assert LEFT_ALONE not in proc.stdout
    assert_checked(proc)


# 0700 live folder against 0775 repo folder.
def test_folder_mode_0700_against_0775_is_kept(sandbox, bmoi):
    sandbox.source("dot_config/dot_app.conf", "app\n")
    (sandbox.repo / "dot_config").chmod(0o775)
    live_folder = sandbox.live(".config")
    live_folder.mkdir()
    live_folder.chmod(0o700)
    proc = sandbox.run(bmoi)
    expect(proc, 0, "folder permission differences must never stop the run")
    assert mode_of(live_folder) == 0o700
    assert sandbox.live(".config/.app.conf").read_text() == "app\n"
    assert LEFT_ALONE not in proc.stdout


# Differing duplicates for one target.
def test_duplicate_targets_keep_the_private_source(sandbox, bmoi):
    ordinary = sandbox.source("dot_dup", "ordinary\n")
    private = sandbox.source("private_dot_dup", "private\n", mode=0o600)
    proc = sandbox.run(bmoi)
    expect(proc, 0, "a duplicate target must not stop the run")
    assert sandbox.live(".dup").read_text() == "private\n"
    assert not ordinary.exists(), "the non-private duplicate must leave the source tree"
    assert private.read_text() == "private\n"
    assert any(path.read_bytes() == b"ordinary\n" for path in sandbox.backups())
    assert sum(1 for call in sandbox.calls() if call.startswith("chezmoi:managed")) >= 2, \
        "chezmoi must be retried once after the duplicate is moved aside"


# PATH limits.
def test_path_limit_with_live_path(sandbox, bmoi):
    sandbox.source("dot_picked", "picked\n")
    sandbox.source("dot_other", "other\n")
    picked = sandbox.live(".picked")
    proc = sandbox.run(bmoi, str(picked))
    expect(proc, 0)
    assert picked.read_text() == "picked\n"
    assert not sandbox.live(".other").exists(), "PATH must limit the run"
    assert ".picked" in proc.stdout and ".other" not in proc.stdout


def test_path_limit_with_repo_source_path(sandbox, bmoi):
    sandbox.source("dot_picked", "picked\n")
    sandbox.source("dot_other", "other\n")
    proc = sandbox.run(bmoi, "dot_other")
    expect(proc, 0)
    assert sandbox.live(".other").read_text() == "other\n"
    assert not sandbox.live(".picked").exists(), "PATH must limit the run"


# Dry run.
def test_dry_run_leaves_a_byte_identical_tree(sandbox, bmoi):
    sandbox.source("dot_plain", "repo version\n")
    sandbox.write_live(".plain", "live edit\n")
    sandbox.source("dot_new", "new\n")
    sandbox.source("dot_app.tmpl", "os = {{ .chezmoi.os }}\n")
    sandbox.write_live(".app", "os = {{ .chezmoi.os }}\n")
    home_before = tree(sandbox.home)
    repo_before = tree(sandbox.repo)
    state_before = tree(sandbox.state)
    proc = sandbox.run(bmoi, "--dry-run")
    assert proc.returncode in (0, 3), f"dry run exit={proc.returncode}: {proc.stderr}"
    assert "would" in proc.stdout.lower(), f"dry run must say what it would do: {proc.stdout!r}"
    assert tree(sandbox.home) == home_before
    assert tree(sandbox.repo) == repo_before
    assert tree(sandbox.state) == state_before


# Second run with nothing changed.
def test_second_run_makes_no_chezmoi_calls(sandbox, bmoi):
    sandbox.source("dot_steady", "steady\n")
    first = sandbox.run(bmoi)
    expect(first, 0)
    state_file = sandbox.state / "bmoi" / "state.json"
    assert state_file.is_file(), "the first run must record state"
    assert any(call.startswith("chezmoi:managed") for call in sandbox.calls())
    sandbox.clear_calls()
    second = sandbox.run(bmoi)
    expect(second, 0)
    assert sandbox.calls() == [], f"no chezmoi call expected on a settled tree: {sandbox.calls()}"
    assert UPDATED not in second.stdout.lower()
    assert_checked(second)


# Two runs at once.
def test_two_runs_at_once_leave_a_usable_state(sandbox, bmoi):
    sandbox.source("dot_race", "raced\n")
    command = [str(bmoi)]
    env = sandbox.env(TEST_SLOW_CHEZMOI="1")
    first = subprocess.Popen(command, cwd=sandbox.home, env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    second = subprocess.Popen(command, cwd=sandbox.home, env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    first_out, first_err = first.communicate(timeout=60)
    second_out, second_err = second.communicate(timeout=60)
    for proc, out, err in ((first, first_out, first_err), (second, second_out, second_err)):
        assert proc.returncode == 0 or "lock" in (out + err).lower(), \
            f"concurrent run exit={proc.returncode}\nstdout={out}\nstderr={err}"
    assert sandbox.live(".race").read_text() == "raced\n"
    state = json.loads((sandbox.state / "bmoi" / "state.json").read_text())
    assert state["version"] == 1 and isinstance(state["records"], list)
    third = sandbox.run(bmoi)
    expect(third, 0)
    assert UPDATED not in third.stdout.lower()
    assert_checked(third)


# A working folder that cannot be read.
def test_unreadable_working_folder_does_not_break_the_run(sandbox, bmoi):
    assert os.geteuid() != 0, "this check needs a non-root user"
    sandbox.source("dot_workdir", "needs write\n")
    broken = sandbox.root / "broken-cwd"
    broken.mkdir()
    broken.chmod(0o111)
    try:
        proc = sandbox.run(bmoi, cwd=broken)
    finally:
        broken.chmod(0o755)
    expect(proc, 0, "child processes run in $HOME, so a dead working folder must not matter")
    assert sandbox.live(".workdir").read_text() == "needs write\n"


# File contents never reach the output.
def test_file_contents_are_never_printed(sandbox, bmoi):
    token = "PRIVATE-LIVE-TOKEN-3f9a"
    source = sandbox.source("private_dot_secret", "repo default\n", mode=0o600)
    sandbox.write_live(".secret", f"{token}\n", mode=0o600)
    sandbox.source("encrypted_dot_vault.age", f"{token}-cipher\n")
    sandbox.write_live(".vault.age", f"{token}-local\n")
    proc = sandbox.run(bmoi)
    assert proc.returncode in (0, 3)
    streams = proc.stdout + proc.stderr
    assert token not in streams, f"file contents leaked: {streams!r}"
    assert ".secret" in proc.stdout and ".vault.age" in proc.stdout
    assert source.read_text() == f"{token}\n", "the live edit still wins"
    assert any(path.read_bytes() == b"repo default\n" for path in sandbox.backups())


# Usage, help and plain output.
def test_usage_help_and_plain_output(sandbox, bmoi):
    helped = sandbox.run(bmoi, "--help")
    expect(helped, 0)
    assert "usage: bmoi" in helped.stdout
    unknown = sandbox.run(bmoi, "--bogus")
    expect(unknown, 2, "an unknown flag is a usage error")
    assert "unknown option" in (unknown.stdout + unknown.stderr)
    sandbox.source("dot_plain", "plain\n")
    plain = sandbox.run(bmoi, "--plain", CLI_PLAIN="1")
    expect(plain, 0)
    assert plain.stdout.isascii() and plain.stderr.isascii()
    assert sandbox.live(".plain").read_text() == "plain\n"

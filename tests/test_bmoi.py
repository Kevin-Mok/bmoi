"""End-to-end tests for `bmoi`: the real binary in a throwaway home.

There is no `chezmoi` shim. Every run gets an isolated home, state folder, config
folder and a `PATH` that holds no `chezmoi` at all, so a hidden call would fail.
One test also plants a poisoned `chezmoi` and proves it is never run.
Nothing here reads or writes the machine's real home.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import stat
import subprocess
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
BLOOD_DIR = Path.home() / ".blood" / "bin"
HEADER = {"default": "deny", "format": "exact-allowlist", "exclude_preserved_targets": 417}
UPDATED = "updated"
SAVED = "saved"
LEFT_ALONE = "left alone"
KERNEL_HOST = Path("/proc/sys/kernel/hostname").read_text().strip()
CHECKED = " checked in "


@pytest.fixture(scope="session")
def bmoi(tmp_path_factory):
    """The binary under test: `BMOI_BIN` if set, else built from this checkout."""
    override = os.environ.get("BMOI_BIN")
    if override:
        binary = Path(override)
        assert binary.is_file(), f"BMOI_BIN is not a file: {binary}"
        return binary
    env = dict(os.environ, PATH=f"{BLOOD_DIR}:{os.environ.get('PATH', '')}",
               BLOOD_CC=os.environ.get("BLOOD_CC", "clang-19"))
    assert shutil.which("blood", path=env["PATH"]), "blood is required to build bmoi"
    binary = tmp_path_factory.mktemp("bmoi-build") / "bmoi"
    built = subprocess.run(["blood", "build", "--release", "-o", str(binary)],
                           cwd=REPO / "src", env=env,
                           capture_output=True, text=True)
    if built.returncode != 0:
        pytest.fail(f"blood build failed:\n{built.stdout}{built.stderr}")
    return binary


class Sandbox:
    """One throwaway home, dotfiles repo, isolated config, state and PATH."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.repo = root / "repo"
        self.home = root / "home"
        self.state = root / "state"
        self.config_home = root / "config-home"
        self.bin = root / "bin"
        for folder in (self.repo, self.home, self.state, self.config_home, self.bin):
            folder.mkdir(parents=True, exist_ok=True)
        self.config_path = self.config_home / "bmoi" / "config.toml"
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        self.log = root / "outside-calls"
        self.log.write_text("")
        self._entries: list[str] = []
        self.flush_catalog()
        self.set_repo_config(self.repo)

    def env(self, **extra: str) -> dict[str, str]:
        env = dict(os.environ, HOME=str(self.home), PATH=str(self.bin),
                   XDG_STATE_HOME=str(self.state),
                   XDG_CONFIG_HOME=str(self.config_home))
        env.update(extra)
        return env

    def run(self, binary: Path, *args: str, cwd: Path | None = None,
            umask: int | None = None, timeout: float = 60,
            **extra: str) -> subprocess.CompletedProcess:
        command = [str(binary), *args]
        if umask is not None:
            # /bin/sh does not depend on the sandbox PATH, which holds no tools.
            command = ["/bin/sh", "-c", f'umask {umask:03o}; exec "$@"', "sh", *command]
        return subprocess.run(command, cwd=cwd or self.home, env=self.env(**extra),
                              capture_output=True, text=True, timeout=timeout)

    def flush_catalog(self, entries: list[str] | None = None) -> None:
        if entries is not None:
            self._entries = list(entries)
        lines = [json.dumps(HEADER)]
        lines.extend(json.dumps(name, ensure_ascii=False) for name in self._entries)
        (self.repo / "sync-paths").write_text("\n".join(lines) + "\n")

    def catalog(self, *names: str) -> None:
        self._entries.extend(name for name in names if name not in self._entries)
        self.flush_catalog()

    def uncatalog(self, name: str) -> None:
        self._entries = [entry for entry in self._entries if entry != name]
        self.flush_catalog()

    def set_catalog_text(self, text: str) -> None:
        (self.repo / "sync-paths").write_text(text)

    def set_repo_config(self, path: Path) -> None:
        self.set_config(f'repo = "{path}"\n')

    def set_config(self, text: str) -> None:
        self.config_path.write_text(text)

    def source(self, name: str, text: str, mode: int = 0o644,
               listed: bool = True) -> Path:
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        path.chmod(mode)
        if listed:
            self.catalog(name)
        return path

    def live(self, name: str) -> Path:
        return self.home / name

    def write_live(self, name: str, text: str, mode: int = 0o644) -> Path:
        path = self.home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        path.chmod(mode)
        return path

    def backups(self) -> list[Path]:
        folder = self.state / "bmoi" / "backups"
        return sorted(path for path in folder.rglob("*")
                      if path.is_file()) if folder.exists() else []

    def state_file(self) -> Path:
        return self.state / "bmoi" / "state.json"

    def git_init(self) -> None:
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.repo)],
                       check=True, capture_output=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.email", "test@example.invalid"],
                       check=True, capture_output=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.name", "bmoi test"],
                       check=True, capture_output=True)

    def start_watch(self, binary: Path, *args: str) -> subprocess.Popen:
        return subprocess.Popen([str(binary), *args], cwd=self.home, env=self.env(),
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True)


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


def wait_until(predicate, timeout: float = 20.0, interval: float = 0.1) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


def stop_watch(proc: subprocess.Popen) -> tuple[str, str]:
    if proc.poll() is None:
        proc.terminate()
    try:
        return proc.communicate(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        return proc.communicate()


@contextlib.contextmanager
def watching(sandbox: Sandbox, bmoi: Path):
    proc = sandbox.start_watch(bmoi, "watch")
    try:
        time.sleep(0.5)  # the first scan is the baseline
        yield proc
    finally:
        stop_watch(proc)


# The list is the only source of truth: no external process may list the repo.
def test_chezmoi_is_absent_from_the_sandbox_path(sandbox, bmoi):
    assert shutil.which("chezmoi", path=str(sandbox.bin)) is None
    sandbox.source("dot_plain", "plain\n")
    expect(sandbox.run(bmoi), 0)
    assert sandbox.live(".plain").read_text() == "plain\n"


def test_a_present_chezmoi_is_never_called(sandbox, bmoi):
    poisoned = sandbox.bin / "chezmoi"
    poisoned.write_text(f'#!/bin/sh\nprintf "chezmoi:%s\\n" "$*" >> "{sandbox.log}"\nexit 97\n')
    poisoned.chmod(0o755)
    sandbox.source("dot_plain", "plain\n")
    proc = sandbox.run(bmoi)
    expect(proc, 0, "bmoi must not call chezmoi at runtime")
    assert sandbox.log.read_text() == ""
    assert sandbox.live(".plain").read_text() == "plain\n"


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
    expect(proc, 0, "an empty repo file is never created")
    assert not sandbox.live(".empty").exists()
    assert UPDATED not in proc.stdout.lower()
    assert_checked(proc)


def test_unlisted_repo_file_is_ignored(sandbox, bmoi):
    sandbox.source("dot_listed", "listed\n")
    sandbox.source("dot_hidden", "hidden\n", listed=False)
    proc = sandbox.run(bmoi)
    expect(proc, 0)
    assert not sandbox.live(".hidden").exists()
    assert ".hidden" not in proc.stdout


def test_unlisted_live_file_is_left_alone(sandbox, bmoi):
    sandbox.source("dot_listed", "listed\n")
    live = sandbox.write_live(".mine", "mine\n")
    proc = sandbox.run(bmoi)
    expect(proc, 0)
    assert live.read_text() == "mine\n"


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


# Row 7: live file is empty, with a record that it held the repo bytes.
def test_row7_empty_live_file_with_a_record_is_refilled(sandbox, bmoi):
    sandbox.source("dot_refill", "content\n")
    expect(sandbox.run(bmoi), 0)
    live = sandbox.live(".refill")
    live.write_text("")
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


# Row 10: live was edited.
def test_row10_live_edit_is_imported_with_backup_and_no_rename(sandbox, bmoi):
    source = sandbox.source("dot_reviewed", "repo version\n")
    expect(sandbox.run(bmoi), 0)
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


# A differing file with no saved record is never guessed to be a live edit.
def test_differing_live_without_a_record_is_kept_without_writes(sandbox, bmoi):
    source = sandbox.source("dot_careful", "repo version\n")
    live = sandbox.write_live(".careful", "live version\n")
    first = sandbox.run(bmoi)
    expect(first, 3, "no record means the live bytes may not win")
    assert LEFT_ALONE in first.stdout and ".careful" in first.stdout
    assert source.read_text() == "repo version\n"
    assert live.read_text() == "live version\n"
    assert sandbox.backups() == []
    second = sandbox.run(bmoi)
    expect(second, 3, "a retry must not invent a baseline")
    assert source.read_text() == "repo version\n"
    assert live.read_text() == "live version\n"
    assert sandbox.backups() == []


def test_empty_live_without_a_record_is_kept_without_writes(sandbox, bmoi):
    source = sandbox.source("dot_careful", "repo version\n")
    live = sandbox.write_live(".careful", "")
    first = sandbox.run(bmoi)
    expect(first, 3, "an empty live file with no record is still an edit")
    assert LEFT_ALONE in first.stdout and ".careful" in first.stdout
    assert live.read_text() == ""
    assert source.read_text() == "repo version\n"
    second = sandbox.run(bmoi)
    expect(second, 3, "no implicit baseline across retries")
    assert live.read_text() == ""


def test_identical_live_without_a_record_establishes_the_baseline(sandbox, bmoi):
    source = sandbox.source("dot_twin", "same\n")
    live = sandbox.write_live(".twin", "same\n")
    expect(sandbox.run(bmoi), 0)
    assert live.read_text() == "same\n"
    source.write_text("next\n")
    proc = sandbox.run(bmoi)
    expect(proc, 0, "a baseline recorded from equal bytes must let the repo win")
    assert live.read_text() == "next\n"


def test_missing_live_is_created_even_without_state(sandbox, bmoi):
    sandbox.source("dot_new", "new\n")
    expect(sandbox.run(bmoi), 0)
    assert sandbox.live(".new").read_text() == "new\n"


def test_a_missing_state_file_does_not_turn_drift_into_an_import(sandbox, bmoi):
    source = sandbox.source("dot_guarded", "repo version\n")
    expect(sandbox.run(bmoi), 0)
    live = sandbox.write_live(".guarded", "edited live\n")
    sandbox.state_file().unlink()
    proc = sandbox.run(bmoi)
    expect(proc, 3, "without records nothing may be written")
    assert source.read_text() == "repo version\n"
    assert live.read_text() == "edited live\n"
    assert sandbox.backups() == []
    expect(sandbox.run(bmoi), 3, "the retry must not invent a baseline")
    assert live.read_text() == "edited live\n"


def test_a_corrupt_state_file_is_moved_aside_and_drift_is_kept(sandbox, bmoi):
    source = sandbox.source("dot_guarded", "repo version\n")
    expect(sandbox.run(bmoi), 0)
    live = sandbox.write_live(".guarded", "edited live\n")
    sandbox.state_file().write_text('{"version": 1, "entries": [')
    proc = sandbox.run(bmoi)
    expect(proc, 3)
    assert source.read_text() == "repo version\n"
    assert live.read_text() == "edited live\n"
    assert (sandbox.state / "bmoi" / "state.json.bad").is_file()


def test_a_state_file_from_the_previous_build_still_supplies_records(sandbox, bmoi):
    source = sandbox.source("dot_legacy", "first\n")
    expect(sandbox.run(bmoi), 0)
    state = json.loads(sandbox.state_file().read_text())
    assert state["records"], "the baseline run must record the live bytes"
    for record in state["records"]:
        record["rendered"] = "old-render"
    sandbox.state_file().write_text(json.dumps(state))
    source.write_text("second\n")
    proc = sandbox.run(bmoi)
    expect(proc, 0, "an old state file must still decide from its records")
    assert sandbox.live(".legacy").read_text() == "second\n"
    assert "no saved record" not in proc.stdout


# Folders are only created for files.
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
    sandbox.write_live(".empty", "")
    sandbox.source("dot_empty", "repo\n")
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
def test_second_run_makes_no_changes(sandbox, bmoi):
    sandbox.source("dot_steady", "steady\n")
    first = sandbox.run(bmoi)
    expect(first, 0)
    before = tree(sandbox.repo)
    second = sandbox.run(bmoi)
    expect(second, 0)
    assert UPDATED not in second.stdout.lower()
    assert tree(sandbox.repo) == before
    assert_checked(second)


# Two runs at once.
def test_two_runs_at_once_leave_a_usable_state(sandbox, bmoi):
    sandbox.source("dot_race", "raced\n")
    env = sandbox.env()
    first = subprocess.Popen([str(bmoi)], cwd=sandbox.home, env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    second = subprocess.Popen([str(bmoi)], cwd=sandbox.home, env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    first_out, first_err = first.communicate(timeout=60)
    second_out, second_err = second.communicate(timeout=60)
    for proc, out, err in ((first, first_out, first_err), (second, second_out, second_err)):
        assert proc.returncode == 0 or "lock" in (out + err).lower(), \
            f"concurrent run exit={proc.returncode}\nstdout={out}\nstderr={err}"
    assert sandbox.live(".race").read_text() == "raced\n"
    state = json.loads(sandbox.state_file().read_text())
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
    expect(proc, 0, "bmoi runs no child process, so a dead working folder must not matter")
    assert sandbox.live(".workdir").read_text() == "needs write\n"


# File contents never reach the output.
def test_file_contents_are_never_printed(sandbox, bmoi):
    token = "PRIVATE-LIVE-TOKEN-3f9a"
    source = sandbox.source("private_dot_secret", "repo default\n", mode=0o600)
    sandbox.write_live(".secret", f"{token}\n", mode=0o600)
    proc = sandbox.run(bmoi)
    expect(proc, 3)
    streams = proc.stdout + proc.stderr
    assert token not in streams, f"file contents leaked: {streams!r}"
    assert ".secret" in proc.stdout
    assert source.read_text() == "repo default\n"
    assert sandbox.live(".secret").read_text() == f"{token}\n"


# Usage, help and plain output.
def test_usage_help_and_plain_output(sandbox, bmoi):
    helped = sandbox.run(bmoi, "--help")
    expect(helped, 0)
    assert "usage: bmoi" in helped.stdout and "--repo" in helped.stdout
    assert "--adopt" in helped.stdout
    unknown = sandbox.run(bmoi, "--bogus")
    expect(unknown, 2, "an unknown flag is a usage error")
    assert "unknown option" in (unknown.stdout + unknown.stderr)
    sandbox.source("dot_plain", "plain\n")
    plain = sandbox.run(bmoi, "--plain", CLI_PLAIN="1")
    expect(plain, 0)
    assert plain.stdout.isascii() and plain.stderr.isascii()
    assert sandbox.live(".plain").read_text() == "plain\n"


# Where the dotfiles folder comes from: --repo, then the config file.
def test_repo_flag_wins_over_the_config_file(sandbox, bmoi):
    other = sandbox.root / "other"
    other.mkdir()
    (other / "sync-paths").write_text(json.dumps(HEADER) + "\n")
    sandbox.set_repo_config(other)
    sandbox.source("dot_pick", "pick\n")
    proc = sandbox.run(bmoi, "--repo", str(sandbox.repo))
    expect(proc, 0)
    assert sandbox.live(".pick").read_text() == "pick\n"
    without = sandbox.run(bmoi)
    expect(without, 1, "the empty config repo has no sync list")
    assert "sync-paths" in without.stderr


def test_repo_flag_equals_spelling(sandbox, bmoi):
    sandbox.set_repo_config(sandbox.root / "missing")
    sandbox.source("dot_pick", "pick\n")
    proc = sandbox.run(bmoi, f"--repo={sandbox.repo}")
    expect(proc, 0)
    assert sandbox.live(".pick").read_text() == "pick\n"


def test_repo_flag_without_a_folder_is_a_usage_error(sandbox, bmoi):
    proc = sandbox.run(bmoi, "--repo")
    expect(proc, 2)
    assert "needs a folder" in proc.stderr


def test_no_repo_names_the_flag_and_the_config_file(sandbox, bmoi):
    sandbox.config_path.unlink()
    sandbox.source("dot_pick", "pick\n")
    proc = sandbox.run(bmoi)
    expect(proc, 1, "with no repo set bmoi must fail clearly")
    assert "--repo" in proc.stderr and "config.toml" in proc.stderr
    assert not sandbox.live(".pick").exists()


def test_config_comments_and_single_quotes_are_accepted(sandbox, bmoi):
    sandbox.set_config(f"# my dots\n  repo = '{sandbox.repo}'  # where\n")
    sandbox.source("dot_pick", "pick\n")
    expect(sandbox.run(bmoi), 0)
    assert sandbox.live(".pick").read_text() == "pick\n"


def test_the_default_config_folder_is_used_when_xdg_is_unset(sandbox, bmoi):
    cfg = sandbox.home / ".config" / "bmoi" / "config.toml"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(f'repo = "{sandbox.repo}"\n')
    sandbox.config_path.unlink()
    sandbox.source("dot_pick", "pick\n")
    proc = sandbox.run(bmoi, XDG_CONFIG_HOME="")
    expect(proc, 0)
    assert sandbox.live(".pick").read_text() == "pick\n"


# The sync-paths contract: exact JSON lines, default deny, no globs.
def test_catalog_header_must_deny_by_default(sandbox, bmoi):
    sandbox.set_catalog_text('{"format": "exact-allowlist"}\n')
    proc = sandbox.run(bmoi)
    expect(proc, 1)
    assert "sync-paths" in proc.stderr and "default" in proc.stderr


def test_catalog_header_must_name_the_exact_allowlist_format(sandbox, bmoi):
    sandbox.set_catalog_text('{"default": "deny", "format": "glob"}\n')
    proc = sandbox.run(bmoi)
    expect(proc, 1)
    assert "format" in proc.stderr


def test_catalog_first_line_must_be_an_object(sandbox, bmoi):
    sandbox.set_catalog_text("[]\n")
    proc = sandbox.run(bmoi)
    expect(proc, 1)
    assert "sync-paths" in proc.stderr and "line 1" in proc.stderr


def test_a_missing_catalog_is_an_error(sandbox, bmoi):
    (sandbox.repo / "sync-paths").unlink()
    proc = sandbox.run(bmoi)
    expect(proc, 1)
    assert "sync-paths" in proc.stderr


def test_absent_catalog_entries_are_skipped_without_deletes(sandbox, bmoi):
    sandbox.source("dot_ok", "ok\n", listed=False)
    sandbox.catalog("dot_missing", "gone/dot_also", "dot_ok")
    proc = sandbox.run(bmoi)
    expect(proc, 0)
    assert sandbox.live(".ok").read_text() == "ok\n"
    assert not sandbox.live(".missing").exists()


@pytest.mark.parametrize("entry,reason", [
    ("/etc/passwd", "absolute"),
    ("../escape", "dot path component"),
    ("dot_config/../../x", "dot path component"),
    ("a/./b", "dot path component"),
    ("", "empty path component"),
    ("dot_config//x", "empty path component"),
    ("dot_dir/", "empty path component"),
])
def test_catalog_rejects_unsafe_paths(sandbox, bmoi, entry, reason):
    sandbox.set_catalog_text(json.dumps(HEADER) + "\n" + json.dumps(entry) + "\n")
    proc = sandbox.run(bmoi)
    expect(proc, 1)
    assert reason in proc.stderr


def test_catalog_rejects_duplicate_targets(sandbox, bmoi):
    sandbox.source("dot_dup", "a\n", listed=False)
    sandbox.source("private_dot_dup", "b\n", listed=False)
    sandbox.catalog("dot_dup", "private_dot_dup")
    proc = sandbox.run(bmoi)
    expect(proc, 1)
    assert "duplicates" in proc.stderr and "dot_dup" in proc.stderr
    assert not sandbox.live(".dup").exists()


def test_template_renders_with_builtins_and_typed_data(sandbox, bmoi):
    source = sandbox.source(
        "dot_x.tmpl",
        "{{ .chezmoi.hostname }} {{ if .gui }}on{{ else }}off{{ end }} "
        "{{ .count }} {{ if .flag }}yes{{ else }}no{{ end }}\n",
        listed=False,
    )
    sandbox.catalog("dot_x.tmpl")
    sandbox.set_config(
        f'repo = "{sandbox.repo}"\n'
        "[data]\n"
        'hostname = "nzxt"\n'
        "gui = true\n"
        "count = 7\n"
        "flag = false\n"
    )
    proc = sandbox.run(bmoi, "--adopt")
    expect(proc, 0)
    live = sandbox.live(".x")
    assert live.read_text() == f"{KERNEL_HOST} on 7 no\n"
    assert source.read_text().startswith("{{ .chezmoi.hostname }}")
    state = json.loads(sandbox.state_file().read_text())
    assert any(entry["kind"] == "Template" for entry in state["entries"])

    # Editing the config data changes the rendered source and re-renders live.
    sandbox.set_config(
        f'repo = "{sandbox.repo}"\n'
        "[data]\n"
        'hostname = "nzxt"\n'
        "gui = false\n"
        "count = 8\n"
        "flag = true\n"
    )
    proc = sandbox.run(bmoi)
    expect(proc, 0)
    assert live.read_text() == f"{KERNEL_HOST} off 8 yes\n"


def test_template_live_edit_is_kept_and_never_imported(sandbox, bmoi):
    source = sandbox.source(
        "dot_x.tmpl",
        "{{ .chezmoi.hostname }} {{ if .gui }}on{{ else }}off{{ end }}\n",
        listed=False,
    )
    sandbox.catalog("dot_x.tmpl")
    sandbox.set_config(f'repo = "{sandbox.repo}"\n[data]\nhostname = "nzxt"\ngui = true\n')
    expect(sandbox.run(bmoi, "--adopt"), 0)
    live = sandbox.live(".x")
    assert live.read_text() == f"{KERNEL_HOST} on\n"
    original = source.read_text()
    live.write_text("manual live edit\n")
    proc = sandbox.run(bmoi)
    expect(proc, 3, "a template live edit must be left alone")
    assert LEFT_ALONE in proc.stdout and ".x" in proc.stdout
    assert "live file is not template source" in proc.stdout
    assert live.read_text() == "manual live edit\n"
    assert source.read_text() == original
    assert sandbox.backups() == []


def test_template_fault_fails_only_its_own_file(sandbox, bmoi):
    sandbox.source("dot_good.tmpl", "{{ .chezmoi.os }}\n", listed=False)
    sandbox.source("dot_bad.tmpl", "{{ .missing }}\n", listed=False)
    sandbox.catalog("dot_good.tmpl", "dot_bad.tmpl")
    proc = sandbox.run(bmoi, "--adopt")
    expect(proc, 1, "one bad template must not stop the rest")
    assert sandbox.live(".good").read_text() == "linux\n"
    assert not sandbox.live(".bad").exists()
    assert "dot_bad.tmpl" in proc.stdout
    assert "missing" in proc.stdout


def test_adopt_backs_up_a_differing_live_file_before_overwrite(sandbox, bmoi):
    source = sandbox.source("dot_plain", "repo version\n")
    live = sandbox.write_live(".plain", "pre-existing live\n")
    kept = sandbox.run(bmoi)
    expect(kept, 3, "without --adopt a no-baseline difference stays put")
    assert live.read_text() == "pre-existing live\n"
    assert sandbox.backups() == []

    adopted = sandbox.run(bmoi, "--adopt")
    expect(adopted, 0, "--adopt overwrites after backup")
    assert live.read_text() == "repo version\n"
    assert any(path.read_bytes() == b"pre-existing live\n" for path in sandbox.backups()), \
        "the overwritten live bytes must be backed up"
    assert source.read_text() == "repo version\n"

    # Later runs use the recorded baseline normally.
    source.write_text("repo next\n")
    expect(sandbox.run(bmoi), 0)
    assert live.read_text() == "repo next\n"


def test_malformed_config_data_fails(sandbox, bmoi):
    sandbox.source("dot_plain", "plain\n")
    sandbox.set_config(f'repo = "{sandbox.repo}"\n[data]\ngui = maybe\n')
    proc = sandbox.run(bmoi)
    expect(proc, 1)
    assert "config.toml" in proc.stderr and "line 3" in proc.stderr
    assert not sandbox.live(".plain").exists()


def test_watch_template_data_edit_rerenders(sandbox, bmoi):
    sandbox.git_init()
    sandbox.source("dot_x.tmpl", "{{ if .gui }}on{{ else }}off{{ end }}\n", listed=False)
    sandbox.catalog("dot_x.tmpl")
    sandbox.set_config(f'repo = "{sandbox.repo}"\n[data]\ngui = true\n')
    expect(sandbox.run(bmoi, "--adopt"), 0)
    assert sandbox.live(".x").read_text() == "on\n"
    with watching(sandbox, bmoi):
        sandbox.set_config(f'repo = "{sandbox.repo}"\n[data]\ngui = false\n')
        assert wait_until(lambda: sandbox.live(".x").read_text() == "off\n"), \
            "a config data edit must trigger a re-render while watching"


def test_catalog_rejects_unknown_unsupported_attributes(sandbox, bmoi):
    sandbox.source("encrypted_dot_vault.age", "ciphertext\n", listed=False)
    sandbox.catalog("encrypted_dot_vault.age")
    proc = sandbox.run(bmoi)
    expect(proc, 1)
    assert "unsupported" in proc.stderr and "encrypted_dot_vault.age" in proc.stderr


def test_catalog_rejects_a_symlinked_parent(sandbox, bmoi):
    outside = sandbox.root / "outside"
    outside.mkdir()
    (outside / "x").write_text("x\n")
    (sandbox.repo / "dot_link").symlink_to(outside)
    sandbox.catalog("dot_link/x")
    proc = sandbox.run(bmoi)
    expect(proc, 1)
    assert "symlink" in proc.stderr
    assert not sandbox.live(".link/x").exists()


def test_catalog_rejects_a_folder_entry(sandbox, bmoi):
    (sandbox.repo / "dot_folder").mkdir()
    sandbox.catalog("dot_folder")
    proc = sandbox.run(bmoi)
    expect(proc, 1)
    assert "not a file" in proc.stderr


def test_catalog_json_escapes_carry_a_newline_in_a_name(sandbox, bmoi):
    name = "dot_config/dot_weird\nname"
    sandbox.source(name, "newline\n", listed=False)
    sandbox.catalog(name)
    expect(sandbox.run(bmoi), 0)
    live = sandbox.live(".config/.weird\nname")
    assert live.is_file() and live.read_text() == "newline\n"


# `bmoi watch`: a 2-second scan and a 300 ms quiet window, under the state lock.
def test_watch_repo_edit_reaches_home(sandbox, bmoi):
    sandbox.git_init()
    source = sandbox.source("dot_flow", "one\n")
    with watching(sandbox, bmoi):
        time.sleep(0.2)
        source.write_text("two\n")
        assert wait_until(lambda: sandbox.live(".flow").is_file()
                          and sandbox.live(".flow").read_text() == "two\n"), \
            "a repo edit must reach the live file"


def test_watch_live_edit_reaches_repo(sandbox, bmoi):
    sandbox.git_init()
    source = sandbox.source("dot_flow", "one\n")
    expect(sandbox.run(bmoi), 0)
    with watching(sandbox, bmoi):
        sandbox.write_live(".flow", "edited\n")
        assert wait_until(lambda: source.read_text() == "edited\n"), \
            "a live edit must reach the repo"


def test_watch_both_edited_keeps_live_and_backs_up_repo(sandbox, bmoi):
    sandbox.git_init()
    source = sandbox.source("dot_both", "base\n")
    expect(sandbox.run(bmoi), 0)
    with watching(sandbox, bmoi):
        source.write_text("repo edit\n")
        sandbox.write_live(".both", "live edit\n")
        assert wait_until(lambda: source.read_text() == "live edit\n"), \
            "the live edit must win"
        assert any(path.read_bytes() == b"repo edit\n" for path in sandbox.backups()), \
            "the overwritten repo bytes must be backed up"
        assert sandbox.live(".both").read_text() == "live edit\n"


def test_watch_pauses_off_main_and_changes_nothing_live(sandbox, bmoi):
    sandbox.git_init()
    source = sandbox.source("dot_branch", "main\n")
    sandbox.source("dot_sentinel", "sentinel\n")
    subprocess.run(["git", "-C", str(sandbox.repo), "add", "-A"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(sandbox.repo), "commit", "-qm", "base"], check=True, capture_output=True)
    expect(sandbox.run(bmoi), 0)
    assert sandbox.live(".branch").read_text() == "main\n"
    with watching(sandbox, bmoi):
        subprocess.run(["git", "-C", str(sandbox.repo), "checkout", "-q", "-b", "other"],
                       check=True, capture_output=True)
        source.write_text("other\n")
        time.sleep(3.0)
        assert sandbox.live(".branch").read_text() == "main\n", \
            "an off-main repo must not reach the live file"


def test_watch_ten_quick_saves_end_matching(sandbox, bmoi):
    sandbox.git_init()
    source = sandbox.source("dot_quick", "v0\n")
    with watching(sandbox, bmoi):
        for i in range(10):
            source.write_text(f"v{i}\n")
            time.sleep(0.05)
        assert wait_until(lambda: sandbox.live(".quick").is_file()
                          and sandbox.live(".quick").read_text() == "v9\n"), \
            "the quiet window must settle on the last save"


def test_watch_sigterm_exits_zero(sandbox, bmoi):
    sandbox.git_init()
    sandbox.source("dot_watch", "x\n")
    proc = sandbox.start_watch(bmoi, "watch")
    try:
        time.sleep(0.6)
        assert proc.poll() is None, "watch must still be running"
    finally:
        out, err = stop_watch(proc)
    assert proc.returncode == 0, f"SIGTERM must exit 0: {out}\n{err}"


def test_watch_usage_errors(sandbox, bmoi):
    for args, note in ((("watch", "--dry-run"), "--dry-run"),
                       (("watch", ".x"), "PATH")):
        proc = sandbox.run(bmoi, *args)
        expect(proc, 2, note)


# A credential shape is never copied from live into the repo.
def test_token_in_a_live_file_is_kept(sandbox, bmoi):
    # Assembled from pieces so this test's own source does not read as a credential.
    token = "gh" + "p_abcdefghijklmnopqrs" + "tuvwxyz0123456789"
    source = sandbox.source("dot_secretish", "repo version\n")
    expect(sandbox.run(bmoi), 0)
    live = sandbox.write_live(".secretish", f"token = {token}\n")
    proc = sandbox.run(bmoi)
    expect(proc, 3, "a token-shaped live edit must be refused")
    assert LEFT_ALONE in proc.stdout and ".secretish" in proc.stdout
    assert "GitHub token" in proc.stdout
    assert token not in proc.stdout + proc.stderr
    assert source.read_text() == "repo version\n"
    assert live.read_text() == f"token = {token}\n"
    assert sandbox.backups() == []


# sync-paths is reloaded while watching, without a restart.
def test_watch_reloads_a_new_catalog_entry(sandbox, bmoi):
    sandbox.git_init()
    sandbox.source("dot_keep", "keep\n")
    with watching(sandbox, bmoi):
        sandbox.source("dot_new", "new\n", listed=False)
        sandbox.catalog("dot_new")
        assert wait_until(lambda: sandbox.live(".new").is_file()
                          and sandbox.live(".new").read_text() == "new\n"), \
            "a newly listed source must reach the live file without a restart"


def test_watch_reloads_a_removed_catalog_entry(sandbox, bmoi):
    sandbox.git_init()
    kept = sandbox.source("dot_keep", "keep\n")
    removed = sandbox.source("dot_gone", "gone\n")
    expect(sandbox.run(bmoi), 0)
    with watching(sandbox, bmoi):
        sandbox.uncatalog("dot_gone")
        time.sleep(3.0)  # one reload tick plus the quiet window
        sandbox.write_live(".gone", "edited live\n")
        time.sleep(4.0)  # two more scans with the entry gone
        assert kept.read_text() == "keep\n"
        assert removed.read_text() == "gone\n", \
            "a removed catalog line must stop watching that live file"
        assert sandbox.live(".gone").read_text() == "edited live\n"

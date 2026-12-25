# Ubuntu install script

## Purpose

One opinionated, one-shot Ubuntu bootstrap for Kevin's own machines: install the
build/runtime dependencies, build `bmoi`, apply the `linux-config` dotfiles, make
`fish` the login shell, generate the aliases and put `~/scripts` on `PATH`.

Not a general-purpose installer. It overwrites existing files (`chezmoi apply
--force`), assumes exactly one human user with `sudo`, and does no multi-user or
distro branching beyond refusing non-Ubuntu hosts.

## Scope

- `scripts/install`: bash installer with `--dry-run`, `--yes`, `--no-*` skip
  flags, `--plain`, `--quiet`, `--json`.
- `docs/cli-setup.md`: what the current CLI setup actually is, and the install
  and rerun path.
- `tests/test_install.py`: fast CLI contract tests plus an opt-in Docker e2e that
  creates a throwaway Ubuntu user and checks the login shell, fish abbreviations,
  `PATH` entries, `bmoi` binary and seeded state.

## Decisions

- Bootstrap copies come from `chezmoi apply`, because `bmoi` deliberately leaves
  live files alone when it has no baseline. `bmoi` then seeds its record from the
  now-identical live files and keeps syncing via the systemd user unit.
- Blood 0.0.22 tarball is checksum-verified against the release `SHA256SUMS.txt`;
  `BLOOD_TARBALL` plus `BLOOD_SHA256` supports cached or offline installs.
- Packages are a small fixed apt set plus the official chezmoi installer; the
  `txt/ubuntu` package dumps stay as a record, not an install input.
- GUI vs headless needs no flag: the fixed package set is headless-safe.
- The Docker e2e feeds the installer a cached Blood tarball and a local bare
  dotfiles clone, because container GitHub downloads are too slow to test.

## Checks

- [x] `scripts/install --help` exits 0
- [x] unknown flag exits 2
- [x] `--dry-run --plain` is glyph-free, `--dry-run --json` parses
- [x] real dry run on this machine names every phase and changes nothing
- [x] Docker e2e: temp user ends with `/usr/bin/fish`, `lc` abbreviation and
  `~/scripts` on `PATH`

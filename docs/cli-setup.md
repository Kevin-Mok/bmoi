# CLI Setup

This document records the CLI setup on this machine and how to rebuild it from
nothing. The short version: one `curl | bash` run installs the packages, builds
`bmoi`, applies the `linux-config` dotfiles with `chezmoi`, makes `fish` the login
shell, generates the aliases, and seeds the ongoing `bmoi` sync. Two manual steps
stay manual on purpose: entering the sudo password once, and logging out to pick
up the new login shell.

## Layers

| Layer | What it is | Where it comes from |
| --- | --- | --- |
| Login shell | `fish` at `/usr/bin/fish` | apt package `fish`, `chsh`/`usermod` |
| Shell config | `~/.config/fish/config.fish` and `functions/` | `linux-config` `dot_config/fish/` via chezmoi |
| Aliases | fish abbreviations in `~/.config/fish/key_abbr.fish` | `sync-shortcuts` from `~/aliases/key_*` |
| Script paths | `~/scripts`, `~/scripts/colors`, `~/.local/bin` on `PATH` | `config.fish` exports, chezmoi maps `scripts/` to `~/scripts` |
| Dotfile source | `~/linux-config` (Git: `Kevin-Mok/ai-cli-workflow`) | git clone |
| Bootstrap apply | `chezmoi apply --force` (templates, file names, links) | chezmoi from `get.chezmoi.io` |
| Ongoing sync | `bmoi watch`, exact allowlist from `sync-paths` | `bmoi` built from `~/coding/bmoi`, systemd user unit |
| AI instructions | `~/.codex/AGENTS.md`, `~/.agents/skills/`, `~/.claude/skills/` | dotfiles plus `link-claude-skills` / `setup-dotfiles` |
| Build tool | Blood 0.0.22 plus `clang-19`, `lld-19` | release tarball in `~/.blood`, apt |
| Package record | `linux-config/txt/ubuntu/*.txt` | record only, not an install input |

## Why chezmoi first, then bmoi

`bmoi` refuses to overwrite a live file when it has no baseline: with no record it
reports the difference and leaves both sides alone. That is the right rule for
running day to day, but it means a fresh machine cannot be bootstrapped with
`bmoi` alone. The installer therefore runs `chezmoi apply --force` for the first
copy, then runs `bmoi --repo ~/linux-config` once so every managed file gets a
record while the two sides are identical. From then on `bmoi-watch.service`
keeps them in step without chezmoi.

## Current values

Observed on Ubuntu 24.04 (`noble`), 2026-12-25:

- Login shell: `/usr/bin/fish` (`fish 3.7.0`).
- `PATH` adds `~/.local/bin`, `~/scripts`, `~/scripts/colors`, `~/go/bin`,
  `~/.bun/bin`, `~/.fnm/current/bin`, `~/miniconda3/bin`, the Android SDK tools
  and the fnm node 22.15.0 install, among other toolchains.
- Aliases: `~/aliases/key_dirs`, `key_files`, `key_aliases` are templates; the
  generator writes fish, bash and ranger forms.
- `~/scripts` is a real directory copied by chezmoi, not a symlink, so the
  systemd units can use `%h/scripts/...` paths.
- User units: `bmoi-watch.service` and `bmoi-watch-healthcheck.timer`,
  `fish-startup-guard.timer`.
- `bmoi` state and backups: `~/.local/state/bmoi/`.

## Fresh machine: one command

As the normal user (not root), on Ubuntu, with a sudo password:

```sh
curl -fsSL https://raw.githubusercontent.com/Kevin-Mok/bmoi/main/scripts/install | bash
```

Flags pass through `bash -s --`:

```sh
curl -fsSL https://raw.githubusercontent.com/Kevin-Mok/bmoi/main/scripts/install | bash -s -- --dry-run
```

Or from a checkout, which is the same script:

```sh
~/coding/bmoi/scripts/install
```

The installer is opinionated and single-user. It overwrites live files with the
dotfiles copy, installs a fixed apt set, uses the Blood 0.0.22 release, and
clones both repositories over HTTPS. Use `--dry-run` to see the plan,
`--yes` for passwordless automation, and `--no-ai`, `--no-services`, `--no-shell`
or `--no-dotfiles` to skip a phase.

## What the installer does, in order

1. Preflight: Ubuntu only, refuses root, authenticates sudo once and keeps the
   timestamp fresh while it runs.
2. Packages: `git curl ca-certificates build-essential clang-19 lld-19 fish
   python3 python3-venv unzip`, then chezmoi from `get.chezmoi.io` into
   `~/.local/bin`.
3. Blood 0.0.22: download, verify against the release `SHA256SUMS.txt`, install
   to `~/.blood/toolchains/v0.0.22`, link `~/.blood/bin`. Set `BLOOD_TARBALL`
   (and `BLOOD_SHA256`) to install from a cached or offline tarball instead.
4. Checkouts: `~/coding/bmoi` and `~/linux-config`, shallow clone on first run,
   fast-forward only when the checkout is clean.
5. Build: `~/coding/bmoi/scripts/build` installs `~/.local/bin/bmoi`.
6. Dotfiles: write `~/.config/chezmoi/chezmoi.toml` if missing (GUI detected,
   placeholder mail and calendar data), then `chezmoi apply --force`.
7. Home paths: the tracked source is published with `/home/example` and
   `example-user` placeholders; rewrite those to the real home and user in the
   applied shell, alias, script and tool config. Markdown docs, `sources.json`
   and `sanitize-public-tree` keep the placeholder on purpose (examples and the
   scrub pattern).
8. Aliases: `~/scripts/sync-shortcuts` and `~/scripts/link-claude-skills`.
9. AI setup: `~/scripts/setup-dotfiles` (plugins, skills, Context Mode; skip with
   `--no-ai`).
10. Shell: add fish to `/etc/shells` and set it as the login shell.
11. Sync: write `~/.config/bmoi/config.toml`, seed the bmoi record.
12. Services: `loginctl enable-linger`, enable `bmoi-watch.service`.

## Manual steps after it finishes

- Log out and back in (or start a new login shell) so fish is the shell your
  terminal starts. Until then the current shell keeps running.
- Replace the placeholder mail and calendar values in
  `~/.config/chezmoi/chezmoi.toml` with real ones, then rerun `chezmoi apply`.
- Sign in to the tools that need credentials (`codex login`, Claude Code,
  `gh auth login`); those are secrets and are never automated.
- On a desktop, install the GUI applications separately; this installer is
  headless-safe and does not install desktop packages.

## Verifying a real install

The Docker e2e creates a temporary user in a throwaway `ubuntu:24.04` container
and proves the login shell, abbreviations, `PATH`, `AGENTS.md`, skills and bmoi
state:

```sh
BMOI_E2E=1 python3 -m pytest tests/test_install.py -v
```

Manual checks on the machine itself:

```sh
getent passwd "$USER" | cut -d: -f7
fish -ic 'abbr --show' | grep -E "^abbr .* lc "
fish -ic 'echo $PATH'
test -f ~/.codex/AGENTS.md && test -f ~/.agents/skills/cli-output/SKILL.md
```

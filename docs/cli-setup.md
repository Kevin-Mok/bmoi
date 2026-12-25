# CLI Setup

This document records the CLI setup on this machine and how to rebuild it from
nothing. The short version: one `curl | bash` run installs the packages, builds
`bmoi`, applies the `linux-config` dotfiles with `bmoi --adopt`, makes `fish`
the login shell, generates the aliases, and starts the ongoing `bmoi` sync. Two manual steps
stay manual on purpose: entering the sudo password once, and logging out to pick
up the new login shell.

## Layers

| Layer | What it is | Where it comes from |
| --- | --- | --- |
| Login shell | `fish` at `/usr/bin/fish` | apt package `fish`, `chsh`/`usermod` |
| Shell config | `~/.config/fish/config.fish` and `functions/` | `linux-config` `dot_config/fish/`, rendered by bmoi |
| Aliases | fish abbreviations in `~/.config/fish/key_abbr.fish` | `sync-shortcuts` from `~/aliases/key_*` |
| Script paths | `~/scripts`, `~/scripts/colors`, `~/.local/bin` on `PATH` | `config.fish` exports, bmoi maps `scripts/` to `~/scripts` |
| Dotfile source | `~/linux-config` (Git: `Kevin-Mok/ai-cli-workflow`) | git clone |
| Bootstrap apply | `bmoi --adopt` (templates, file names, links, backups) | `bmoi` built from `~/coding/bmoi` |
| Template data | `[data]` in `~/.config/bmoi/config.toml` | installer writes placeholders; you fill the private values |
| AI instructions | `~/.codex/AGENTS.md`, `~/.agents/skills/`, `~/.claude/skills/` | dotfiles plus `link-claude-skills` / `setup-dotfiles` |
| Build tool | Blood 0.0.22 plus `clang-19`, `lld-19` | release tarball in `~/.blood`, apt |
| Package record | `linux-config/txt/ubuntu/*.txt` | record only, not an install input |

## Why `--adopt` only on the first run

`bmoi` refuses to overwrite a live file when it has no baseline: with no record it
reports the difference and leaves both sides alone. That is the right rule for
running day to day, but it means a fresh machine cannot be bootstrapped without
one explicit first copy. `bmoi --adopt` is that copy: it backs up the existing
live file, writes the repo (rendered template) version, and records the hash.
`bmoi-watch.service` then keeps them in step. A rerun uses a normal `bmoi` run,
never `--adopt`, so live edits stay live.

## Current values

Observed on Ubuntu 24.04 (`noble`), 2026-12-25:

- Login shell: `/usr/bin/fish` (`fish 3.7.0`).
- `PATH` adds `~/.local/bin`, `~/scripts`, `~/scripts/colors`, `~/go/bin`,
  `~/.bun/bin`, `~/.fnm/current/bin`, `~/miniconda3/bin`, the Android SDK tools
  and the fnm node 22.15.0 install, among other toolchains.
- Aliases: `~/aliases/key_dirs`, `key_files`, `key_aliases` are templates; the
  generator writes fish, bash and ranger forms.
- `~/scripts` is a real directory copied by bmoi, not a symlink, so the
  systemd units can use `%h/scripts/...` paths.
- User units: `bmoi-watch.service` and `bmoi-watch-healthcheck.timer`,
  `fish-startup-guard.timer`.
- `bmoi` state and backups: `~/.local/state/bmoi/`.

## Fresh machine: one command

As the normal user (not root), on Ubuntu, with a sudo password:

```sh
curl -fsSL https://raw.githubusercontent.com/Kevin-Mok/bmoi/main/scripts/install | bash
```

Pass a dotfiles repo as the one positional argument, or nothing for the default
(`Kevin-Mok/ai-cli-workflow`):

```sh
curl -fsSL https://raw.githubusercontent.com/Kevin-Mok/bmoi/main/scripts/install | bash -s -- https://github.com/Kevin-Mok/ai-cli-workflow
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
   python3 python3-venv unzip`. No chezmoi.
3. Blood 0.0.22: download, verify against the release `SHA256SUMS.txt`, install
   to `~/.blood/toolchains/v0.0.22`, link `~/.blood/bin`. Set `BLOOD_TARBALL`
   (and `BLOOD_SHA256`) to install from a cached or offline tarball instead.
4. Checkouts: `~/coding/bmoi` and `~/linux-config`, shallow clone on first run,
   fast-forward only when the checkout is clean.
5. Build: `~/coding/bmoi/scripts/build` installs `~/.local/bin/bmoi`.
6. Dotfiles: write `~/.config/bmoi/config.toml` if missing (repo path, GUI
   detected, placeholder mail and calendar data), then `bmoi --adopt` on a
   machine with no state file, and a normal `bmoi` run afterwards.
7. Templates: `bmoi` renders the 15 `.tmpl` entries (if/else, host/user/os,
   mail/calendar). Plain files still carry publication placeholders; rewrite
   `/home/example` and `example-user` in `~/scripts`, fish functions, `.bashrc`,
   `.zshrc` and Codex config only. Markdown docs, `sources.json` and
   `sanitize-public-tree` keep the placeholder on purpose.
8. Aliases: `link-agents` (harness instruction links), `~/scripts/sync-shortcuts`,
   `~/scripts/link-claude-skills`.
9. AI setup: `~/scripts/setup-dotfiles` (plugins, skills, Context Mode; skip with
   `--no-ai`).
10. Shell: add fish to `/etc/shells` and set it as the login shell.
11. Sync: confirm with a normal `bmoi` run (state written, record seeded).
12. Services: `loginctl enable-linger`, enable `bmoi-watch.service`.

## Manual steps after it finishes

- Log out and back in (or start a new login shell) so fish is the shell your
  terminal starts. Until then the current shell keeps running.
- Replace the placeholder mail and calendar values in
  `~/.config/bmoi/config.toml` with real ones; `bmoi` renders them on the next
  run. Do not rerun with `--adopt` unless you mean to overwrite live files.
- Sign in to the tools that need credentials (`codex login`, Claude Code,
  `gh auth login`); those are secrets and are never automated.
- On a desktop, install the GUI applications separately; this installer is
  headless-safe and does not install desktop packages.

## Verifying a real install

The Docker e2e creates a temporary user in a throwaway `ubuntu:24.04` container
and proves the login shell, abbreviations, `PATH`, rendered templates,
`AGENTS.md`, skills and bmoi state, with no chezmoi in the container:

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

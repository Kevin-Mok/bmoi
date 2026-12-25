# bmoi

Keeps a folder of dotfiles and the live files in your home folder in step. Written in [Blood](https://github.com/anomalyco/blood).

It never asks a question. If you edited a live file, that edit is copied back into the dotfiles folder. If only the dotfiles copy changed, the live file is updated. Every repo file it replaces is backed up first. It does not run `chezmoi`, `git` or any other program at sync time.

Blood is pre-alpha and this is a young personal tool. Keep your dotfiles in Git.

## Use

```sh
bmoi --repo ~/linux-config            # sync that folder with ~
bmoi --repo ~/linux-config --dry-run  # show what would change
bmoi --repo ~/linux-config ~/.bashrc  # sync one file or folder
bmoi                                  # use the repo from the config file
```

| Exit code | Meaning |
|---|---|
| 0 | everything settled |
| 1 | a file failed or the sync list was refused; the rest still ran |
| 2 | bad arguments |
| 3 | finished, but some live files were left alone |

State and backups are in `~/.local/state/bmoi/`.

## Install on Ubuntu

One opinionated command bootstraps a fresh Ubuntu machine with this tool and the
`linux-config` dotfiles: apt dependencies, the Blood toolchain, a `bmoi` build,
`chezmoi apply`, fish as the login shell, generated aliases and a seeded sync
record. It overwrites live files, so it is meant for a fresh machine or your own
setup.

```sh
curl -fsSL https://raw.githubusercontent.com/Kevin-Mok/bmoi/main/scripts/install | bash
```

`scripts/install --dry-run` prints the plan. `--yes` uses passwordless sudo;
`--no-ai`, `--no-services`, `--no-shell` and `--no-dotfiles` skip phases.
[docs/cli-setup.md](docs/cli-setup.md) records what the setup is, why chezmoi
runs first, and the manual steps that remain (sudo password once, log out for
the new login shell, credentials).

## Watch

`bmoi watch [--repo DIR] [--plain]` keeps syncing: it scans every listed repo
and live file every second, waits for 300 ms of quiet, then runs the same
locked sync. It pauses while the repo is not on `main` or while git holds a
merge, rebase, cherry-pick or index marker; worktrees are not watched. SIGINT
and SIGTERM stop it cleanly. `sync-paths` is reloaded when it changes, so added
or removed lines take effect without a restart. The service health check reads
`~/.local/state/bmoi/watch.heartbeat`, rewritten every scan tick.

A live edit whose bytes look like a GitHub, OpenAI, Slack or AWS key, or a
private key block, is left in place and reported instead of copied into the
repo.

## Where the dotfiles are

`--repo DIR` wins. Without it, bmoi reads one setting from
`$XDG_CONFIG_HOME/bmoi/config.toml` (`~/.config/bmoi/config.toml` when unset):

```toml
repo = "~/linux-config"
```

With neither set it stops with a message naming both. `~` is expanded and a
relative path is resolved from the working folder.

## What syncs: `sync-paths`

`sync-paths` in the dotfiles folder is the only list. It is JSON Lines, not
globs:

```jsonl
{"default": "deny", "format": "exact-allowlist"}
"dot_bashrc"
"dot_config/fish/config.fish"
"symlink_dot_link"
```

- Line 1 is a JSON object. It must set `default` to `deny` and `format` to
  `exact-allowlist`; any other fields are ignored. Nothing outside the list
  syncs.
- Every later non-blank line is one JSON string holding a source-relative path.
  Escapes are decoded, so a name may contain a quote or a newline.
- Only listed files and links sync. bmoi does not scan the folder, follow globs
  or list what is managed elsewhere.
- A listed path that is not present is skipped, quietly. Deletes are never
  synced, in either direction.
- A list with no path lines is refused.

The list is refused, naming the file and line, when an entry:

- is absolute or has a `..` or `.` component, or an empty component;
- gives the same target as an earlier entry;
- has a parent folder that is a symlink;
- carries an attribute bmoi does not handle (`encrypted_`, `readonly_`,
  `run_`, `external_`, `remove_`, `modify_`, `create_`, `exact_`, `empty_`,
  `.literal`, and the rest);
- ends in `.tmpl`, or names a link template. bmoi does not render templates.

## File names

Names follow [chezmoi](https://github.com/twpayne/chezmoi)'s scheme: `dot_bashrc`
is `~/.bashrc`, and the prefixes `private_`, `executable_` and `symlink_` mean
what they do there. `symlink_` sources hold the link text on their first line.
`literal_` ends attribute parsing, as in chezmoi. Attributes on a folder name
apply to that folder, and attributes on the leaf name apply to the file.

## No baseline means no guess

bmoi remembers the live bytes' hash in its state file. That record is how it
knows which side changed:

- live matches the repo: nothing to do;
- live matches its record: the repo changed, so the live file is updated;
- live differs from its record: the live edit wins and is copied into the repo;
- there is no record (first run, a deleted or corrupt state file, or a different
  repo): a live file that differs from the repo is **left alone and reported**,
  including an empty one, and nothing is written.

The last rule is deliberate. Without a record, writing the live file would
overwrite an edit, and writing the repo would invent one. A retry does not
invent a baseline either; the file keeps being reported until you compare the
two copies and choose. A state file from the previous build still loads.

## What it does not do

- Delete files, in either place.
- Render templates, decrypt files, or fetch anything.
- Commit or push.

## Build

Linux, Blood 0.0.22 and clang 19:

```sh
scripts/build      # installs ~/.local/bin/bmoi; BMOI_DEST overrides the path
```

## Test

```sh
cd src && BLOOD_CC=clang-19 blood test
python3 -m pytest tests
BMOI_E2E=1 python3 -m pytest tests/test_install.py   # Docker, throwaway user
```

The end-to-end tests build the real binary, give every run a throwaway home,
state folder and `PATH`, and assert that no `chezmoi` is called. `test_install.py`
also has the opt-in Docker test that runs `scripts/install` as a temporary Ubuntu
user and checks the login shell, aliases, `PATH`, `AGENTS.md`, skills and bmoi
state.

## Credit

The file-naming scheme and the idea come from chezmoi by Tom Payne, which does
far more. bmoi is separate, shares no code with it, does not need it at runtime
and is not affiliated with it. MIT licensed.

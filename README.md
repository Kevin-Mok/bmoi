# bmoi

Keeps a folder of dotfiles and the live files in your home folder in step. Written in [Blood](https://github.com/anomalyco/blood).

It never asks a question. If you edited a live file, that edit is copied back into the dotfiles folder. If only the dotfiles copy changed, the live file is updated. Every repo file it replaces is backed up first.

Blood is pre-alpha and this is a young personal tool. Keep your dotfiles in Git.

## Use

```sh
bmoi --dry-run     # show what would change
bmoi               # sync everything
bmoi ~/.bashrc     # sync one file or folder
```

| Exit code | Meaning |
|---|---|
| 0 | everything settled |
| 1 | a file failed; the rest still ran |
| 2 | bad arguments |
| 3 | finished, but some live files were left alone |

State and backups are in `~/.local/state/bmoi/`.

## File names

Names follow [chezmoi](https://github.com/twpayne/chezmoi)'s scheme: `dot_bashrc` is `~/.bashrc`, and the prefixes `private_`, `executable_` and `symlink_` mean what they do there. bmoi currently needs `chezmoi` installed to list files and render templates.

## What it does not do

- Delete files, in either place.
- Run scripts, decrypt files, or fetch anything.
- Commit or push.

## Build

Linux, Blood 0.0.22 and clang 19:

```sh
scripts/build      # installs ~/.local/bin/bmoi
```

## Test

```sh
cd src && BLOOD_CC=clang-19 blood test
python3 -m pytest tests
```

## Credit

The file-naming scheme and the idea come from chezmoi by Tom Payne, which does far more. bmoi is separate, shares no code with it and is not affiliated with it. MIT licensed.

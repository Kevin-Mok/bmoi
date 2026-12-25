# Retire chezmoi from the bootstrap

## Goal

One placement engine: `bmoi`. No chezmoi binary, config, or template renderer in
the bootstrap path. A fresh machine is `bmoi --adopt --repo ~/linux-config` plus
the alias/shell steps. `chezmoi` becomes an optional historical reader, not a
dependency.

## Why the split exists today

`chezmoi` contributes exactly two things `bmoi` does not:

1. First copy. `bmoi` never writes a live file that differs from the repo when it
   has no baseline record (`decide` row 7, `KeepNoBaseline`).
2. Templates. `bmoi` already parses `.tmpl` into `Kind.Template` and `snap`
   treats it like a file, but the catalog refuses the entry.

Everything else (naming, symlinks, executable bits, owner-only, backups,
state, watch) is already `bmoi`.

## Design

### 1. `bmoi --adopt`

- `Options` gains `adopt: bool`; `main` parses `--adopt` and passes it to
  `decide`.
- `decide` gains one row before `KeepNoBaseline`: with `adopt` and no record and
  differing bytes, return `WriteLive`. The existing write path already backs up
  the live file first, so the overwrite is reversible.
- Default behavior is unchanged: without `--adopt`, a no-baseline difference is
  still reported and left alone.
- First run after adopt records the live hash, so later normal runs use rows 8-10.

### 2. Template rendering in `bmoi`

Source surface of the real `linux-config` templates is small: 15 files, only
`if` / `else if` / `else` / `end`, `eq`, `and`, `not`, variables, and one Go
string literal (`{{"{{ else }}"}}`). No pipes, includes, externals, or network
functions.

Implement `src/template.blood`:

- Parse into text and action nodes; `if`/`else if`/`else`/`end` control the
  output.
- Expressions: double-quoted string, `.key` / `.a.b` variable, `eq x y`,
  `and x y`, `not x`, parentheses.
- Data map from `~/.config/bmoi/config.toml` `[data]` (string, integer, boolean)
  plus built-ins: `chezmoi.homeDir` (`$HOME`), `chezmoi.sourceDir` (repo path),
  `chezmoi.os` (`linux`), and the installed hostname/user written by the
  installer. Missing data fails the one file with a named fault.
- Render errors (unterminated action, dangling `end`, unknown key) fail that file
  and leave the rest of the run alone.

### 3. Catalog and writes

- Accept the `.tmpl` allowlist entries instead of refusing them.
- Render the source when the catalog runs, so `want` is the rendered bytes and
  data changes count as a repo change.
- Templates never import: `decide` returns a new `KeepTemplate` action (reported,
  nothing written) when the live bytes differ from the recorded render. The
  template and its data are the source of truth.
- Writes use the rendered bytes; backups keep the old live file.

### 4. Installer

- Drop `get.chezmoi.io`, the chezmoi config writer, and `chezmoi apply`.
- Bootstrap becomes: build `bmoi`, write `~/.config/bmoi/config.toml` with
  `repo` and `[data]` (hostname, gui, ext_kb, linux_os, mail/calendar
  placeholders), `bmoi --adopt --repo ~/linux-config`, then the existing
  scrubbed-path rewrite, `sync-shortcuts`, `setup-dotfiles`, shell, then a normal
  `bmoi` run to confirm settled.
- E2E asserts no `chezmoi` anywhere in the container and that a changed template
  re-renders.

### 5. linux-config

- Add the 15 `.tmpl` paths to `sync-paths`.
- Delete `dot_config/chezmoi/chezmoi-template.toml` in favour of the
  installer-written bmoi config.
- Port `sync-design-skills` off `chezmoi apply`; archive the chezmoi path in
  `migrate-ai-cli-workflow`.
- `refresh-config` (`rf`) already calls bmoi; rendering piggybacks on it.

## Order

1. `template.blood` + tests.
2. Config `[data]` parsing + built-ins.
3. Catalog accept + render.
4. `--adopt` + `decide` rows + `KeepTemplate`.
5. E2E and README.
6. Installer switch and Docker e2e.
7. linux-config sync list, data file, script cleanup.

## Risks

- Template rendering must never silently drop a branch; unit tests cover nested
  if/else and the escaped literal.
- Live edits to rendered files are not mapped back; reported as `KeepTemplate`.
- `--adopt` is destructive by definition; it is opt-in and every overwritten live
  file is backed up under `~/.local/state/bmoi/backups`.

## Status (2026-12-25)

- [x] `--adopt` and `KeepTemplate` in bmoi; adopted writes back up the live file.
- [x] Template renderer matches `chezmoi execute-template` byte-for-byte on all 15
      real templates (verified with the real data).
- [x] `.tmpl` entries accepted; `[data]` config; kernel hostname built-in.
- [x] Installer bootstrap is `bmoi --adopt` with no chezmoi; link-agents added to
      create the harness instruction links.
- [x] linux-config templates use `.chezmoi.homeDir`; 15 templates in `sync-paths`;
      `sync-design-skills` refresh uses git.
- [ ] One-time setup helpers that still read `chezmoi source-path`
      (`setup-second-brain-timer`, `setup-second-brain-sessions-timer`,
      `setup-st.sh`, `setup-design-skills-timer`, `sync-vetted-skills`,
      `privacy_gate.py`, `migrate-ai-cli-workflow`) are manual-only follow-ups.

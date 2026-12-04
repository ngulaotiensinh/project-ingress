---
type: migration
title: "BMad Method v6 to v7: move planning artifacts into initiative-project-ingress"
status: done
created: 2026-12-04
---

# Migration v6 → v7 — project-ingress

Migration file: `.claude/skills/bmod-method/migration-1.toml` (method, 6 → 7).

## Backup

`.v6-v7-migration-backup-20261204-1214/` holds `_bmad/` (copied by `bmad setup` before its v6 clean-up) and `_bmad-output/` (copied for this migration; `diff -rq` identical, 5 files). It has a `.gitignore` of `*`, so it is never committed.

## Source folders

Read from the backup's `_bmad/config.toml` (setup had already removed the keys):

| Key | Value | Exists |
|---|---|---|
| `core.output_folder` | `{project-root}/_bmad-output` | yes |
| `modules.bmm.planning_artifacts` | `{project-root}/_bmad-output/planning-artifacts` | yes |
| `modules.bmm.implementation_artifacts` | `{project-root}/_bmad-output/implementation-artifacts` | no |

## Inventory

```
_bmad-output/.DS_Store                                      (untracked, git-ignored)
_bmad-output/planning-artifacts/.DS_Store                   (untracked, git-ignored)
_bmad-output/planning-artifacts/architecture/architecture-project-ingress-2026-11-05/ARCHITECTURE-SPINE.md
_bmad-output/planning-artifacts/architecture/architecture-project-ingress-2026-11-05/SOLUTION-DESIGN.md
_bmad-output/planning-artifacts/architecture/architecture-project-ingress-2026-11-05/.memlog.md
```

Detect signal matched: a dated architecture folder, `architecture/architecture-<name>-<date>/ARCHITECTURE-SPINE.md`. No `epics.md`, `sprint-status.yaml`, story files, PRD, brief, UX, spec or pre-release spec folders. No `active_initiative` and no `initiative-*/` folder exist.

## Questions and answers

| Question | Answer | Reason |
|---|---|---|
| Planning content is `_bmad-output/planning-artifacts` (one architecture run: spine, solution design, memlog); implementation folder does not exist. Right, and any elsewhere? | Yes; none elsewhere. `requirement.md` and `high_level_design.md` at the repo root stay where they are. | User confirmed 2026-12-04. |
| Will this work touch other repositories, or should planning files keep their own git history? (`workspace`) | No: `_bmad-output/` stays in the project repo. | User confirmed 2026-12-04. Step 6 is skipped. |
| Git handling (the repo already exists; the migration commits per step) | New branch `chore/bmad-v7-migration` from `main`. First commit: the current BMad 7.2.0 install state (`.agents/`, `.agent/`, `.claude/`, `_bmad/`, `skills-lock.json`); `.serena/` is left out as unrelated. Then one commit per step. Never stage the backup. Never push. | User chose 2026-12-04. |

Stories in progress or in review: none, so the "finish in v6 first" question does not apply. Fold-unstarted-stories question: no build records, does not apply.

## Target tree

```
_bmad-output/
  initiative-project-ingress/                         # git mv planning-artifacts → initiative-project-ingress
    initiative-project-ingress.md                     # new envelope (draft below)
    architecture-project-ingress-2026-11-05/          # git mv up from architecture/; grouping folder removed
      architecture-project-ingress-2026-11-05.md      # git mv from ARCHITECTURE-SPINE.md; frontmatter gains title
      SOLUTION-DESIGN.md                              # moved unchanged except one link (see Path rewrites)
      .memlog.md                                      # moved unchanged
    tickets/
      tickets.toml                                    # no epics yet: header comment only
  backlog/.gitkeep
  archive/.gitkeep
  migration-v6-v7/migration-v6-v7.md                  # this file
```

Initiative slug from `core.project_name` = `project-ingress`. No `archive-v6/` is needed: there are no v6 tracking sources to archive.

## Documents

| From | To | Change |
|---|---|---|
| `planning-artifacts/` | `initiative-project-ingress/` | renamed (`git mv`) |
| `…/architecture/architecture-project-ingress-2026-11-05/` | `initiative-project-ingress/architecture-project-ingress-2026-11-05/` | moved up whole; empty `architecture/` removed |
| `ARCHITECTURE-SPINE.md` | `architecture-project-ingress-2026-11-05.md` | renamed to match folder; add `title: 'Telegram Task Ingress — Architecture Spine'`. It already has `type` and `created`; other frontmatter kept. |
| `SOLUTION-DESIGN.md`, `.memlog.md` | same folder | moved with the folder |

Only one version of the architecture exists, so the archive question does not arise.

## Initiative envelope (draft)

`initiative-project-ingress/initiative-project-ingress.md`, from `bmad-agent-po/assets/initiative-template.md`:

- Frontmatter: `type: initiative`, `title: "Tasks assigned in Telegram groups are captured and tracked on a dashboard"`, `sources: [requirement.md, high_level_design.md]`, `companions: [_bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/architecture-project-ingress-2026-11-05.md, _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/SOLUTION-DESIGN.md]`, `risk: medium`. No `status` (no child ticket has started).
- Description / Outcome: from `requirement.md` and the solution design's Business section — group messages are read, an LLM keeps only real task assignments, and whitelisted users track them with status and comments on a web dashboard.
- Requirements: none. There is no PRD, so there are no FR lines to number; `bmad-agent-pm` (PRD) and `bmad-agent-po` (epics) add them.
- Constraints: AD-1 to AD-8 by handle, pointing at the spine.
- Done when: drafted from `requirement.md` (messages from configured Telegram groups become stored tasks; non-tasks are filtered out; users see and update them on the dashboard). Marked for confirmation when the PRD lands.
- Notes: `Open question: no PRD yet; requirements, epics and stories come from bmad-agent-pm and bmad-agent-po.`
- `tickets/tickets.toml`: header comment only, no `[[epic]]`.

## Path rewrites

In the store:
- `SOLUTION-DESIGN.md` line 3: `` `ARCHITECTURE-SPINE.md` `` → `` `architecture-project-ingress-2026-11-05.md` `` (the spine's new name, same folder).
- Spine frontmatter `companions: ['SOLUTION-DESIGN.md']`: same folder, still resolves; unchanged.
- Spine frontmatter `sources: ['high_level_design.md', 'requirement.md', 'codebase scan']`: bare names that did not resolve from the v6 folder either (they mean the repo root). Already dead in v6; left as written and listed here.

Outside the store and `_bmad/`: a search for `planning-artifacts`, `architecture-project-ingress` and `ARCHITECTURE-SPINE` found no references. Nothing for the user to update.

## What stays in place

- `requirement.md`, `high_level_design.md` (repo root): project files, not in a source folder.
- `.DS_Store` files: untracked and git-ignored; the one in `planning-artifacts/` travels with the rename.

## Configuration

- `_bmad/custom/config.user.toml` (personal, git-ignored): add `[core]` `active_initiative = "initiative-project-ingress"`.
- `core.output_folder` unchanged (`{project-root}/_bmad-output`), no `_bmad/custom/config.toml` override needed.
- No `_bmad/custom/` override names a moved path. No module config key points inside the planning folder. `_bmad/custom/bmad-agent-po.toml` does not exist, so there are no retired PO keys to drop.

## Commits (branch `chore/bmad-v7-migration`)

0. `chore: BMad 7.2.0 install state before v6→v7 migration` (BMad files only; backup and `.serena/` excluded)
1. `migrate v6→v7 step 7: create initiative-project-ingress and move documents`
2. `migrate v6→v7 step 8: initiative envelope and empty ticket tree`
3. `migrate v6→v7 step 13: rewrite spine link in solution design`
4. `migrate v6→v7 step 14: create backlog/ and archive/, record plan results`

Steps 6, 9, 10, 11 have nothing to do and get no commit. `active_initiative` lives in a git-ignored file, so it is not in any commit.

Plan approved by the user 2026-12-04. Commits made: `4bce0ac` (0), `790f814` (step 7), `2ca1fe7` (step 8), `fbcf441` (step 13), and the step 14 commit that adds this record. `active_initiative` was written to the git-ignored `_bmad/custom/config.user.toml`.

## Checklist results

Checked 2026-12-04.

| # | Item | Result |
|---|---|---|
| 1 | Every v6 source file is under the initiative or listed as left in place | Pass. Spine, solution design and memlog are in `initiative-project-ingress/architecture-project-ingress-2026-11-05/`; the planning folder's `.DS_Store` moved with the rename. |
| 2 | Moved folder kept its name and files, has a main file named after it; `initiative-*/`, `backlog/`, `archive/` exist with `.gitkeep` when empty | Pass. 3 files kept; main file `architecture-project-ingress-2026-11-05.md`; `backlog/.gitkeep`, `archive/.gitkeep`. |
| 3 | Dated versions all present unless archived by choice | Pass. Only one architecture version existed. |
| 4 | `tickets.py status` exits 0; story counts match tracking | Pass. Exit 0, total 0; v6 had no tracking sources (0 stories). |
| 5 | Every story one entry, build records one plan, no epic story files | Pass (nothing to convert). No stories or build records existed. |
| 6 | Plans have build type and mapped status; retrospectives placed | Pass (nothing to convert). No plans or retrospectives existed. |
| 7 | `covers` ids trace to Requirements; PRD coverage complete | Pass (nothing to trace). No PRD, epics or entries exist; noted as an open question in the envelope. |
| 8 | No `spec-<slug>/` pre-release folder remains | Pass. 0 found. |
| 9 | Every live path resolves from its folder | Pass. Envelope `sources`, `companions` and References resolve; spine `companions` and the rewritten solution-design link resolve. Listed apart, already dead in v6: the spine's bare `sources` `high_level_design.md` and `requirement.md` (they mean the repo root), unchanged. |
| 10 | `config.user.toml` names the active initiative; `output_folder` resolves to the store | Pass. `active_initiative = "initiative-project-ingress"`; `output_folder = {project-root}/_bmad-output`. |
| 11 | Module config keys under the moved folder updated | Pass (none). No module key pointed inside the planning folder. |
| 12 | Store under git as answered, no double tracking | Pass. `_bmad-output/` stays in the project repo; no nested repository. Not a new workspace. |
| 13 | Backup holds every pre-migration source file, in no commit | Pass. `.v6-v7-migration-backup-20261204-1214/_bmad-output/` holds all 5 files; `git log --all` shows no commit touching the backup. |
| 14 | Plan records questions, answers, backup, user-identified files, results | Pass. This file. |

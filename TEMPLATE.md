# Instantiating this template

This folder is a **subject-agnostic Second Brain / Knowledge Base template**. Copy it, then make
it about your subject. Nothing here is tied to a particular organization or topic — you fill that
in. Read [`kb-framework.md`](kb-framework.md) for the model behind the structure.

## Steps

1. **Copy the folder** to your new KB location and `git init` it (the integrity check relies on
   `git ls-files`).
2. **Name the subject.** In [`CLAUDE.md`](CLAUDE.md) and [`README.md`](README.md), replace every
   `<subject>` / `<Subject>` placeholder with what this KB is about, and fill in the intro.
   Fill in [`context.md`](context.md) with the current state and the governance-authority
   ordering (`kb-framework.md` §8). Start [`sources.md`](sources.md) the first time you connect
   an external tool — record its auth and gotchas there; the secret goes in the gitignored
   `sources.local.md` (copy [`templates/sources-local.md`](templates/sources-local.md)), and a
   secret a script loads as an environment variable in the gitignored `.env` (copy
   [`.env.example`](.env.example)). For a Google account, copy
   [`scripts/gws_account.sh`](scripts/gws_account.sh) to `scripts/gws_<account>.sh` and set its
   config folder: gws then never runs with another account.
3. **Decide privacy.** If the KB will hold contact details or anything sensitive, keep the repo
   private and note it in `CLAUDE.md` (`kb-framework.md` §10, §13). Note there too whether it
   commits to `main` or works with a branch and a pull request per piece of work
   (`.claude/rules/base.md` → Git and concurrent sessions).
4. **Pick the content language.** Structure stays English; choose one language for the subject
   content and record it in `CLAUDE.md` → Language. (The task tokens — `plazo`, `complejidad`,
   `espera`, `fuente`, the box states, the `fuente` vocabulary and the actor kind `fuera` — are
   kept verbatim: the tooling parses them.) Fill in the owner's style in
   [`.claude/rules/writing.md`](.claude/rules/writing.md) → The owner's style.
5. **Define your domains** (ongoing areas, **cap 10** — `kb-framework.md` §3). For each, copy
   [`templates/domain.md`](templates/domain.md) to `domains/<CODE>.md` and list it under
   *Knowledge domains* in `CLAUDE.md`.
6. **Add projects** as finite work starts. Copy [`templates/project.md`](templates/project.md)
   to `projects/<key>.md` and list it under *Projects* in `CLAUDE.md`. For recurring events, use
   the one-domain-plus-one-project-per-edition pattern (`kb-framework.md` §11). Working groups
   that need their own page get one from [`templates/team.md`](templates/team.md) in `teams/`.
7. **Set up the tasks.** In `scripts/kb_tasks.toml`, set `prefix` to one to three capital
   letters that no other KB of yours uses (task IDs become `<prefix>-0001`). Tasks are owned by
   actors — roles and teams, or people where roles make no sense (`kb-framework.md` §9). Replace
   the example rows of the **Actors** table in [`context.md`](context.md) with this subject's
   actors; `make check` rejects an `owner` that is not in it. To keep the table on another page
   (e.g. a governance domain page), move it and set `actors_page`. Once you have a row in the
   people registry, set `[roadmap] owner` to your `M-####` so `make roadmap` marks the actors you
   fill and shows "your turn". The roadmap page's UI text (`scripts/kb_roadmap.html`) is in
   Spanish; translate it if your content language differs. For a task sheet, fill the `[sheet]`
   section, with the account's `gws_<account>.sh` as `gws`, and run
   `python3 scripts/kb_sheet_setup.py` once.
8. **Start capturing.** Every doc, deck, thread or meeting gets a row in the relevant registry
   (`registry/*.md`) with the next sequential ID (`R-####`, `D-####`, `F-####`, `Q-####`,
   `M-####`, `I-####`). Interpretation goes on the domain page, not the registry
   (`kb-framework.md` §7). A meeting goes in through the `meeting-intake` skill. Once the
   **Source map** in `sources.md` marks sources for review and `scripts/kb_review.toml` lists
   the commands that collect them, the `source-review` skill goes over them (`make review`).
9. **Stage, install the hook, check integrity.**

   ```sh
   git add -A       # the integrity check reads `git ls-files`, so stage first
   prek install     # once per clone — runs the integrity check on commit
   make check       # registries and tasks — must print kb-check: OK and kb-tasks: OK
   make stats       # counts per entity type
   make todos       # ranked open tasks across the KB
   make ids         # give IDs to new open tasks
   make roadmap     # roadmap.html with projects, calendar and tasks (opens it with macOS `open`)
   ```

## Moving an existing KB to the common task scripts

For a KB made from an older template, or one with task scripts of its own:

1. **Copy, unchanged,** `scripts/kb_tasks.py`, `kb_todos.py`, `kb_roadmap.py`,
   `kb_roadmap.html` and, with a task sheet, `kb_sheet_sync.py` and `kb_sheet_setup.py`
   (`make check` warns when a copy differs from the template, if `template` is set). Replace
   `kb_check.py` too: its task checks moved to `kb_tasks.py check`. Take the `check`, `todos`,
   `ids`, `sync` and `roadmap` targets of the `Makefile` and the `kb-tasks` hook of
   `.pre-commit-config.yaml`.
2. **Write `scripts/kb_tasks.toml`** from the template's example.
3. **`.gitignore`:** with a task sheet, add `scripts/.kb_sheet_sync.lock`.
4. **Convert the task lines** with a one-off script: the ID first (`<prefix>-#### · `), the state
   in the box (waiting is `espera:`, not a state), owners as `@handle` from the actors table, and
   `## Tasks` as the heading. Then `make ids` for open tasks without an ID, and `make check` until
   it prints OK.
5. **With a sheet,** keep it:
   - Set `columns` and `headers` so they match its row 1 as it is, and `order = "id"` if its rows
     go by number.
   - An existing `scripts/kb_sheet_state.json` keeps working: the sync uses the same keys.
   - To adopt a sheet that has no state file, write `{"spreadsheet_id": "<ID>", "tareas": {}}` by
     hand. With no last sync to compare with, a field only the KB writes takes the KB value; a
     field both sides write takes it where the cell is empty and is reported as a conflict where
     they differ.
   - Read every line of `DRY=1 make sync` before the first `make sync`. A migration that kept the
     data shows no field changes.
6. **Changing the prefix:** right after a clean `make sync` with the old scripts, rename the IDs in
   every note, the keys of `kb_sheet_state.json` and the sheet's ID column, all in one step; the
   sync stops while a row ID has another prefix. Rewrite examples in the KB's rules that would
   now point at real tasks. IDs cited outside the repo (mail, calendars, other KBs) stay as they
   were.

## What stays, what you change

- **Do not change** the model or the tooling: `kb-framework.md` §1–§14, `scripts/` (except
  `scripts/kb_tasks.toml`, which is this KB's own), `Makefile`, `.pre-commit-config.yaml`, the
  registry column shapes, the ID scheme. Framework changes follow
  the process in [`.claude/rules/ai-feedback-learning-loop.md`](.claude/rules/ai-feedback-learning-loop.md)
  and are recorded in `kb-framework.md` §14.
- **You fill in:** the subject (`CLAUDE.md`, `README.md`, `context.md`), the actors,
  `sources.md` as you connect external tools, the domains, the projects, the teams, the glossary,
  the people, and every registry row.
- You can delete this `TEMPLATE.md` once the KB is instantiated.

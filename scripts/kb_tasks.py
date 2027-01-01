#!/usr/bin/env python3
"""The KB's tasks (kb-framework.md §9): config, task line, parser, checks and IDs.

A task is a top-level checkbox in a note under one of the configured folders, on one line:

    - [/] T-0012 · Text | plazo: 2026-09-15 | complejidad: low | owner: @treasury
      | espera: @supplier | depende: T-0009 | tags: venue | fuente: mail info@ | hoja: Short text

The box is the state: [ ] pendiente, [/] en marcha, [x] hecha, [-] descartada. An open task with
`espera` is waiting. Sub-bullets under it: `Contexto`, `Propuesta`, `Enlace`, the dated
`Contexto (YYYY-MM-DD):` history steps, and the `<Campo> (YYYY-MM-DD, hoja): A → B` lines that
kb_sheet_sync.py writes when a field changes in the sheet.

Everything that differs between KBs (ID prefix, folders, actors page, sheet) lives in
scripts/kb_tasks.toml. This file is the same in every KB: copy it from the template, never edit
it in place.

Usage:
    kb_tasks.py check   validate every task and task ID reference; exit 1 on errors
    kb_tasks.py ids     give the next free ID to every open task without one
"""

import argparse
import dataclasses
import datetime as dt
import filecmp
import json
import pathlib
import re
import subprocess
import sys
import tomllib
from collections.abc import Iterable

ROOT = pathlib.Path(__file__).resolve().parent.parent
CONFIG_FILE = ROOT / "scripts" / "kb_tasks.toml"
STATE_FILE = ROOT / "scripts" / "kb_sheet_state.json"
# The files every KB copies unchanged from the template; `check` warns when a copy differs.
COMMON_FILES = (
    "scripts/kb_tasks.py",
    "scripts/kb_todos.py",
    "scripts/kb_sheet_sync.py",
    "scripts/kb_sheet_setup.py",
    "scripts/kb_roadmap.py",
    "scripts/kb_roadmap.html",
    "scripts/kb_review.py",
    "scripts/kb_review_report.py",
    "scripts/kb_review_report.html",
    ".claude/skills/source-review/SKILL.md",
)
DEFAULT_DIRS = ("domains", "projects", "teams", "meetings", "lessons-learned", "journal", "people")
STATES = {" ": "pendiente", "/": "en marcha", "x": "hecha", "-": "descartada"}
OPEN = {" ", "/"}
FIELDS = ("plazo", "complejidad", "owner", "espera", "depende", "tags", "fuente", "hoja")
COMPLEXITY_ORDER = {"low": 0, "medium": 1, "high": 2}
EMPTY_PLAZO = {"—", "-"}
NO_DATE = "9999-12-31"
# Sub-bullet labels: the KB's own, and the ones kb_sheet_sync.py writes for a change in the sheet.
NOTE_LABELS = ("Contexto", "Propuesta", "Enlace")
CHANGE_LABELS = ("Tarea", "Quién", "Plazo", "Estado", "Esperando a", "Depende de")
# kb-framework.md and templates/ show the format with illustrative IDs, not real references.
SKIP_NAMES = {"kb-framework.md"}
SKIP_DIRS = {"templates"}
CONFIG_KEYS = {"prefix", "dirs", "heading", "inbox", "actors_page", "places", "template"}
CONFIG_KEYS |= {"sheet", "roadmap"}

TASK_RE = re.compile(r"^- \[(.)\]\s+(.*)$")
TID_RE = re.compile(r"^([A-Z]{1,3}-\d{4}) · (.*)$")
FIELD_RE = re.compile(r"^\s*([a-záéíóúñ]+):\s*(.*?)\s*$", re.IGNORECASE)
SUB_RE = re.compile(
    rf"^\s+- ({'|'.join(NOTE_LABELS + CHANGE_LABELS)})"
    r"(?: \((\d{4}-\d{2}-\d{2})[^)]*\))?:\s*(.*)$"
)
ACTOR_ROW_RE = re.compile(r"^\| `(@[a-z0-9_-]+)` \| ([^|]+) \| ([^|]+) \| ([^|]*) \|$")
PREFIX_RE = re.compile(r"^[A-Z]{1,3}$")
ISO_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
LIST_SPLIT_RE = re.compile(r"[,;\s]+")


class ConfigError(Exception):
    """scripts/kb_tasks.toml is missing or wrong; the message says what to fix."""


@dataclasses.dataclass(frozen=True)
class Config:
    """The per-KB settings of scripts/kb_tasks.toml."""

    prefix: str = "T"
    dirs: tuple[str, ...] = DEFAULT_DIRS
    heading: str = "## Tasks"
    inbox: str = ""
    actors_page: str = "context.md"
    places: dict[str, str] = dataclasses.field(default_factory=dict)
    template: str = ""
    sheet: dict = dataclasses.field(default_factory=dict)
    roadmap: dict = dataclasses.field(default_factory=dict)

    @property
    def tid_re(self) -> re.Pattern[str]:
        """A reference to one of this KB's task IDs anywhere in a text."""
        return re.compile(rf"\b{self.prefix}-\d{{4}}\b")


def load_config(path: pathlib.Path = CONFIG_FILE) -> Config:
    """Read and validate scripts/kb_tasks.toml.

    Raises:
        ConfigError: if the file is missing, is not TOML, or has unknown keys or a bad prefix.
    """
    if not path.exists():
        raise ConfigError(f"missing {path.name}: copy the template's and set `prefix`")
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as err:
        raise ConfigError(f"{path.name} is not valid TOML: {err}") from err
    unknown = sorted(set(data) - CONFIG_KEYS)
    if unknown:
        raise ConfigError(f"{path.name}: unknown keys {unknown}; known: {sorted(CONFIG_KEYS)}")
    if not PREFIX_RE.match(str(data.get("prefix", "T"))):
        raise ConfigError(f"{path.name}: prefix must be 1 to 3 capital letters, like CT")
    if "dirs" in data:
        data["dirs"] = tuple(data["dirs"])
    return Config(**data)


@dataclasses.dataclass
class Task:
    """A top-level task line and its sub-bullets."""

    file: pathlib.Path
    line: int  # 1-based
    box: str
    tid: str  # "" when the line has no ID
    text: str
    fields: dict[str, str]
    subs: list[tuple[str, str, str]] = dataclasses.field(default_factory=list)

    @property
    def is_open(self) -> bool:
        """Pendiente or en marcha."""
        return self.box in OPEN

    @property
    def owners(self) -> list[str]:
        """The `owner` actors."""
        return split_list(self.fields.get("owner", ""))

    @property
    def tags(self) -> list[str]:
        """The `tags`, lowercase."""
        return [tag.lower() for tag in split_list(self.fields.get("tags", ""))]

    @property
    def depends(self) -> list[str]:
        """The task IDs of `depende`, uppercase."""
        raw = self.fields.get("depende", "")
        return [part.upper() for part in LIST_SPLIT_RE.split(raw) if part]

    @property
    def rel(self) -> str:
        """The note's path from the KB root."""
        return self.file.relative_to(ROOT).as_posix()

    @property
    def due(self) -> str | None:
        """The `plazo` as an ISO date; None when there is none or it is not a date."""
        try:
            return parse_plazo(self.fields.get("plazo", "—"))
        except ValueError:
            return None

    @property
    def complexity(self) -> str:
        """The `complejidad`, `medium` when missing or not valid."""
        value = self.fields.get("complejidad", "medium").lower()
        return value if value in COMPLEXITY_ORDER else "medium"

    def render(self) -> str:
        """The task line: ID and text, the known fields in FIELDS order, then any other field."""
        head = f"{self.tid} · {self.text}" if self.tid else self.text
        known = [f"{k}: {self.fields[k]}" for k in FIELDS if k in self.fields]
        other = [f"{k}: {v}" for k, v in self.fields.items() if k not in FIELDS]
        return f"- [{self.box}] " + " | ".join([head, *known, *other])


@dataclasses.dataclass
class Actor:
    """A row of the Actors table."""

    code: str
    kind: str  # role · team · person · fuera (an outside party: only for `espera`)
    what: str
    now: str


def split_list(value: str) -> list[str]:
    """A comma-separated field as a list."""
    return [item.strip() for item in value.split(",") if item.strip()]


def parse_plazo(raw: str) -> str | None:
    """The `plazo` text as an ISO date, or None for `—`.

    Raises:
        ValueError: if it is neither `YYYY-MM-DD` nor `—`.
    """
    raw = raw.strip()
    if raw in EMPTY_PLAZO:
        return None
    if not ISO_DATE_RE.fullmatch(raw):
        raise ValueError(f"plazo {raw!r} is not YYYY-MM-DD or —")
    return dt.date.fromisoformat(raw).isoformat()


def split_fields(body: str) -> tuple[str, dict[str, str]]:
    """Split `text | key: value | …` into the text and its fields.

    A part that is not `key: value` (a wiki-link alias, a `|` inside the text) stays with the text
    or with the field before it.
    """
    text, *parts = body.split("|")
    fields: dict[str, str] = {}
    for part in parts:
        fm = FIELD_RE.match(part)
        if fm:
            fields[fm.group(1).lower()] = fm.group(2)
        elif fields:
            last = next(reversed(fields))
            fields[last] += "|" + part
        else:
            text += "|" + part
    return text.strip(), fields


def parse_line(file: pathlib.Path, number: int, line: str) -> Task | None:
    """A top-level task line as a Task; None if the line is not one."""
    m = TASK_RE.match(line)
    if not m:
        return None
    text, fields = split_fields(m.group(2))
    tid_match = TID_RE.match(text)
    tid, text = (tid_match.group(1), tid_match.group(2)) if tid_match else ("", text)
    box = "x" if m.group(1) == "X" else m.group(1)
    return Task(file, number, box, tid, text, fields)


def parse_sub(line: str) -> tuple[str, str, str] | None:
    """A known sub-bullet as (kind, date or "", text); a sheet change has kind `Cambio`."""
    m = SUB_RE.match(line)
    if not m:
        return None
    label, date, text = m.group(1), m.group(2) or "", m.group(3)
    if label in CHANGE_LABELS:
        return "Cambio", date, f"{label}: {text}"
    return label, date, text


def read_tasks(md: pathlib.Path, lines: list[str] | None = None) -> list[Task]:
    """The tasks of a note, with their sub-bullets."""
    if lines is None:
        lines = md.read_text(encoding="utf-8").splitlines()
    tasks: list[Task] = []
    current: Task | None = None
    for number, line in enumerate(lines, start=1):
        task = parse_line(md, number, line)
        if task:
            tasks.append(task)
            current = task
            continue
        sub = parse_sub(line)
        if sub and current is not None:
            current.subs.append(sub)
        elif line.strip() and not line.startswith((" ", "\t")):
            current = None
    return tasks


def tracked_markdown() -> list[str]:
    """The tracked and untracked (not ignored) .md files that exist, from the KB root.

    `git ls-files --cached` still lists a file deleted from the working tree until the deletion
    is staged; such a file is left out instead of failing on read.
    """
    out = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "*.md"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return sorted(line for line in out.splitlines() if line and (ROOT / line).is_file())


def task_files(cfg: Config) -> list[str]:
    """The notes that can hold tasks: those under the configured folders, and the inbox."""
    files = [f for f in tracked_markdown() if f.split("/")[0] in cfg.dirs]
    if cfg.inbox and cfg.inbox not in files:
        files.append(cfg.inbox)
    return sorted(files)


def all_tasks(cfg: Config | None = None) -> list[Task]:
    """Every task of the KB."""
    cfg = cfg or load_config()
    return [task for rel in task_files(cfg) for task in read_tasks(ROOT / rel)]


def actors(cfg: Config | None = None) -> dict[str, Actor]:
    """The Actors table of the configured page: code → kind, what it is and who holds it now."""
    cfg = cfg or load_config()
    page = ROOT / cfg.actors_page
    table: dict[str, Actor] = {}
    if not page.exists():
        return table
    for line in page.read_text(encoding="utf-8").splitlines():
        m = ACTOR_ROW_RE.match(line)
        if m:
            code, kind, what, now = (cell.strip() for cell in m.groups())
            table[code] = Actor(code, kind, what, now)
    return table


def priority_key(task: Task) -> tuple:
    """The priority matrix: earliest plazo first (none last), then lowest complejidad."""
    return (task.due or NO_DATE, COMPLEXITY_ORDER[task.complexity], task.rel, task.line)


def plazo_error(task: Task) -> str | None:
    """Why the `plazo` is not valid, or None."""
    if "plazo" not in task.fields:
        return "no plazo (YYYY-MM-DD or —)"
    try:
        parse_plazo(task.fields["plazo"])
    except ValueError:
        return f"plazo {task.fields['plazo']!r} must be YYYY-MM-DD or —"
    return None


def actor_errors(task: Task, known: dict[str, Actor]) -> list[str]:
    """`owner` actors that cannot hold work, and an `espera` @actor that does not exist."""
    errors = []
    for code in task.owners:
        if code not in known or known[code].kind == "fuera":
            errors.append(f"owner {code} is not an actor that can hold work")
    wait = task.fields.get("espera")
    if wait is not None and not wait.strip():
        errors.append("espera is empty: name whom or what it waits for, or remove it")
    elif wait and wait.startswith("@") and wait not in known:
        errors.append(f"espera {wait} is not in the Actors table")
    return errors


def task_errors(task: Task, cfg: Config, known: dict[str, Actor]) -> list[str]:
    """What is wrong with one task line. Closed tasks without an ID are old ones: not checked."""
    if not task.is_open and not task.tid and task.box in STATES:
        return []
    errors = []
    if task.box not in STATES:
        errors.append(f"box [{task.box}] is not one of [ ] [/] [x] [-]")
    if task.is_open and not task.tid:
        errors.append(f"open task without an ID ({cfg.prefix}-####): run make ids")
    if task.tid and not task.tid.startswith(f"{cfg.prefix}-"):
        errors.append(f"ID {task.tid} does not use this KB's prefix {cfg.prefix}-")
    if bad_plazo := plazo_error(task):
        errors.append(bad_plazo)
    if task.fields.get("complejidad") not in COMPLEXITY_ORDER:
        errors.append("complejidad must be low, medium or high")
    errors += [f"unknown field {k!r}" for k in task.fields if k not in FIELDS]
    if "hoja" in task.fields and not task.fields["hoja"].strip():
        errors.append("hoja is empty")
    errors += actor_errors(task, known)
    return [f"task at {task.rel}:{task.line}: {e}" for e in errors]


def id_errors(tasks: list[Task]) -> list[str]:
    """Task IDs used twice, and `depende` IDs that no task has."""
    errors, seen = [], {}
    for task in tasks:
        if not task.tid:
            continue
        where = f"{task.rel}:{task.line}"
        if task.tid in seen:
            errors.append(f"duplicate task ID {task.tid} at {where} and {seen[task.tid]}")
        seen.setdefault(task.tid, where)
    for task in tasks:
        errors += [
            f"task at {task.rel}:{task.line}: depende {ref} is not a task of this KB"
            for ref in task.depends
            if ref not in seen
        ]
    return errors


def reference_errors(cfg: Config, tids: set[str], texts: Iterable[tuple[str, str]]) -> list[str]:
    """References to task IDs of this KB that no task has."""
    errors = []
    for rel, text in texts:
        parts = pathlib.PurePosixPath(rel).parts
        if parts[-1] in SKIP_NAMES or SKIP_DIRS & set(parts):
            continue
        errors += [
            f"dangling task reference {ref} in {rel}"
            for ref in sorted(set(cfg.tid_re.findall(text)) - tids)
        ]
    return errors


def check_tasks(cfg: Config, tasks: list[Task], texts: Iterable[tuple[str, str]]) -> list[str]:
    """Every error of the tasks: lines, IDs, `depende` and references from any note."""
    known = actors(cfg)
    uses_actors = any(t.owners or t.fields.get("espera", "").startswith("@") for t in tasks)
    errors = []
    if uses_actors and not known:
        errors.append(f"tasks name actors but {cfg.actors_page} has no Actors table")
    for task in tasks:
        errors += task_errors(task, cfg, known)
    errors += id_errors(tasks)
    errors += reference_errors(cfg, {t.tid for t in tasks if t.tid}, texts)
    return errors


def template_warnings(cfg: Config) -> list[str]:
    """The common files whose copy differs from the template's; never an error."""
    if not cfg.template:
        return []
    template = pathlib.Path(cfg.template).expanduser()
    if not template.is_dir():
        return [f"template {cfg.template} not found: the copy of the task scripts is not compared"]
    warnings = []
    for rel in COMMON_FILES:
        mine, theirs = ROOT / rel, template / rel
        if not mine.exists() or not theirs.exists():
            continue
        if not filecmp.cmp(mine, theirs, shallow=False):
            warnings.append(f"{rel} differs from the template's copy: copy it from the template")
    return warnings


def used_ids(tasks: list[Task]) -> set[str]:
    """The task IDs in the KB and in the sheet sync state (IDs are never reused)."""
    ids = {t.tid for t in tasks if t.tid}
    if STATE_FILE.exists():
        ids |= set(json.loads(STATE_FILE.read_text(encoding="utf-8")).get("tareas", {}))
    return ids


def next_number(cfg: Config, ids: Iterable[str]) -> int:
    """One more than the highest ID number with this KB's prefix."""
    numbers = [int(i.split("-")[1]) for i in ids if i.startswith(f"{cfg.prefix}-")]
    return max(numbers, default=0) + 1


def with_id(line: str, tid: str) -> str:
    """The task line with `tid` before its text; the rest of the line is left as it is.

    Raises:
        ValueError: if the line is not a task line.
    """
    m = TASK_RE.match(line)
    if not m:
        raise ValueError(f"not a task line: {line!r}")
    return f"{line[: m.start(2)]}{tid} · {line[m.start(2) :]}"


def assign_ids(cfg: Config, tasks: list[Task], ids: set[str]) -> dict[str, dict[int, str]]:
    """The new ID of each open task without one, in priority order: file → line number → line."""
    number = next_number(cfg, ids)
    changes: dict[str, dict[int, str]] = {}
    for task in sorted((t for t in tasks if t.is_open and not t.tid), key=priority_key):
        task.tid = f"{cfg.prefix}-{number:04d}"
        number += 1
        changes.setdefault(task.rel, {})[task.line] = task.tid
    return changes


def write_ids(changes: dict[str, dict[int, str]]) -> None:
    """Write the new IDs into the notes."""
    for rel, new in changes.items():
        path = ROOT / rel
        lines = path.read_text(encoding="utf-8").split("\n")
        for number, tid in new.items():
            lines[number - 1] = with_id(lines[number - 1], tid)
        path.write_text("\n".join(lines), encoding="utf-8")


def run_check(cfg: Config) -> int:
    """Print the task errors and the template warnings; 1 if there are errors."""
    tasks = all_tasks(cfg)
    texts = ((rel, (ROOT / rel).read_text(encoding="utf-8")) for rel in tracked_markdown())
    errors = sorted(set(check_tasks(cfg, tasks, texts)))
    for warning in template_warnings(cfg):
        print(f"WARNING {warning}")
    for error in errors:
        print(f"ERROR {error}")
    if errors:
        print(f"\n{len(errors)} task error(s).")
        return 1
    print(f"kb-tasks: OK ({len(tasks)} tasks)")
    return 0


def run_ids(cfg: Config) -> int:
    """Give IDs to the open tasks without one and say which."""
    tasks = all_tasks(cfg)
    changes = assign_ids(cfg, tasks, used_ids(tasks))
    write_ids(changes)
    count = sum(len(new) for new in changes.values())
    for rel, new in changes.items():
        for number, tid in new.items():
            print(f"{tid}  {rel}:{number}")
    print(f"{count} new ID(s).")
    return 0


def main() -> int:
    """Run `check` or `ids`."""
    parser = argparse.ArgumentParser(description="The KB's tasks: check them or give them IDs.")
    parser.add_argument("command", choices=("check", "ids"))
    args = parser.parse_args()
    try:
        cfg = load_config()
    except ConfigError as err:
        print(f"kb_tasks: {err}", file=sys.stderr)
        return 1
    return run_check(cfg) if args.command == "check" else run_ids(cfg)


if __name__ == "__main__":
    sys.exit(main())

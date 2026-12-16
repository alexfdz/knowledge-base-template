#!/usr/bin/env python3
"""Sync the KB's tasks with its Google Sheet (kb-framework.md §9, sources.md → Task sheet).

The sheet holds each task's lifecycle so it can be read and changed from a phone; the KB keeps the
detail, the context and the history. The task ID joins both. The `[sheet]` section of
scripts/kb_tasks.toml says which columns the sheet has and which side may write each field.

Rules:
- A field changed on one side only goes to the other, if that side may write it (`kb_writes`,
  `sheet_writes`). Changed on both sides: neither side is touched, and it is reported on every
  sync until someone makes them equal.
- A change that comes from the sheet leaves a dated `<Campo> (YYYY-MM-DD, hoja): A → B` line under
  the task in the KB.
- Estado and Esperando a are one field: an open task with `espera` is Esperando.
- A new row in the sheet (no ID) goes into the note its Dónde names, or into the inbox; without
  either it stays in the sheet, with a warning.
- Open tasks get a row: all of them, or only those with `hoja:` when `include = "hoja"`. A task
  with `hoja:` shows that text, and once its row exists the text belongs to the sheet.
- Closed tasks leave the sheet `closed_days` after closing, unless `keep_closed`.
- scripts/kb_sheet_state.json keeps the sheet ID and the last synced values, to tell which side
  changed. Only one sync runs at a time (scripts/.kb_sheet_sync.lock).

Usage: kb_sheet_sync.py [--dry-run]
"""

import argparse
import dataclasses
import datetime as dt
import json
import os
import pathlib
import re
import subprocess
import sys

from kb_tasks import (
    ROOT,
    STATE_FILE,
    Config,
    ConfigError,
    Task,
    actors,
    assign_ids,
    load_config,
    next_number,
    parse_plazo,
    plazo_error,
    priority_key,
    read_tasks,
    task_files,
    with_id,
)

LOCK_FILE = ROOT / "scripts" / ".kb_sheet_sync.lock"
COLUMN_HEADERS = {
    "id": "ID",
    "num": "Nº",
    "tarea": "Tarea",
    "donde": "Dónde",
    "quien": "Quién",
    "plazo": "Plazo",
    "estado": "Estado",
    "espera": "Esperando a",
    "depende": "Depende de",
    "novedad": "Última novedad",
}
DEFAULT_COLUMNS = ("tarea", "donde", "quien", "plazo", "estado", "espera", "depende", "id")
# The fields both sides can write, by their config name. `estado` carries Esperando a with it.
WRITABLE = {"tarea": "titulo", "quien": "quien", "plazo": "plazo", "estado": "estado"}
WRITABLE["depende"] = "depende"
MERGED = tuple(WRITABLE.values())
FIELD_COLUMN = {field: column for column, field in WRITABLE.items()}
# Columns only the KB fills; out of kb_writes, the sync keeps what the cell says.
KB_ONLY = ("donde", "novedad")
SHEET_KEYS = {"title", "gws", "tab", "columns", "headers", "kb_writes", "sheet_writes"}
SHEET_KEYS |= {"include", "closed_days", "keep_closed", "missing_warning_from", "labels"}
SHEET_KEYS |= {"boards", "by", "filter_views", "order"}
ESTADOS = ("Pendiente", "En marcha", "Esperando", "Hecha", "Descartada")
CLOSED = {"Hecha", "Descartada"}
BOX_ESTADO = {" ": "Pendiente", "/": "En marcha", "x": "Hecha", "-": "Descartada"}
ESTADO_BOX = {v: k for k, v in BOX_ESTADO.items()}
LABELS = {
    "titulo": "Tarea",
    "quien": "Quién",
    "plazo": "Plazo",
    "estado": "Estado",
    "espera": "Esperando a",
    "depende": "Depende de",
    "donde": "Dónde",
    "novedad": "Última novedad",
}
# A cell the sync could not read: the KB value replaces it, or the cell stays as it was.
UNREADABLE = "\ufffd"
MISSING = object()  # a field the last sync did not record
SHEETS_EPOCH = dt.date(1899, 12, 30)
DATE_FORMAT = {"type": "DATE", "pattern": "ddd d-m-yy"}  # plazo in a new sheet
DEFAULT_INDENT = "  "
WIKILINK_RE = re.compile(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]")
SUBITEM_RE = re.compile(r"^(\s+)- ")
DEP_SPLIT_RE = re.compile(r"[,;\s]+")
DMY_RE = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4})")
DAY_MONTH_RE = re.compile(r"(\d{1,2})-(\d{1,2})")
ISO_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


class SyncError(Exception):
    """A failure that stops the sync; the message says what to do."""


@dataclasses.dataclass(frozen=True)
class SheetConfig:
    """The `[sheet]` section of scripts/kb_tasks.toml."""

    title: str
    gws: tuple[str, ...]
    tab: str = "Tareas"
    columns: tuple[str, ...] = DEFAULT_COLUMNS
    headers: dict[str, str] = dataclasses.field(default_factory=dict)
    kb_writes: frozenset[str] = frozenset((*MERGED, *KB_ONLY))
    sheet_writes: frozenset[str] = frozenset(MERGED)
    include: str = "all"
    order: str = "priority"  # or "id": rows by task number, closed ones in place
    closed_days: int = 7
    keep_closed: bool = False
    missing_warning_from: int = 0
    labels: dict[str, str] = dataclasses.field(default_factory=dict)
    boards: tuple[str, ...] = ("Próximos días", "Tablero")
    by: tuple[str, str, tuple[str, ...]] | None = None  # column, board title, lane values
    filter_views: bool = True

    def header(self, column: str) -> str:
        """The header of a column in the sheet."""
        return self.headers.get(column, COLUMN_HEADERS[column])

    def merged(self) -> tuple[str, ...]:
        """The merged fields whose column the sheet has."""
        return tuple(f for f in MERGED if FIELD_COLUMN[f] in self.columns)

    def label(self, handle: str) -> str:
        """How the sheet shows an actor: its configured label, or the handle without @."""
        return self.labels.get(handle, handle.lstrip("@").capitalize())

    @property
    def id_column(self) -> str:
        """`id` (the whole ID) or `num` (the number without the prefix)."""
        return "id" if "id" in self.columns else "num"


def _writable(values: list[str], key: str) -> frozenset[str]:
    names = {**WRITABLE, **{c: c for c in KB_ONLY}} if key == "kb_writes" else WRITABLE
    unknown = sorted(set(values) - set(names))
    if unknown:
        raise ConfigError(f"[sheet] {key}: unknown {unknown}; use some of {sorted(names)}")
    return frozenset(names[v] for v in values)


def _choice(raw: dict, key: str, choices: tuple[str, ...]) -> None:
    if raw.get(key, choices[0]) not in choices:
        raise ConfigError(f"[sheet] {key} must be one of {list(choices)}")


def _columns(raw: dict) -> tuple[str, ...]:
    columns = tuple(raw.get("columns", DEFAULT_COLUMNS))
    bad = sorted(set(columns) - set(COLUMN_HEADERS))
    if bad:
        raise ConfigError(f"[sheet] columns: unknown {bad}; use some of {sorted(COLUMN_HEADERS)}")
    if not {"id", "num"} & set(columns) or "tarea" not in columns:
        raise ConfigError("[sheet] columns need `tarea` and an `id` or `num` column")
    return columns


def sheet_config(cfg: Config) -> SheetConfig:
    """Read and validate the `[sheet]` section.

    Raises:
        ConfigError: if it is missing or has unknown keys, columns or field names.
    """
    raw = dict(cfg.sheet)
    if not raw.get("title") or not raw.get("gws"):
        raise ConfigError("kb_tasks.toml has no [sheet] with `title` and `gws`")
    unknown = sorted(set(raw) - SHEET_KEYS)
    if unknown:
        raise ConfigError(f"[sheet]: unknown keys {unknown}")
    raw["columns"], raw["gws"] = _columns(raw), tuple(raw["gws"])
    for key in ("kb_writes", "sheet_writes"):
        if key in raw:
            raw[key] = _writable(raw[key], key)
    _choice(raw, "include", ("all", "hoja"))
    _choice(raw, "order", ("priority", "id"))
    if "boards" in raw:
        raw["boards"] = tuple(raw["boards"])
    if "by" in raw:
        raw["by"] = _by_board(raw["by"], raw["columns"])
    return SheetConfig(**raw)


def _by_board(by: dict, columns: tuple[str, ...]) -> tuple[str, str, tuple[str, ...]]:
    column, title, values = by.get("column"), by.get("title"), by.get("values")
    if column not in ("donde", "quien") or column not in columns:
        raise ConfigError("[sheet.by] column must be `donde` or `quien`, and be a sheet column")
    if not isinstance(title, str) or not isinstance(values, list) or not values:
        raise ConfigError("[sheet.by] needs a `title` and a list of `values`")
    return column, title, tuple(str(v) for v in values)


@dataclasses.dataclass
class Row:
    """A row of the sheet's task tab, in sheet terms (labels, ISO dates)."""

    tid: str
    titulo: str = ""
    donde: str = ""
    quien: str = ""
    plazo: str | None = None
    estado: str = "Pendiente"
    espera: str = ""
    depende: str = ""
    novedad: str = ""
    # What an unreadable cell said, by column: written back unless the KB replaces it.
    raw: dict[str, object] = dataclasses.field(default_factory=dict)

    def merged(self, field: str) -> object:
        """A merged field's value; `estado` is the pair (Estado, Esperando a)."""
        return (self.estado, self.espera) if field == "estado" else getattr(self, field)

    def set_merged(self, field: str, value: object) -> None:
        """Set a merged field from its value."""
        if field == "estado" and isinstance(value, tuple):
            self.estado, self.espera = value
        else:
            setattr(self, field, value)


@dataclasses.dataclass
class Plan:
    """Everything a sync is going to change."""

    today: str
    kb_lines: dict[tuple[str, int], str] = dataclasses.field(default_factory=dict)
    kb_history: dict[tuple[str, int], list[str]] = dataclasses.field(default_factory=dict)
    kb_new: list[Task] = dataclasses.field(default_factory=list)
    rows: list[Row] = dataclasses.field(default_factory=list)
    kept_rows: list[Row] = dataclasses.field(default_factory=list)
    # Fields in conflict keep their last synced value, so the conflict shows until it is solved.
    held: dict[str, dict[str, object]] = dataclasses.field(default_factory=dict)
    state: dict[str, dict] = dataclasses.field(default_factory=dict)
    report: list[str] = dataclasses.field(default_factory=list)
    warnings: list[str] = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class Context:
    """What the planning steps share: config, notes, actors and the ID counter."""

    cfg: Config
    scfg: SheetConfig
    notes: dict[str, list[str]]
    handles: dict[str, str]  # sheet label → @handle, for the actors that can hold work
    waits: dict[str, str] = dataclasses.field(default_factory=dict)  # same, for every actor
    today: dt.date = dataclasses.field(default_factory=dt.date.today)
    number: int = 1

    def new_id(self) -> str:
        """The next free task ID."""
        tid = f"{self.cfg.prefix}-{self.number:04d}"
        self.number += 1
        return tid


def normalize_depende(raw: str) -> str:
    """The `depende` IDs as `T-0001, T-0002`, uppercase and comma-separated."""
    return ", ".join(part.upper() for part in DEP_SPLIT_RE.split(raw.strip()) if part)


def clean_text(text: str) -> str:
    """The task text as the sheet shows it: wiki-links as their label, no code quotes."""
    text = WIKILINK_RE.sub(lambda m: m.group(2) or m.group(1), text)
    return text.replace("`", "").strip()


def unreadable(value: object) -> bool:
    """Whether a sheet value, or part of the estado pair, could not be read."""
    return value == UNREADABLE or (isinstance(value, tuple) and UNREADABLE in value)


def espera_cell(espera: str, scfg: SheetConfig) -> str:
    """`espera` as the sheet shows it: actors by their label, dates as d-m."""
    return ", ".join(_wait_label(p.strip(), scfg) for p in espera.split(",") if p.strip())


def _wait_label(part: str, scfg: SheetConfig) -> str:
    if part.startswith("@"):
        return scfg.label(part)
    if ISO_DATE_RE.fullmatch(part):
        try:
            day = dt.date.fromisoformat(part)
        except ValueError:
            return part
        return f"{day.day}-{day.month}"
    return part


def espera_from_cell(text: str, ctx: Context) -> str:
    """«Esperando a» in KB terms: labels as handles, a d-m as its next date from today."""
    return ", ".join(_wait_handle(p.strip(), ctx) for p in text.split(",") if p.strip())


def _wait_handle(part: str, ctx: Context) -> str:
    if part in ctx.waits:
        return ctx.waits[part]
    if m := DAY_MONTH_RE.fullmatch(part):
        return next_date(int(m.group(1)), int(m.group(2)), ctx.today) or part
    return part


def next_date(day: int, month: int, today: dt.date) -> str | None:
    """The ISO date of the next day-month on or after today; None if there is no such day."""
    try:
        date = dt.date(today.year, month, day)
        if date < today:
            date = dt.date(today.year + 1, month, day)
    except ValueError:
        return None
    return date.isoformat()


def kb_estado(task: Task) -> str:
    """The sheet Estado of a task: open with `espera` is Esperando."""
    if task.is_open and task.fields.get("espera"):
        return "Esperando"
    return BOX_ESTADO.get(task.box, "Pendiente")


def place_label(cfg: Config, rel: str, lines: list[str]) -> str:
    """The Dónde of a note: its `places` name, its front-matter title, or its file name."""
    if rel in cfg.places:
        return cfg.places[rel]
    if lines and lines[0] == "---":
        for line in lines[1:]:
            if line == "---":
                break
            if line.startswith("title:"):
                return line.split(":", 1)[1].strip().strip("\"'")
    return pathlib.PurePosixPath(rel).stem


def novedad(task: Task) -> str:
    """The last dated `Contexto` step, as «d-m: text»."""
    dated = [(date, text) for kind, date, text in task.subs if kind == "Contexto" and date]
    if not dated:
        return ""
    date, text = sorted(dated, key=lambda d: d[0])[-1]
    day = dt.date.fromisoformat(date)
    return f"{day.day}-{day.month}: {text}"


def task_values(task: Task, scfg: SheetConfig) -> dict[str, object]:
    """The merged fields of a task in sheet terms."""
    espera = task.fields.get("espera", "") if task.is_open else ""
    return {
        "titulo": task.fields.get("hoja") or clean_text(task.text),
        "quien": ", ".join(scfg.label(h) for h in task.owners),
        "plazo": task.due,
        "estado": (kb_estado(task), espera_cell(espera, scfg)),
        "depende": normalize_depende(task.fields.get("depende", "")),
    }


def task_row(task: Task, ctx: Context) -> Row:
    """The sheet row of a KB task."""
    row = Row(tid=task.tid, novedad=novedad(task))
    row.donde = place_label(ctx.cfg, task.rel, ctx.notes.get(task.rel, []))
    for field, value in task_values(task, ctx.scfg).items():
        row.set_merged(field, value)
    return row


def decide(kb: object, sheet: object, base: dict, field: str, writes: tuple[bool, bool]) -> str:
    """Which side a merged field goes to, with the last sync as the reference.

    Args:
        kb: The KB value.
        sheet: The sheet value.
        base: The last synced values of the task (empty if there are none).
        field: The merged field.
        writes: Whether the KB, and whether the sheet, may write the field.

    Returns:
        "" (equal, or neither side writes it), "hoja" (the sheet takes the KB value), "kb" (the
        KB takes the sheet value), "restaura" (the sheet changed a field only the KB writes) or
        "conflicto" (changed on both sides: nothing is touched).
    """
    kb_writes, sheet_writes = writes
    if sheet == kb:
        return ""
    if unreadable(sheet):
        return "hoja" if kb_writes else ""
    has_base, last = field in base, base.get(field)
    if kb_writes and sheet_writes:
        return _two_way(kb, sheet, has_base, last)
    if kb_writes:
        return "restaura" if has_base and sheet != last else "hoja"
    return "kb" if sheet_writes else ""


def _two_way(kb: object, sheet: object, has_base: bool, last: object) -> str:
    """The side of a field both may write: the one that did not change takes the other's value.

    Without a last sync, an empty sheet cell (a new column) takes the KB value.
    """
    if has_base and kb == last:
        return "kb"
    sheet_unchanged = sheet == last if has_base else sheet in (None, "", ("Pendiente", ""))
    return "hoja" if sheet_unchanged else "conflicto"


def base_of(entry: dict | None) -> dict:
    """The last synced values of a task, with the estado pair rebuilt."""
    base = dict(entry or {})
    if "estado" in base:
        base["estado"] = (base["estado"], base.get("espera", ""))
    return base


def field_changes(field: str, old: object, new: object) -> list[tuple[str, str, str]]:
    """The label and the old and new text of each part of a field that changed."""
    if isinstance(old, tuple) and isinstance(new, tuple):
        pairs = [("Estado", old[0], new[0]), ("Esperando a", old[1], new[1])]
    else:
        pairs = [(LABELS[field], old, new)]
    if field == "titulo":
        return [(label, f"«{a}»", f"«{b}»") for label, a, b in pairs if a != b]
    return [(label, show(a), show(b)) for label, a, b in pairs if a != b]


def history_lines(field: str, old: object, new: object, today: str) -> list[str]:
    """The dated lines a change made in the sheet leaves in the KB."""
    return [f"{label} ({today}, hoja): {a} → {b}" for label, a, b in field_changes(field, old, new)]


def set_estado(task: Task, estado: str, espera: str, warnings: list[str]) -> None:
    """Apply an Estado and Esperando a from the sheet to the task's box and `espera`."""
    if estado in CLOSED:
        task.box = ESTADO_BOX[estado]
        task.fields.pop("espera", None)
        return
    if estado == "Esperando":
        task.box = "/" if task.box == "/" else " "
        if not espera:
            espera = "?"
            warnings.append(f"{task.tid}: Esperando without «Esperando a»; espera: ? in the KB")
    else:
        task.box = ESTADO_BOX[estado]
        if espera:
            warnings.append(f"{task.tid}: «Esperando a» filled with Estado {estado}; now waiting")
    if espera:
        task.fields["espera"] = espera
    else:
        task.fields.pop("espera", None)


def set_field(task: Task, field: str, value: object, ctx: Context, warnings: list[str]) -> None:
    """Apply a sheet value of a merged field to the task."""
    if field == "estado" and isinstance(value, tuple):
        set_estado(task, value[0], espera_from_cell(value[1], ctx), warnings)
        return
    text = "" if value is None else str(value)
    if field == "titulo":
        task.text = text
        return
    if field == "plazo":
        task.fields["plazo"] = text or "—"
        return
    if field == "quien":
        text = ", ".join(ctx.handles[label] for label in text.split(", ") if label)
    key = "owner" if field == "quien" else field
    if text:
        task.fields[key] = text
    else:
        task.fields.pop(key, None)


def writes_for(task: Task, field: str, scfg: SheetConfig) -> tuple[bool, bool]:
    """Whether the KB and the sheet may write a field of this task."""
    if field == "titulo" and task.fields.get("hoja"):
        return False, False
    return field in scfg.kb_writes, field in scfg.sheet_writes


def take_from_sheet(task: Task, field: str, row: Row, ctx: Context, plan: Plan) -> None:
    """Apply a field changed in the sheet to the task and leave its history lines."""
    before = task_values(task, ctx.scfg)[field]
    set_field(task, field, row.merged(field), ctx, plan.warnings)
    after = task_values(task, ctx.scfg)[field]
    lines = history_lines(field, before, after, plan.today)
    plan.kb_history.setdefault((task.rel, task.line), []).extend(lines)
    plan.report += [f"KB ← hoja  {task.tid} {line}" for line in lines]


def show(value: object) -> str:
    """A cell value as the report and the history show it."""
    if value == UNREADABLE:
        return "(unreadable)"
    return "—" if value in (None, "") else str(value)


def report_side(tid: str, field: str, side: str, values: tuple[object, object], plan: Plan) -> None:
    """Report a field the sheet takes from the KB, restores or leaves in conflict.

    `values` are the sheet value and the KB value.
    """
    if side in ("hoja", "restaura"):
        changes = field_changes(field, *values)
        plan.report += [f"hoja ← KB  {tid} {label}: {a} → {b}" for label, a, b in changes]
    if side == "restaura":
        plan.warnings.append(f"{tid}: «{LABELS[field]}» is written by the KB; restored")
    elif side == "conflicto":
        plan.warnings.append(f"{tid}: «{LABELS[field]}» changed on both sides; left as it is")


def stop_waiting(row: Row, base: dict) -> None:
    """Leaving Esperando with «Esperando a» untouched ends the wait: the cell counts as empty."""
    last = base.get("estado")
    if not (isinstance(last, tuple) and last[0] == "Esperando"):
        return
    if row.estado not in ("Esperando", UNREADABLE) and row.espera == last[1]:
        row.espera = ""


def merge_task(task: Task, row: Row, entry: dict | None, ctx: Context, plan: Plan) -> Row:
    """Reconcile a KB task with its row; return the row to write and record the changes."""
    base, kb = base_of(entry), task_values(task, ctx.scfg)
    if "espera" not in ctx.scfg.columns:
        waiting = row.estado == "Esperando" and task.is_open
        row.espera = espera_cell(task.fields.get("espera", ""), ctx.scfg) if waiting else ""
    stop_waiting(row, base)
    original, sheet_kept = task.render(), {}
    for field in ctx.scfg.merged():
        writes = writes_for(task, field, ctx.scfg)
        side = decide(kb[field], row.merged(field), base, field, writes)
        if side == "kb":
            take_from_sheet(task, field, row, ctx, plan)
        else:
            report_side(task.tid, field, side, (row.merged(field), kb[field]), plan)
        if side in ("", "conflicto"):
            sheet_kept[field] = row.merged(field)
        if side == "conflicto" or (side == "" and unreadable(row.merged(field))):
            plan.held.setdefault(task.tid, {})[field] = base.get(field, MISSING)
    if task.render() != original:
        plan.kb_lines[(task.rel, task.line)] = task.render()
    return final_row(task, row, sheet_kept, ctx, plan)


def final_row(task: Task, row: Row, sheet_kept: dict[str, object], ctx: Context, plan: Plan) -> Row:
    """The row to write: the task's values, with the cells the sheet keeps."""
    final = task_row(task, ctx)
    for field, value in sheet_kept.items():
        final.set_merged(field, value)
    for column in KB_ONLY:
        old, new = getattr(row, column), getattr(final, column)
        if column not in ctx.scfg.kb_writes:
            setattr(final, column, old)
        elif column in ctx.scfg.columns and old != new:
            report_side(task.tid, column, "hoja", (old, new), plan)
    final.raw = row.raw
    return final


def parse_quien(value: str, handles: dict[str, str]) -> str:
    """The Quién cell, or UNREADABLE if it names someone who is not an actor."""
    labels = [label.strip() for label in value.split(",") if label.strip()]
    if any(label not in handles for label in labels):
        return UNREADABLE
    return ", ".join(labels)


def cell_to_plazo(value: object) -> str | None:
    """The Plazo cell (a Sheets serial number or text) as an ISO date.

    Raises:
        ValueError: if the text is not a date.
    """
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return (SHEETS_EPOCH + dt.timedelta(days=int(value))).isoformat()
    text = str(value).strip()
    if not text:
        return None
    if m := DMY_RE.fullmatch(text):
        return dt.date(int(m.group(3)), int(m.group(2)), int(m.group(1))).isoformat()
    return parse_plazo(text)


def plazo_to_cell(plazo: str | None) -> int | str:
    """The Sheets serial number of an ISO date, or empty."""
    if not plazo or plazo == UNREADABLE:
        return ""
    return (dt.date.fromisoformat(plazo) - SHEETS_EPOCH).days


def row_tid(value: object, column: str, cfg: Config) -> str:
    """The task ID of a row from its ID or Nº cell."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f"{cfg.prefix}-{int(value):04d}"
    text = str(value).strip()
    if column == "num" and text.isdigit():
        return f"{cfg.prefix}-{int(text):04d}"
    return text


def parse_estado(n: int, text: str, warnings: list[str]) -> str:
    """The Estado cell; an empty one is Pendiente."""
    if not text:
        return "Pendiente"
    if text not in ESTADOS:
        warnings.append(f"fila {n}: Estado «{text}» is not valid; ignored")
        return UNREADABLE
    return text


def parse_row(n: int, values: list, ctx: Context, warnings: list[str]) -> Row | None:
    """The cells of sheet row `n` as a Row; None for an empty row."""
    columns = ctx.scfg.columns
    cells = dict(zip(columns, [*values, *[""] * len(columns)], strict=False))
    tid = row_tid(cells[ctx.scfg.id_column], ctx.scfg.id_column, ctx.cfg)
    text = {k: str(v).strip() for k, v in cells.items()}
    if not text["tarea"] and not tid:
        return None
    row = Row(tid=tid, titulo=text["tarea"], donde=text.get("donde", ""))
    row.espera, row.novedad = text.get("espera", ""), text.get("novedad", "")
    row.depende = normalize_depende(text.get("depende", ""))
    row.estado = parse_estado(n, text.get("estado", ""), warnings)
    row.quien = parse_quien(text.get("quien", ""), ctx.handles)
    if row.quien == UNREADABLE:
        warnings.append(f"fila {n}: Quién «{text['quien']}» is not an actor; ignored")
    try:
        row.plazo = cell_to_plazo(cells.get("plazo", ""))
    except ValueError:
        warnings.append(f"fila {n}: Plazo «{cells['plazo']}» is not a date; ignored")
        row.plazo = UNREADABLE
    row.raw = {c: cells[c] for c in ("quien", "plazo", "estado") if getattr(row, c) == UNREADABLE}
    return row


def new_task_from_row(row: Row, rel: str, ctx: Context) -> Task:
    """The KB task of a new sheet row, ready to be written into `rel`."""
    plazo = row.plazo if row.plazo not in (None, UNREADABLE) else "—"
    fields = {"plazo": str(plazo), "complejidad": "medium"}
    owners = [ctx.handles[label] for label in row.quien.split(", ") if label in ctx.handles]
    if owners:
        fields["owner"] = ", ".join(owners)
    if row.espera or row.estado == "Esperando":
        fields["espera"] = espera_from_cell(row.espera, ctx) or "?"
    if row.depende:
        fields["depende"] = row.depende
    if ctx.scfg.include == "hoja":
        fields["hoja"] = row.titulo
    estado = row.estado if row.estado in ESTADO_BOX else "Pendiente"
    return Task(ROOT / rel, 0, ESTADO_BOX[estado], row.tid, row.titulo, fields)


def target_note(row: Row, ctx: Context) -> str | None:
    """The note for a new sheet row: its Dónde's note, else the inbox; it needs the heading."""
    by_label = {place_label(ctx.cfg, rel, lines): rel for rel, lines in ctx.notes.items()}
    by_label |= {label: rel for rel, label in ctx.cfg.places.items()}
    for rel in (by_label.get(row.donde), ctx.cfg.inbox):
        if rel and ctx.cfg.heading in ctx.notes.get(rel, []):
            return rel
    return None


def add_new_row(row: Row, ctx: Context, plan: Plan) -> Row | None:
    """Plan the KB task of a new sheet row and return its row; None if it stays out."""
    if not ctx.scfg.sheet_writes:
        plan.warnings.append(f"new row «{row.titulo}»: the sheet writes nothing; add it in the KB")
        plan.kept_rows.append(row)
        return None
    rel = target_note(row, ctx)
    if rel is None:
        plan.warnings.append(f"new row «{row.titulo}»: no note for Dónde «{row.donde}»; kept out")
        plan.kept_rows.append(row)
        return None
    row.tid = ctx.new_id()
    task = new_task_from_row(row, rel, ctx)
    plan.kb_new.append(task)
    plan.report.append(f"new from the sheet  {row.tid} «{row.titulo}» → {rel}")
    return task_row(task, ctx)


def merge_rows(
    rows: list[Row], tasks: dict[str, Task], state: dict, ctx: Context, plan: Plan
) -> dict:
    """Reconcile each sheet row with its task; return the rows that stay, by task ID."""
    kept: dict[str, Row] = {}
    for row in rows:
        if row.tid and row.tid in kept:
            plan.warnings.append(f"{row.tid} is repeated in the sheet; the first row counts")
            plan.kept_rows.append(row)
        elif not row.tid:
            if new_row := add_new_row(row, ctx, plan):
                kept[new_row.tid] = new_row
        elif row.tid in tasks:
            kept[row.tid] = merge_task(tasks[row.tid], row, state.get(row.tid), ctx, plan)
        elif row.tid in state:
            plan.report.append(f"out of the sheet  {row.tid}: no longer in the KB")
        else:
            plan.warnings.append(f"{row.tid} is in the sheet but not in the KB; the row is kept")
            plan.kept_rows.append(row)
    return kept


def add_missing(tasks: dict[str, Task], kept: dict, state: dict, ctx: Context, plan: Plan) -> None:
    """Give a row to the open tasks that should have one and do not."""
    for tid, task in tasks.items():
        if tid in kept or not task.is_open:
            continue
        if ctx.scfg.include == "hoja" and not task.fields.get("hoja"):
            number, start = int(tid.split("-")[1]), ctx.scfg.missing_warning_from
            if start and number >= start:
                plan.warnings.append(f"{tid} has no `hoja:`, so it gets no row ({task.rel})")
            continue
        if tid in state:
            plan.warnings.append(f"{tid}: the row was not in the sheet; added again")
        kept[tid] = task_row(task, ctx)
        plan.report.append(f"hoja ← KB  {tid} new row «{kept[tid].titulo}»")


def state_entry(row: Row, held: dict[str, object]) -> dict[str, object]:
    """What the state keeps of a row: the merged fields, with Estado and Esperando a apart.

    A field in conflict keeps its last synced value, or stays out if it had none.
    """
    values = {f: row.merged(f) for f in MERGED} | held
    entry: dict[str, object] = {}
    for field, value in values.items():
        if value is MISSING:
            continue
        if field == "estado" and isinstance(value, tuple):
            entry["estado"], entry["espera"] = value
        else:
            entry[field] = value
    return entry


def order_rows(
    kept: dict[str, Row], tasks: dict[str, Task], state: dict, ctx: Context, plan: Plan
) -> None:
    """Order the rows like `make todos`, drop old closed ones and prepare the state."""
    today = dt.date.fromisoformat(plan.today)
    limit = (today - dt.timedelta(days=ctx.scfg.closed_days)).isoformat()
    open_rows, closed = [], []
    for tid, row in kept.items():
        entry = state_entry(row, plan.held.get(tid, {}))
        if row.estado in CLOSED:
            entry["cerrada"] = state.get(tid, {}).get("cerrada") or plan.today
            if not ctx.scfg.keep_closed and str(entry["cerrada"]) < limit:
                plan.report.append(f"out of the sheet  {tid}: closed on {entry['cerrada']}")
                continue
            closed.append((str(entry["cerrada"]), tid, row))
        else:
            key = priority_key(tasks[tid]) if tid in tasks else ("9999-12-31", 9, tid, 0)
            open_rows.append((key, row))
        plan.state[tid] = entry
    ordered = [row for _, row in sorted(open_rows, key=lambda r: r[0])]
    ordered += [row for _, _, row in sorted(closed, key=lambda c: (c[0], c[1]), reverse=True)]
    if ctx.scfg.order == "id":
        ordered.sort(key=lambda row: row.tid)
    plan.rows = ordered + plan.kept_rows
    plan.state = {k: plan.state[k] for k in sorted(plan.state)}


def index_by_id(tasks: list[Task], plan: Plan) -> dict[str, Task]:
    """The KB tasks that have an ID, warning about repeated IDs."""
    by_id: dict[str, Task] = {}
    for task in tasks:
        if not task.tid:
            continue
        if task.tid in by_id:
            plan.warnings.append(f"{task.tid} is repeated in the KB ({task.rel}); ignored")
        else:
            by_id[task.tid] = task
    return by_id


def plan_sync(
    tasks: list[Task], rows: list[Row], state: dict, ctx: Context, today: dt.date
) -> Plan:
    """Work out the changes of a sync without writing anything."""
    plan, ctx.today = Plan(today=today.isoformat()), today
    used = {t.tid for t in tasks if t.tid} | {r.tid for r in rows if r.tid} | set(state)
    for rel, new in assign_ids(ctx.cfg, tasks, used).items():
        for number, tid in new.items():
            plan.kb_lines[(rel, number)] = with_id(ctx.notes[rel][number - 1], tid)
    if plan.kb_lines:
        plan.report.append(f"new IDs in the KB: {len(plan.kb_lines)}")
    ctx.number = next_number(ctx.cfg, used | {t.tid for t in tasks if t.tid})
    by_id = index_by_id(tasks, plan)
    kept = merge_rows(rows, by_id, state, ctx, plan)
    add_missing(by_id, kept, state, ctx, plan)
    order_rows(kept, by_id, state, ctx, plan)
    return plan


def note_indent(lines: list[str]) -> str:
    """The indent of the note's first sub-item, or the default one."""
    for line in lines:
        if m := SUBITEM_RE.match(line):
            return m.group(1)
    return DEFAULT_INDENT


def sub_indent(lines: list[str], index: int) -> str:
    """The indent of a task's sub-items, or the note's."""
    if index + 1 < len(lines) and (m := SUBITEM_RE.match(lines[index + 1])):
        return m.group(1)
    return note_indent(lines)


def block_end(lines: list[str], index: int) -> int:
    """The index after a task's last indented sub-item (blank lines inside do not end it)."""
    end = last = index + 1
    while end < len(lines) and (not lines[end].strip() or lines[end][0] in " \t"):
        if lines[end].strip():
            last = end + 1
        end += 1
    return last


def insert_point(lines: list[str], heading: str) -> int:
    """Where new tasks go: before the section's first task, or after its last line of text."""
    start = lines.index(heading) + 1
    end = start
    while end < len(lines) and not lines[end].startswith(("## ", "---")):
        end += 1
    at = start
    for index in range(start, end):
        if lines[index].startswith("- ["):
            return index
        if lines[index].strip():
            at = index + 1
    return at


def apply_to_file(lines: list[str], rel: str, plan: Plan, heading: str) -> list[str]:
    """A note's lines with the changed task lines, the history and the new tasks."""
    out = list(lines)
    touched = {n for f, n in plan.kb_lines if f == rel} | {
        n for f, n in plan.kb_history if f == rel
    }
    for number in sorted(touched, reverse=True):
        index = number - 1
        history = plan.kb_history.get((rel, number), [])
        if history:
            indent, end = sub_indent(out, index), block_end(out, index)
            out[end:end] = [f"{indent}- {h}" for h in history]
        if (rel, number) in plan.kb_lines:
            out[index] = plan.kb_lines[(rel, number)]
    new = [t for t in plan.kb_new if t.rel == rel]
    if new:
        at, indent = insert_point(out, heading), note_indent(out)
        block = []
        for task in new:
            block += [task.render(), f"{indent}- Creada en la hoja el {plan.today}."]
        out[at:at] = block
    return out


def column_letter(index: int) -> str:
    """The letter of a 0-based column index (A, B, …, Z, AA, …)."""
    letters = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        letters = chr(65 + rest) + letters
    return letters


def row_cells(row: Row, scfg: SheetConfig) -> list:
    """The cells of a row in the configured column order."""
    cells = {
        "id": row.tid,
        "num": int(row.tid.split("-")[1]) if "-" in row.tid else row.tid,
        "tarea": row.titulo,
        "donde": row.donde,
        "quien": row.quien,
        "plazo": plazo_to_cell(row.plazo),
        "estado": row.estado,
        "espera": row.espera,
        "depende": row.depende,
        "novedad": row.novedad,
    }
    for column, value in (("quien", row.quien), ("plazo", row.plazo), ("estado", row.estado)):
        if value == UNREADABLE:
            cells[column] = row.raw.get(column, "")
    return [cells[column] for column in scfg.columns]


def gws(
    scfg: SheetConfig, *args: str, params: dict | None = None, body: dict | None = None
) -> dict:
    """Call gws through the KB's wrapper and return the JSON response.

    Raises:
        SyncError: if gws exits with an error or does not answer JSON.
    """
    wrapper = [str(ROOT / scfg.gws[0]), *scfg.gws[1:]]
    cmd = [*wrapper, *args]
    if params is not None:
        cmd += ["--params", json.dumps(params)]
    if body is not None:
        cmd += ["--json", json.dumps(body, ensure_ascii=False)]
    result = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=120)
    if result.returncode != 0:
        detail = (result.stderr.strip() or result.stdout.strip())[-800:]
        raise SyncError(f"gws {' '.join(args)} failed: {detail}")
    out = result.stdout
    start = out.find("{")
    if start < 0:
        return {}
    try:
        return json.loads(out[start:])
    except json.JSONDecodeError as err:
        raise SyncError(f"gws {' '.join(args)} did not answer JSON: {out[-300:]}") from err


def read_rows(spreadsheet_id: str, ctx: Context) -> tuple[list[Row], list[str], int]:
    """The rows of the task tab, the format warnings and how many rows there were.

    Raises:
        SyncError: if the header row is not the configured columns (with nothing to their
            right, which would lose its row when the rows are rewritten), or a row's ID is not
            one of this KB's (after a prefix change, rename the sheet's IDs too).
    """
    scfg = ctx.scfg
    params = {"spreadsheetId": spreadsheet_id, "range": scfg.tab}
    params |= {"valueRenderOption": "UNFORMATTED_VALUE", "dateTimeRenderOption": "SERIAL_NUMBER"}
    values = gws(scfg, "sheets", "spreadsheets", "values", "get", params=params).get("values", [])
    expected = [scfg.header(c) for c in scfg.columns]
    found = [str(v).strip() for v in (values[0] if values else [])]
    while found and not found[-1]:
        found.pop()
    if found != expected:
        raise SyncError(f"row 1 of «{scfg.tab}» is {found}, but kb_tasks.toml says {expected}")
    rows, warnings, foreign = [], [], []
    for n, cells in enumerate(values[1:], 2):
        if row := parse_row(n, list(cells), ctx, warnings):
            rows.append(row)
            if row.tid and not ctx.cfg.tid_re.fullmatch(row.tid):
                foreign.append(f"fila {n} «{row.tid}»")
    if foreign:
        shown = ", ".join(foreign[:5]) + (" …" if len(foreign) > 5 else "")
        raise SyncError(
            f"{len(foreign)} row ID(s) are not {ctx.cfg.prefix}-####: {shown}. Fix the ID column; "
            "after a prefix change, rename the sheet's IDs with the KB's and the state's"
        )
    return rows, warnings, len(values) - 1


def write_rows(spreadsheet_id: str, rows: list[Row], old_count: int, scfg: SheetConfig) -> None:
    """Rewrite the task tab from row 2 and clear the rows left over."""
    values = [row_cells(r, scfg) for r in rows]
    values += [[""] * len(scfg.columns)] * max(0, old_count - len(rows))
    if not values:
        return
    last = column_letter(len(scfg.columns) - 1)
    params = {"spreadsheetId": spreadsheet_id, "range": f"{scfg.tab}!A2:{last}{len(values) + 1}"}
    params["valueInputOption"] = "RAW"
    gws(scfg, "sheets", "spreadsheets", "values", "update", params=params, body={"values": values})
    if "plazo" in scfg.columns:
        format_plazo_column(spreadsheet_id, scfg, len(values))


def format_plazo_column(spreadsheet_id: str, scfg: SheetConfig, count: int) -> None:
    """Give the plazo cell of the first `count` rows the date format of row 2 (or DATE_FORMAT).

    The sync writes a plazo as a serial number, which reads as a date only in a cell with a date
    format, and a sheet may have that format only on the rows it had when it was set up. It uses
    updateCells, not repeatCell, which skips the rows a filter hides.
    """
    index = scfg.columns.index("plazo")
    fields = "sheets(properties(sheetId),data(rowData(values(userEnteredFormat(numberFormat)))))"
    params = {"spreadsheetId": spreadsheet_id, "fields": fields}
    params["ranges"] = f"'{scfg.tab}'!{column_letter(index)}2"
    sheet = gws(scfg, "sheets", "spreadsheets", "get", params=params)["sheets"][0]
    row = (sheet.get("data") or [{}])[0].get("rowData") or [{}]
    cell = (row[0].get("values") or [{}])[0]
    number_format = cell.get("userEnteredFormat", {}).get("numberFormat", {})
    if number_format.get("type") not in {"DATE", "DATE_TIME"}:
        number_format = DATE_FORMAT
    start = {"sheetId": sheet["properties"]["sheetId"], "rowIndex": 1, "columnIndex": index}
    rows = [{"values": [{"userEnteredFormat": {"numberFormat": number_format}}]}] * count
    request = {"start": start, "rows": rows, "fields": "userEnteredFormat.numberFormat"}
    body = {"requests": [{"updateCells": request}]}
    gws(
        scfg,
        "sheets",
        "spreadsheets",
        "batchUpdate",
        params={"spreadsheetId": spreadsheet_id},
        body=body,
    )


def take_lock() -> None:
    """Create the lock file, so that a second sync stops.

    Raises:
        SyncError: if another sync holds the lock.
    """
    try:
        fd = os.open(LOCK_FILE, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError as err:
        held = LOCK_FILE.read_text(encoding="utf-8").strip()
        raise SyncError(
            f"another sync is running ({held}); if none is, delete {LOCK_FILE.name}"
        ) from err
    with os.fdopen(fd, "w", encoding="utf-8") as lock:
        lock.write(f"pid {os.getpid()} since {dt.datetime.now().isoformat(timespec='seconds')}\n")


def read_kb(cfg: Config) -> tuple[dict[str, list[str]], list[Task]]:
    """The notes that can hold tasks, as lines, and their tasks.

    Raises:
        SyncError: if a task with an ID, or an open one, has a plazo that is not a date.
    """
    notes, tasks = {}, []
    for rel in task_files(cfg):
        path = ROOT / rel
        notes[rel] = path.read_text(encoding="utf-8").split("\n") if path.exists() else []
        tasks += read_tasks(path, notes[rel])
    bad = [f"{t.rel}:{t.line}" for t in tasks if (t.is_open or t.tid) and plazo_error(t)]
    if bad:
        raise SyncError(f"plazo is not YYYY-MM-DD or — in {', '.join(bad)}: fix it (make check)")
    return notes, tasks


def write_kb(notes: dict[str, list[str]], plan: Plan, cfg: Config) -> int:
    """Write the changed notes; return how many."""
    changed = {f for f, _ in plan.kb_lines} | {f for f, _ in plan.kb_history}
    changed |= {t.rel for t in plan.kb_new}
    for rel in sorted(changed):
        lines = apply_to_file(notes[rel], rel, plan, cfg.heading)
        (ROOT / rel).write_text("\n".join(lines), encoding="utf-8")
    return len(changed)


def run(dry_run: bool) -> int:
    """Read the KB and the sheet, reconcile them and write the changes (or show them)."""
    cfg = load_config()
    scfg = sheet_config(cfg)
    if not STATE_FILE.exists():
        raise SyncError(f"missing {STATE_FILE.name}: create the sheet with kb_sheet_setup.py")
    saved = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    notes, tasks = read_kb(cfg)
    known = actors(cfg)
    handles = {scfg.label(c): c for c, a in known.items() if a.kind != "fuera"}
    ctx = Context(cfg, scfg, notes, handles, waits={scfg.label(c): c for c in known})
    rows, warnings, old_count = read_rows(saved["spreadsheet_id"], ctx)
    plan = plan_sync(tasks, rows, saved.get("tareas", {}), ctx, dt.date.today())
    plan.warnings[:0] = warnings
    print(*(plan.report or ["No changes."]), sep="\n")
    if plan.warnings:
        print("\nWarnings:", *plan.warnings, sep="\n  ")
    if dry_run:
        print("\n(dry run: nothing written)")
        return 0
    changed = write_kb(notes, plan, cfg)
    write_rows(saved["spreadsheet_id"], plan.rows, old_count, scfg)
    saved["tareas"] = plan.state
    STATE_FILE.write_text(json.dumps(saved, ensure_ascii=False, indent=1) + "\n", "utf-8")
    print(f"\n{len(plan.rows)} row(s) in the sheet, {changed} note(s) changed.")
    return 0


def main() -> int:
    """Run the sync, holding the lock unless it is a dry run."""
    parser = argparse.ArgumentParser(description="Sync the KB's tasks with its Google Sheet.")
    parser.add_argument("--dry-run", action="store_true", help="show the changes, write nothing")
    args = parser.parse_args()
    try:
        if args.dry_run:
            return run(dry_run=True)
        take_lock()
        try:
            return run(dry_run=False)
        finally:
            LOCK_FILE.unlink(missing_ok=True)
    except (SyncError, ConfigError) as err:
        print(f"kb_sheet_sync: {err}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

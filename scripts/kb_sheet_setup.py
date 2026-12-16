#!/usr/bin/env python3
"""Create the KB's task sheet, the Google Sheet that kb_sheet_sync.py keeps in step with the KB.

Everything comes from the `[sheet]` section of scripts/kb_tasks.toml: title, columns, boards and
the gws wrapper of the account that owns it. Tabs, in this order:
- the boards, read-only, built with formulas over the task tab: «Próximos días» (open tasks by
  plazo), «Tablero» (one lane per Estado) and, with `[sheet.by]`, one lane per project or person.
  Cards move by changing their Estado, not by dragging them;
- the task tab («Tareas»), the only one to edit;
- «Cómo se usa».

The sheet uses the es_ES locale, so formulas separate arguments with «;». The script stores the
sheet ID in scripts/kb_sheet_state.json and refuses to run if that file exists: it only creates
new sheets. To change one that exists, edit it by hand or with a small script, keeping its ID.

Usage: kb_sheet_setup.py
"""

import json
import sys

from kb_sheet_sync import (
    ESTADOS,
    STATE_FILE,
    SheetConfig,
    SyncError,
    column_letter,
    gws,
    sheet_config,
)
from kb_tasks import ConfigError, actors, load_config

ROWS = 300
FONT = "Arial"
GREY = (0.94, 0.94, 0.94)
CARD_GREY = (0.95, 0.95, 0.95)
RED = (0.97, 0.82, 0.82)
AMBER = (1, 0.93, 0.75)
BLUE = (0.82, 0.9, 1)
YELLOW = (1, 0.92, 0.7)
GREEN = (0.8, 0.93, 0.83)
CARD_GREEN = (0.87, 0.95, 0.88)
LANE_BLUE = (0.9, 0.93, 0.97)
HEADER_GREY = (0.93, 0.93, 0.93)
NOTE_GREY = (0.35, 0.35, 0.35)
DONE_GREY = (0.55, 0.55, 0.55)
WIDTHS = {"tarea": 360, "novedad": 260, "espera": 140, "depende": 120, "estado": 110}
NOTE = (
    "Se actualiza solo desde la pestaña «{tab}». Rojo: vence hoy o ya ha vencido · ámbar: en los "
    "7 días siguientes."
)
HOWTO_TAB = "Cómo se usa"


class Sheet:
    """The column ranges and formula pieces of a task sheet."""

    def __init__(self, scfg: SheetConfig, places: list[str]) -> None:
        """Map each configured column to its range in the task tab.

        Raises:
            ConfigError: if the columns lack `estado` or `plazo`.
        """
        if not {"estado", "plazo"} <= set(scfg.columns):
            raise ConfigError("[sheet] columns need `estado` and `plazo` for the boards")
        self.scfg = scfg
        self.places = sorted(set(places))
        self.col = {
            c: f"{scfg.tab}!{column_letter(i)}2:{column_letter(i)}"
            for i, c in enumerate(scfg.columns)
        }
        self.index = {c: i for i, c in enumerate(scfg.columns)}
        tarea, estado = self.col["tarea"], self.col["estado"]
        self.open = [f'{estado}<>"Hecha"', f'{estado}<>"Descartada"', f'{tarea}<>""']

    def card(self, icon: bool) -> str:
        """The formula of a card: the task and, below it, where, who, when and what it waits on."""
        col = self.col
        parts = [col["tarea"]]
        if "donde" in col:
            parts.append(f'" · 📁 " & {col["donde"]}')
        if "quien" in col:
            parts.append(f'IF({col["quien"]}=""; ""; "  ·  👤 " & {col["quien"]})')
        parts.append(f'IF({col["plazo"]}=""; ""; "  ·  📅 " & TEXT({col["plazo"]}; "ddd d-m"))')
        if "espera" in col:
            parts.append(f'IF({col["espera"]}=""; ""; CHAR(10) & "⏳ " & {col["espera"]})')
        if "depende" in col:
            parts.append(f'IF({col["depende"]}=""; ""; CHAR(10) & "🔗 tras " & {col["depende"]})')
        card = " & ".join(parts)
        if not icon:
            return card
        estado = col["estado"]
        mark = f'IF({estado}="En marcha"; "🔵 "; IF({estado}="Esperando"; "⏳ "; "⬜ "))'
        return f"{mark} & {card}"

    def boards(self) -> dict[str, dict]:
        """The boards the config asks for: title → note, card formula and lanes."""
        tarea, estado, plazo = self.col["tarea"], self.col["estado"], self.col["plazo"]
        note = NOTE.format(tab=self.scfg.tab)
        known = {
            "Próximos días": {
                "note": "Lo abierto, por plazo. ⬜ pendiente · 🔵 en marcha · ⏳ esperando.",
                "card": self.card(icon=True),
                "lanes": [
                    ("VENCIDAS", RED, [*self.open, f'{plazo}<>""', f"{plazo}<=TODAY()"]),
                    (
                        "PRÓXIMOS 7 DÍAS",
                        AMBER,
                        [*self.open, f'{plazo}<>""', f"{plazo}>TODAY()", f"{plazo}<=TODAY()+7"],
                    ),
                    ("MÁS ADELANTE", GREY, [*self.open, f'{plazo}<>""', f"{plazo}>TODAY()+7"]),
                    ("SIN FECHA", GREY, [*self.open, f'{plazo}=""']),
                ],
            },
            "Tablero": {
                "note": f"{note} Para mover una tarjeta, cambia su Estado en «{self.scfg.tab}».",
                "card": self.card(icon=False),
                "lanes": [
                    (f"{mark} {e.upper()}", color, [f'{estado}="{e}"', f'{tarea}<>""'])
                    for mark, e, color in (
                        ("⬜", "Pendiente", GREY),
                        ("🔵", "En marcha", BLUE),
                        ("⏳", "Esperando", YELLOW),
                        ("✅", "Hecha", GREEN),
                    )
                ],
            },
        }
        boards = {title: known[title] for title in self.scfg.boards if title in known}
        if self.scfg.by:
            column, title, values = self.scfg.by
            boards[title] = self.by_board(note, column, values)
        return boards

    def by_board(self, note: str, column_key: str, values: tuple[str, ...]) -> dict:
        """One lane per value of a column (a project, a person) and one for the rest."""
        column = self.col[column_key]
        lanes = [(v.upper(), LANE_BLUE, [*self.open, f'{column}="{v}"']) for v in values]
        rest = [f'{column}<>"{v}"' for v in values]
        lanes.append(("OTROS", LANE_BLUE, [*self.open, *rest]))
        return {"note": f"{note} Solo lo abierto.", "card": self.card(icon=True), "lanes": lanes}


def rgb(color: tuple) -> dict:
    """A Sheets API color."""
    return dict(zip(("red", "green", "blue"), color, strict=True))


def grid(sheet_id: int, rows: tuple[int, int], cols: tuple[int, int]) -> dict:
    """A Sheets API range (0-based indexes, exclusive end)."""
    return {
        "sheetId": sheet_id,
        "startRowIndex": rows[0],
        "endRowIndex": rows[1],
        "startColumnIndex": cols[0],
        "endColumnIndex": cols[1],
    }


def width(sheet_id: int, col: int, pixels: int, hidden: bool = False) -> dict:
    """Set a column's width, and hide it if asked."""
    span = {"sheetId": sheet_id, "dimension": "COLUMNS", "startIndex": col, "endIndex": col + 1}
    props = {"pixelSize": pixels, "hiddenByUser": hidden}
    return {
        "updateDimensionProperties": {
            "range": span,
            "properties": props,
            "fields": "pixelSize,hiddenByUser",
        }
    }


def fmt(rng: dict, cell_format: dict, fields: str) -> dict:
    """A repeatCell request with a format and its field mask (`userEnteredFormat.` added)."""
    mask = ",".join(f"userEnteredFormat.{f}" for f in fields.split(","))
    return {
        "repeatCell": {"range": rng, "cell": {"userEnteredFormat": cell_format}, "fields": mask}
    }


def rule(rng: dict, formula: str, cell_format: dict, index: int = 0) -> dict:
    """A conditional format rule with a custom formula."""
    condition = {"type": "CUSTOM_FORMULA", "values": [{"userEnteredValue": formula}]}
    boolean = {"condition": condition, "format": cell_format}
    return {
        "addConditionalFormatRule": {
            "index": index,
            "rule": {"ranges": [rng], "booleanRule": boolean},
        }
    }


def dropdown(rng: dict, values: list[str], strict: bool = True) -> dict:
    """A dropdown with chips."""
    options = [{"userEnteredValue": v} for v in values]
    condition = {"type": "ONE_OF_LIST", "values": options}
    return {
        "setDataValidation": {
            "range": rng,
            "rule": {"condition": condition, "showCustomUi": True, "strict": strict},
        }
    }


def board_formulas(sheet: Sheet, board: dict) -> tuple[list[str], list[str]]:
    """The header with its count and the formula of each lane of a board."""
    tarea, plazo = sheet.col["tarea"], sheet.col["plazo"]
    head, cells = [], []
    for label, _, conds in board["lanes"]:
        where = "; ".join(conds)
        count = f'="{label} · " & IFERROR(ROWS(FILTER({tarea}; {where})); 0)'
        stack = f"HSTACK({board['card']}; {plazo}; ROW({tarea}))"
        ordered = f"SORT(FILTER({stack}; {where}); 2; TRUE; 3; TRUE)"
        cells += [f'=ARRAYFORMULA(IFERROR(CHOOSECOLS({ordered}; 1; 2); ""))', ""]
        head += [count, ""]
    return head, cells


def card_colors(sheet_id: int, lane: int, label: str) -> list[dict]:
    """Color a lane's cards: green when done, otherwise by plazo (red, amber or grey)."""
    card, date = column_letter(2 * lane), column_letter(2 * lane + 1)
    rng = grid(sheet_id, (2, ROWS), (2 * lane, 2 * lane + 1))
    if label.endswith("HECHA"):
        rules = [(f"=LEN({card}3)>0", CARD_GREEN)]
    else:
        rules = [
            (f'=AND(${date}3<>""; ${date}3<=TODAY())', RED),
            (f'=AND(${date}3<>""; ${date}3<=TODAY()+7)', AMBER),
            (f"=LEN({card}3)>0", CARD_GREY),
        ]
    return [rule(rng, f, {"backgroundColor": rgb(c)}, i) for i, (f, c) in enumerate(rules)]


def board_requests(sheet_id: int, board: dict, tab: str) -> list[dict]:
    """Format a board: colored headers, a note, cards and hidden date columns."""
    ncols = len(board["lanes"]) * 2
    white = {"style": "SOLID_THICK", "color": rgb((1, 1, 1))}
    note = {
        "textFormat": {"italic": True, "fontSize": 9, "foregroundColor": rgb(NOTE_GREY)},
        "wrapStrategy": "WRAP",
    }
    card = {
        "wrapStrategy": "WRAP",
        "verticalAlignment": "TOP",
        "textFormat": {"fontSize": 10},
        "borders": {"top": white, "bottom": white, "left": white, "right": white},
    }
    reqs = [
        {"mergeCells": {"range": grid(sheet_id, (1, 2), (0, ncols)), "mergeType": "MERGE_ALL"}},
        fmt(grid(sheet_id, (1, 2), (0, ncols)), note, "textFormat,wrapStrategy"),
    ]
    for lane, (label, color, _) in enumerate(board["lanes"]):
        head = {"backgroundColor": rgb(color), "textFormat": {"bold": True, "fontSize": 11}}
        reqs += [
            fmt(
                grid(sheet_id, (0, 1), (2 * lane, 2 * lane + 1)), head, "backgroundColor,textFormat"
            ),
            fmt(
                grid(sheet_id, (2, ROWS), (2 * lane, 2 * lane + 1)),
                card,
                "wrapStrategy,verticalAlignment,textFormat,borders",
            ),
            width(sheet_id, 2 * lane, 250),
            width(sheet_id, 2 * lane + 1, 100, hidden=True),
            *card_colors(sheet_id, lane, label),
        ]
    protected = {"range": {"sheetId": sheet_id}, "warningOnly": True}
    protected["description"] = f"Tablero de solo lectura: se cambia en «{tab}»"
    reqs.append({"addProtectedRange": {"protectedRange": protected}})
    return reqs


def tab_format(sheet: Sheet, sheet_id: int, owners: list[str]) -> list[dict]:
    """The task tab's formats, widths and dropdowns."""
    scfg, idx = sheet.scfg, sheet.index
    ncols = len(scfg.columns)
    header = {"backgroundColor": rgb(HEADER_GREY), "textFormat": {"bold": True}}
    plazo, estado, tid = idx["plazo"], idx["estado"], idx[scfg.id_column]
    reqs = [
        fmt(grid(sheet_id, (0, 1), (0, ncols)), header, "backgroundColor,textFormat"),
        fmt(
            grid(sheet_id, (1, ROWS), (0, ncols)), {"verticalAlignment": "TOP"}, "verticalAlignment"
        ),
        fmt(
            grid(sheet_id, (1, ROWS), (idx["tarea"], idx["tarea"] + 1)),
            {"wrapStrategy": "WRAP"},
            "wrapStrategy",
        ),
        fmt(
            grid(sheet_id, (1, ROWS), (plazo, plazo + 1)),
            {"numberFormat": {"type": "DATE", "pattern": "ddd d-m-yy"}},
            "numberFormat",
        ),
        fmt(
            grid(sheet_id, (1, ROWS), (tid, tid + 1)),
            {"textFormat": {"foregroundColor": rgb(DONE_GREY), "fontSize": 9}},
            "textFormat",
        ),
        dropdown(grid(sheet_id, (1, ROWS), (estado, estado + 1)), list(ESTADOS)),
        {
            "setDataValidation": {
                "range": grid(sheet_id, (1, ROWS), (plazo, plazo + 1)),
                "rule": {"condition": {"type": "DATE_IS_VALID"}, "strict": True},
            }
        },
    ]
    if "quien" in idx and owners:
        reqs.append(dropdown(grid(sheet_id, (1, ROWS), (idx["quien"], idx["quien"] + 1)), owners))
    if "donde" in idx and sheet.places:
        col = idx["donde"]
        reqs.append(dropdown(grid(sheet_id, (1, ROWS), (col, col + 1)), sheet.places, strict=False))
    reqs += [width(sheet_id, i, WIDTHS.get(c, 100)) for i, c in enumerate(scfg.columns)]
    return reqs


def tab_rules(sheet: Sheet, sheet_id: int) -> list[dict]:
    """The task tab's conditional formats: done rows struck through, plazo and state colors."""
    ncols, idx = len(sheet.scfg.columns), sheet.index
    e, p = column_letter(idx["estado"]), column_letter(idx["plazo"])
    done = f'OR(${e}2="Hecha"; ${e}2="Descartada")'
    late = f'AND(${p}2<>""; ${p}2<=TODAY(); NOT({done}))'
    soon = f'AND(${p}2<>""; ${p}2>TODAY(); ${p}2<=TODAY()+7; NOT({done}))'
    strike = {"textFormat": {"foregroundColor": rgb(DONE_GREY), "strikethrough": True}}
    plazo = grid(sheet_id, (1, ROWS), (idx["plazo"], idx["plazo"] + 1))
    estado = grid(sheet_id, (1, ROWS), (idx["estado"], idx["estado"] + 1))
    return [
        rule(grid(sheet_id, (1, ROWS), (0, ncols)), f"={done}", strike),
        rule(plazo, f"={late}", {"backgroundColor": rgb(RED)}),
        rule(plazo, f"={soon}", {"backgroundColor": rgb(AMBER)}),
        rule(estado, f'=${e}2="En marcha"', {"backgroundColor": rgb(BLUE)}),
        rule(estado, f'=${e}2="Esperando"', {"backgroundColor": rgb(YELLOW)}),
    ]


def filter_views(sheet: Sheet, sheet_id: int, owners: list[str]) -> list[dict]:
    """Filter views of the task tab: all open tasks, and the open tasks of each owner."""
    idx, ncols = sheet.index, len(sheet.scfg.columns)
    views: list[tuple[str, int | None, str]] = [("Todo lo abierto", None, "")]
    if "quien" in idx:
        views += [(owner, idx["quien"], owner) for owner in owners]
    reqs = []
    for title, column, value in views:
        specs: list[dict] = [
            {
                "columnIndex": idx["estado"],
                "filterCriteria": {"hiddenValues": ["Hecha", "Descartada"]},
            }
        ]
        if column is not None:
            condition = {"type": "TEXT_CONTAINS", "values": [{"userEnteredValue": value}]}
            specs.append({"columnIndex": column, "filterCriteria": {"condition": condition}})
        view = {
            "title": title,
            "range": grid(sheet_id, (0, ROWS), (0, ncols)),
            "sortSpecs": [{"dimensionIndex": idx["plazo"], "sortOrder": "ASCENDING"}],
            "filterSpecs": specs,
        }
        reqs.append({"addFilterView": {"filter": view}})
    return reqs


def tab_requests(sheet: Sheet, sheet_id: int, owners: list[str]) -> list[dict]:
    """Everything the task tab needs: formats, rules, the filter, filter views and protection."""
    ncols, tid = len(sheet.scfg.columns), sheet.index[sheet.scfg.id_column]
    reqs = tab_format(sheet, sheet_id, owners) + tab_rules(sheet, sheet_id)
    reqs.append({"setBasicFilter": {"filter": {"range": grid(sheet_id, (0, ROWS), (0, ncols))}}})
    if sheet.scfg.filter_views:
        reqs += filter_views(sheet, sheet_id, owners)
    protected = {
        "range": grid(sheet_id, (0, ROWS), (tid, tid + 1)),
        "description": "El ID lo pone la sincronización del KB",
        "warningOnly": True,
    }
    reqs.append({"addProtectedRange": {"protectedRange": protected}})
    return reqs


def new_task_step(scfg: SheetConfig, inbox: bool) -> str:
    """The «Cómo se usa» step for a new task: where it goes in the KB."""
    tab, has_donde = scfg.tab, "donde" in scfg.columns
    if not (has_donde or inbox):
        return f"Las tareas nuevas se escriben en el KB; la sincronización las trae a «{tab}»."
    where = " y elige su Dónde" if has_donde else ""
    step = f"Tarea nueva: escríbela al final de «{tab}»{where}, y deja el ID vacío."
    return step if inbox else f"{step} Sin Dónde no entra en el KB."


def howto(scfg: SheetConfig, boards: list[str], inbox: bool) -> list[str]:
    """The «Cómo se usa» lines, numbered, from the configured columns, boards and inbox."""
    tab = scfg.tab
    steps = [
        f"{', '.join(f'«{b}»' for b in boards)} se actualizan solos desde «{tab}». "
        "Ahí solo se mira.",
        f"Para mover una tarea, cambia su Estado en «{tab}». Las tarjetas no se arrastran.",
    ]
    if "espera" in scfg.columns:
        steps.append(
            "Si una tarea espera a alguien, escribe a quién en «Esperando a» y pon el Estado "
            "en «Esperando». Para dejar de esperar, cambia el Estado: el KB borra «Esperando a»."
        )
    if "depende" in scfg.columns:
        steps.append(
            "«Depende de» lleva los ID de las tareas que tienen que acabar antes, "
            "separados por comas."
        )
    closed = "No borres filas: márcalas Hecha o Descartada. El KB las guarda."
    if not scfg.keep_closed:
        closed += f" Salen de «{tab}» a los {scfg.closed_days} días."
    steps += [
        new_task_step(scfg, inbox),
        closed,
        "El detalle y la historia de cada tarea están en el KB. La sincronización "
        "(make sync) lleva tus cambios al KB y pone el ID.",
        "Para ver solo lo tuyo: Datos → Vistas de filtro (en el móvil, el icono del embudo).",
        "Rojo: vence hoy o ya ha vencido; lo que vence hoy está en Vencidas. Ámbar: vence en los "
        "7 días siguientes.",
    ]
    return [HOWTO_TAB, *(f"{n}. {step}" for n, step in enumerate(steps, 1))]


def create(scfg: SheetConfig, titles: list[str]) -> tuple[str, dict[str, int]]:
    """Create the empty spreadsheet with its tabs; return its ID and the tab IDs."""
    sheets = []
    for title in titles:
        frozen = 1 if title == scfg.tab else 0 if title == HOWTO_TAB else 2
        props = {"frozenRowCount": frozen, "hideGridlines": frozen == 2, "rowCount": ROWS}
        sheets.append({"properties": {"title": title, "gridProperties": props}})
    properties = {"title": scfg.title, "locale": "es_ES", "timeZone": "Europe/Madrid"}
    properties["defaultFormat"] = {"textFormat": {"fontFamily": FONT}}
    created = gws(
        scfg, "sheets", "spreadsheets", "create", body={"properties": properties, "sheets": sheets}
    )
    ids = {s["properties"]["title"]: s["properties"]["sheetId"] for s in created["sheets"]}
    return created["spreadsheetId"], ids


def main() -> int:
    """Create the sheet, format it and store its ID in the sync state."""
    try:
        cfg = load_config()
        scfg = sheet_config(cfg)
        if STATE_FILE.exists():
            raise SyncError(f"there is already a sheet in {STATE_FILE.name}; not creating another")
        sheet = Sheet(scfg, list(cfg.places.values()))
        owners = sorted(scfg.label(c) for c, a in actors(cfg).items() if a.kind != "fuera")
        boards = sheet.boards()
        spreadsheet_id, ids = create(scfg, [*boards, scfg.tab, HOWTO_TAB])
        data = [
            {"range": f"{scfg.tab}!A1", "values": [[scfg.header(c) for c in scfg.columns]]},
            {
                "range": f"'{HOWTO_TAB}'!A1",
                "values": [[line] for line in howto(scfg, list(boards), bool(cfg.inbox))],
            },
        ]
        reqs = tab_requests(sheet, ids[scfg.tab], owners)
        reqs.append(width(ids[HOWTO_TAB], 0, 760))
        reqs.append(
            fmt(grid(ids[HOWTO_TAB], (0, 1), (0, 1)), {"textFormat": {"bold": True}}, "textFormat")
        )
        for title, board in boards.items():
            head, cells = board_formulas(sheet, board)
            data.append({"range": f"'{title}'!A1", "values": [head, [board["note"]], cells]})
            reqs += board_requests(ids[title], board, scfg.tab)
        params = {"spreadsheetId": spreadsheet_id}
        gws(
            scfg,
            "sheets",
            "spreadsheets",
            "values",
            "batchUpdate",
            params=params,
            body={"valueInputOption": "USER_ENTERED", "data": data},
        )
        gws(scfg, "sheets", "spreadsheets", "batchUpdate", params=params, body={"requests": reqs})
    except (SyncError, ConfigError) as err:
        print(f"kb_sheet_setup: {err}", file=sys.stderr)
        return 1
    state = {"spreadsheet_id": spreadsheet_id, "tareas": {}}
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=1) + "\n", "utf-8")
    print(f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit")
    return 0


if __name__ == "__main__":
    sys.exit(main())

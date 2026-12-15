"""Tests for scripts/kb_sheet_sync.py: config, cells, the merge, the plan and writing the KB."""

import datetime as dt

import pytest

import kb_sheet_sync as sync
import kb_tasks as kt

TODAY = dt.date(2026, 11, 22)
HUERTO = "projects/huerto.md"
INBOX = "journal/inbox.md"
CFG = kt.Config(prefix="XT", places={HUERTO: "Huerto"}, inbox=INBOX)
SCFG = sync.SheetConfig(
    title="Tareas · KB prueba", gws=("scripts/gws_fake.sh",), labels={"@bea": "Beatriz"}
)
HANDLES = {"Ana": "@ana", "Beatriz": "@bea"}


def kb(
    *task_lines: str, cfg: kt.Config = CFG, scfg: sync.SheetConfig = SCFG
) -> tuple[sync.Context, list[kt.Task]]:
    """A KB whose huerto page has these lines under `## Tasks` (the first task is line 3)."""
    lines = ["# Huerto", "## Tasks", *task_lines]
    notes = {HUERTO: lines, INBOX: ["# Bandeja", "## Tasks", ""]}
    ctx = sync.Context(cfg, scfg, notes, HANDLES)
    return ctx, kt.read_tasks(kt.ROOT / HUERTO, lines)


def base(titulo: str, plazo: str | None, estado: str, **kw: str) -> dict:
    return {
        "titulo": titulo,
        "quien": "Ana",
        "plazo": plazo,
        "estado": estado,
        "espera": "",
        "depende": "",
    } | kw


def row(
    tid: str, titulo: str, plazo: str | None = None, estado: str = "Pendiente", **kw: str
) -> sync.Row:
    made = sync.Row(tid=tid, titulo=titulo, plazo=plazo, estado=estado)
    for field, value in ({"donde": "Huerto", "quien": "Ana"} | kw).items():
        setattr(made, field, value)
    return made


def plan(ctx: sync.Context, tasks: list[kt.Task], rows: list[sync.Row], state: dict) -> sync.Plan:
    return sync.plan_sync(tasks, rows, state, ctx, TODAY)


class TestSheetConfig:
    def cfg(self, **sheet: object) -> kt.Config:
        return kt.Config(sheet={"title": "T", "gws": ["scripts/g.sh"], **sheet})

    def test_defaults(self) -> None:
        scfg = sync.sheet_config(self.cfg())
        assert scfg.columns == sync.DEFAULT_COLUMNS
        assert scfg.merged() == ("titulo", "quien", "plazo", "estado", "depende")
        assert (scfg.id_column, scfg.header("espera"), scfg.label("@ana")) == (
            "id",
            "Esperando a",
            "Ana",
        )

    def test_the_kb_writes_its_own_columns_by_default(self) -> None:
        scfg = sync.sheet_config(self.cfg())
        assert {"donde", "novedad"} <= scfg.kb_writes
        assert not {"donde", "novedad"} & scfg.sheet_writes
        assert sync.sheet_config(self.cfg(kb_writes=["novedad"])).kb_writes == {"novedad"}

    def test_writes_use_the_column_names(self) -> None:
        scfg = sync.sheet_config(self.cfg(kb_writes=["plazo", "estado"], sheet_writes=[]))
        assert (scfg.kb_writes, scfg.sheet_writes) == (frozenset({"plazo", "estado"}), frozenset())

    def test_by_board(self) -> None:
        scfg = sync.sheet_config(
            self.cfg(by={"column": "donde", "title": "Por proyecto", "values": ["A"]})
        )
        assert scfg.by == ("donde", "Por proyecto", ("A",))

    @pytest.mark.parametrize(
        ("sheet", "message"),
        [
            ({"title": ""}, "no \\[sheet\\]"),
            ({"colour": "red"}, "unknown keys"),
            ({"columns": ["tarea", "fecha", "id"]}, "unknown \\['fecha'\\]"),
            ({"columns": ["tarea", "plazo"]}, "an `id` or `num`"),
            ({"kb_writes": ["titulo"]}, "kb_writes: unknown"),
            ({"sheet_writes": ["novedad"]}, "sheet_writes: unknown"),
            ({"include": "some"}, "include must be"),
            ({"order": "fecha"}, "order must be"),
            ({"by": {"column": "plazo", "title": "X", "values": ["a"]}}, "column must be"),
            ({"by": {"column": "donde", "title": "X", "values": []}}, "list of `values`"),
        ],
    )
    def test_refuses(self, sheet: dict, message: str) -> None:
        with pytest.raises(kt.ConfigError, match=message):
            sync.sheet_config(self.cfg(**sheet))


class TestCells:
    def test_serial_numbers(self) -> None:
        assert sync.plazo_to_cell("2026-11-22") == 46348
        assert sync.cell_to_plazo(46348) == "2026-11-22"
        assert (sync.cell_to_plazo(""), sync.plazo_to_cell(None)) == (None, "")

    def test_text_dates(self) -> None:
        assert sync.cell_to_plazo("5/1/2027") == "2027-01-05"
        assert sync.cell_to_plazo("2027-01-05") == "2027-01-05"
        with pytest.raises(ValueError):
            sync.cell_to_plazo("mañana")

    def test_parse_row_reads_every_column(self) -> None:
        ctx, _ = kb()
        warnings: list[str] = []
        cells = [
            "A",
            "Huerto",
            "Ana, Beatriz",
            46348,
            "Esperando",
            "Ayuntamiento",
            "xt-0002",
            "XT-0009",
        ]
        assert sync.parse_row(2, cells, ctx, warnings) == sync.Row(
            "XT-0009",
            "A",
            "Huerto",
            "Ana, Beatriz",
            "2026-11-22",
            "Esperando",
            "Ayuntamiento",
            "XT-0002",
        )
        assert not warnings

    def test_parse_row_flags_what_it_cannot_read(self) -> None:
        ctx, _ = kb()
        warnings: list[str] = []
        parsed = sync.parse_row(5, ["A", "", "Carla", "mañana", "Quizá"], ctx, warnings)
        assert parsed is not None
        assert (parsed.quien, parsed.plazo, parsed.estado) == (sync.UNREADABLE,) * 3
        assert len(warnings) == 3

    def test_empty_row(self) -> None:
        ctx, _ = kb()
        assert sync.parse_row(9, ["", "", ""], ctx, []) is None

    def test_number_column(self) -> None:
        scfg = sync.SheetConfig(title="T", gws=("g",), columns=("num", "tarea", "plazo", "estado"))
        ctx, _ = kb(scfg=scfg)
        parsed = sync.parse_row(2, [12, "A", "", "En marcha"], ctx, [])
        assert parsed is not None and parsed.tid == "XT-0012"
        assert sync.row_cells(parsed, scfg) == [12, "A", "", "En marcha"]

    def test_row_cells_follow_the_columns(self) -> None:
        cells = sync.row_cells(row("XT-0001", "A", "2026-11-22"), SCFG)
        assert cells == ["A", "Huerto", "Ana", 46348, "Pendiente", "", "", "XT-0001"]

    def test_column_letters(self) -> None:
        assert [sync.column_letter(i) for i in (0, 7, 25, 26, 27)] == ["A", "H", "Z", "AA", "AB"]


class TestDecide:
    @pytest.mark.parametrize(
        ("kb_value", "sheet", "last", "writes", "side"),
        [
            ("A", "A", "A", (True, True), ""),
            ("A", "B", "A", (True, True), "kb"),
            ("B", "A", "A", (True, True), "hoja"),
            ("B", "C", "A", (True, True), "conflicto"),
            ("A", sync.UNREADABLE, "A", (True, True), "hoja"),
            ("A", "B", "A", (True, False), "restaura"),
            ("B", "A", "A", (True, False), "hoja"),
            ("A", "B", "A", (False, True), "kb"),
            ("A", "B", "A", (False, False), ""),
        ],
    )
    def test_with_a_last_sync(
        self, kb_value: str, sheet: str, last: str, writes: tuple, side: str
    ) -> None:
        assert sync.decide(kb_value, sheet, {"plazo": last}, "plazo", writes) == side

    def test_without_a_last_sync(self) -> None:
        assert sync.decide("A", "", {}, "quien", (True, True)) == "hoja"
        assert sync.decide("A", "B", {}, "quien", (True, True)) == "conflicto"
        assert (
            sync.decide(("Esperando", "x"), ("Pendiente", ""), {}, "estado", (True, True)) == "hoja"
        )

    def test_none_is_a_real_last_plazo(self) -> None:
        assert sync.decide("2026-11-30", None, {"plazo": None}, "plazo", (True, True)) == "hoja"


class TestPlan:
    def test_first_sync_numbers_open_tasks_after_the_used_ids(self) -> None:
        ctx, tasks = kb(
            "- [ ] Tarde | plazo: 2026-12-01 | complejidad: low | owner: @ana",
            "- [ ] Pronto alta | plazo: 2026-11-25 | complejidad: high",
            "- [ ] Pronto baja | plazo: 2026-11-25 | complejidad: low",
            "- [x] Cerrada | plazo: — | complejidad: low",
        )
        p = plan(ctx, tasks, [], {"XT-0004": base("Vieja", None, "Hecha", cerrada="2026-01-01")})
        assert [(r.tid, r.titulo, r.donde) for r in p.rows] == [
            ("XT-0005", "Pronto baja", "Huerto"),
            ("XT-0006", "Pronto alta", "Huerto"),
            ("XT-0007", "Tarde", "Huerto"),
        ]
        assert (
            p.kb_lines[(HUERTO, 5)]
            == "- [ ] XT-0005 · Pronto baja | plazo: 2026-11-25 | complejidad: low"
        )
        assert set(p.state) == {"XT-0005", "XT-0006", "XT-0007"}

    def test_closing_in_the_sheet_updates_the_kb_and_leaves_history(self) -> None:
        ctx, tasks = kb(
            "- [ ] XT-0005 · Escrito | plazo: 2026-11-23 | complejidad: low | owner: @ana"
        )
        state = {"XT-0005": base("Escrito", "2026-11-23", "Pendiente")}
        p = plan(ctx, tasks, [row("XT-0005", "Escrito", "2026-11-23", "Hecha")], state)
        key = (HUERTO, 3)
        assert (
            p.kb_lines[key]
            == "- [x] XT-0005 · Escrito | plazo: 2026-11-23 | complejidad: low | owner: @ana"
        )
        assert p.kb_history[key] == ["Estado (2026-11-22, hoja): Pendiente → Hecha"]
        assert p.state["XT-0005"]["cerrada"] == "2026-11-22"
        assert not p.warnings

    def test_waiting_from_the_sheet(self) -> None:
        ctx, tasks = kb("- [/] XT-0002 · Certificado | plazo: — | complejidad: low | owner: @ana")
        state = {"XT-0002": base("Certificado", None, "En marcha")}
        p = plan(
            ctx,
            tasks,
            [row("XT-0002", "Certificado", None, "Esperando", espera="Mediadora")],
            state,
        )
        assert p.kb_lines[(HUERTO, 3)].startswith("- [/] XT-0002")
        assert p.kb_lines[(HUERTO, 3)].endswith("| owner: @ana | espera: Mediadora")
        assert p.kb_history[(HUERTO, 3)] == [
            "Estado (2026-11-22, hoja): En marcha → Esperando",
            "Esperando a (2026-11-22, hoja): — → Mediadora",
        ]

    def test_waiting_without_whom_is_a_question_mark(self) -> None:
        ctx, tasks = kb("- [ ] XT-0002 · A | plazo: — | complejidad: low | owner: @ana")
        p = plan(
            ctx,
            tasks,
            [row("XT-0002", "A", None, "Esperando")],
            {"XT-0002": base("A", None, "Pendiente")},
        )
        assert p.kb_lines[(HUERTO, 3)].endswith("| espera: ?")
        assert (p.rows[0].estado, p.rows[0].espera) == ("Esperando", "?")
        assert any("without «Esperando a»" in w for w in p.warnings)

    def test_whom_with_another_state_means_waiting(self) -> None:
        ctx, tasks = kb("- [ ] XT-0002 · A | plazo: — | complejidad: low | owner: @ana")
        state = {"XT-0002": base("A", None, "Pendiente")}
        p = plan(ctx, tasks, [row("XT-0002", "A", None, "En marcha", espera="Bea")], state)
        assert (
            p.kb_lines[(HUERTO, 3)]
            == "- [/] XT-0002 · A | plazo: — | complejidad: low | owner: @ana | espera: Bea"
        )
        assert p.rows[0].estado == "Esperando"
        assert any("now waiting" in w for w in p.warnings)

    def test_leaving_waiting_drops_espera_and_keeps_whom_in_the_history(self) -> None:
        ctx, tasks = kb(
            "- [ ] XT-0002 · A | plazo: — | complejidad: low | owner: @ana | espera: Bea"
        )
        state = {"XT-0002": base("A", None, "Esperando", espera="Bea")}
        p = plan(ctx, tasks, [row("XT-0002", "A", None, "En marcha")], state)
        assert (
            p.kb_lines[(HUERTO, 3)]
            == "- [/] XT-0002 · A | plazo: — | complejidad: low | owner: @ana"
        )
        assert p.kb_history[(HUERTO, 3)][1] == "Esperando a (2026-11-22, hoja): Bea → —"

    @pytest.mark.parametrize(("estado", "box"), [("Pendiente", " "), ("En marcha", "/")])
    def test_changing_only_the_state_stops_waiting(self, estado: str, box: str) -> None:
        ctx, tasks = kb(
            "- [ ] XT-0002 · A | plazo: — | complejidad: low | owner: @ana | espera: Bea"
        )
        state = {"XT-0002": base("A", None, "Esperando", espera="Bea")}
        p = plan(ctx, tasks, [row("XT-0002", "A", None, estado, espera="Bea")], state)
        assert (
            p.kb_lines[(HUERTO, 3)]
            == f"- [{box}] XT-0002 · A | plazo: — | complejidad: low | owner: @ana"
        )
        assert p.kb_history[(HUERTO, 3)] == [
            f"Estado (2026-11-22, hoja): Esperando → {estado}",
            "Esperando a (2026-11-22, hoja): Bea → —",
        ]
        assert (p.rows[0].estado, p.rows[0].espera) == (estado, "")
        assert not p.warnings

    def test_changing_the_state_and_whom_keeps_waiting(self) -> None:
        ctx, tasks = kb(
            "- [ ] XT-0002 · A | plazo: — | complejidad: low | owner: @ana | espera: Bea"
        )
        state = {"XT-0002": base("A", None, "Esperando", espera="Bea")}
        p = plan(ctx, tasks, [row("XT-0002", "A", None, "Pendiente", espera="Carla")], state)
        assert p.kb_lines[(HUERTO, 3)].endswith("| espera: Carla")
        assert (p.rows[0].estado, p.rows[0].espera) == ("Esperando", "Carla")
        assert any("now waiting" in w for w in p.warnings)

    def test_closing_a_waiting_task_drops_espera(self) -> None:
        ctx, tasks = kb("- [ ] XT-0002 · A | plazo: — | complejidad: low | espera: Bea")
        state = {"XT-0002": base("A", None, "Esperando", espera="Bea", quien="")}
        p = plan(ctx, tasks, [row("XT-0002", "A", None, "Hecha", espera="Bea", quien="")], state)
        assert p.kb_lines[(HUERTO, 3)] == "- [x] XT-0002 · A | plazo: — | complejidad: low"
        assert p.kb_history[(HUERTO, 3)] == [
            "Estado (2026-11-22, hoja): Esperando → Hecha",
            "Esperando a (2026-11-22, hoja): Bea → —",
        ]
        assert (p.rows[0].estado, p.rows[0].espera) == ("Hecha", "")

    def test_kb_change_goes_to_the_sheet_without_history(self) -> None:
        ctx, tasks = kb("- [ ] XT-0001 · A | plazo: 2026-11-30 | complejidad: low | owner: @ana")
        p = plan(
            ctx,
            tasks,
            [row("XT-0001", "A", "2026-11-25")],
            {"XT-0001": base("A", "2026-11-25", "Pendiente")},
        )
        assert p.rows[0].plazo == "2026-11-30"
        assert not p.kb_lines and not p.kb_history
        assert p.state["XT-0001"]["plazo"] == "2026-11-30"

    def test_conflict_touches_neither_side_and_keeps_reporting(self) -> None:
        ctx, tasks = kb("- [ ] XT-0001 · A | plazo: 2026-11-30 | complejidad: low | owner: @ana")
        state = {"XT-0001": base("A", "2026-11-25", "Pendiente")}
        p = plan(ctx, tasks, [row("XT-0001", "A", "2026-11-28")], state)
        assert not p.kb_lines
        assert p.rows[0].plazo == "2026-11-28"
        assert p.state["XT-0001"]["plazo"] == "2026-11-25"
        assert any("both sides" in w for w in p.warnings)

    def test_a_field_only_the_kb_writes_is_restored(self) -> None:
        scfg = sync.SheetConfig(title="T", gws=("g",), sheet_writes=frozenset())
        ctx, tasks = kb("- [ ] XT-0001 · A | plazo: — | complejidad: low | owner: @ana", scfg=scfg)
        p = plan(
            ctx,
            tasks,
            [row("XT-0001", "A", None, "Hecha")],
            {"XT-0001": base("A", None, "Pendiente")},
        )
        assert not p.kb_lines
        assert p.rows[0].estado == "Pendiente"
        assert any("restored" in w for w in p.warnings)

    def test_hoja_text_is_shown_and_then_belongs_to_the_sheet(self) -> None:
        line = "- [ ] XT-0001 · Llamar a M-0003 | plazo: — | complejidad: low | hoja: Llamar ahora"
        ctx, tasks = kb(line)
        assert plan(ctx, tasks, [], {}).rows[0].titulo == "Llamar ahora"
        ctx, tasks = kb(line)
        state = {"XT-0001": base("Llamar ahora", None, "Pendiente", quien="")}
        p = plan(ctx, tasks, [row("XT-0001", "Llamar ya", quien="")], state)
        assert not p.kb_lines
        assert p.rows[0].titulo == "Llamar ya"

    def test_include_hoja_only_gives_rows_to_tasks_with_hoja(self) -> None:
        scfg = sync.SheetConfig(title="T", gws=("g",), include="hoja", missing_warning_from=2)
        ctx, tasks = kb(
            "- [ ] XT-0001 · A | plazo: — | complejidad: low",
            "- [ ] XT-0002 · B | plazo: — | complejidad: low",
            "- [ ] XT-0003 · C | plazo: — | complejidad: low | hoja: Ce",
            scfg=scfg,
        )
        p = plan(ctx, tasks, [], {})
        assert [r.tid for r in p.rows] == ["XT-0003"]
        assert p.warnings == [f"XT-0002 has no `hoja:`, so it gets no row ({HUERTO})"]

    def test_new_sheet_row_goes_to_its_note_with_the_next_id(self) -> None:
        ctx, tasks = kb("- [ ] XT-0004 · A | plazo: — | complejidad: low | owner: @ana")
        rows = [row("XT-0004", "A"), row("", "Regar", "2026-11-30", quien="Beatriz")]
        p = plan(ctx, tasks, rows, {"XT-0004": base("A", None, "Pendiente")})
        assert [(t.rel, t.render()) for t in p.kb_new] == [
            (
                HUERTO,
                "- [ ] XT-0005 · Regar | plazo: 2026-11-30 | complejidad: medium | owner: @bea",
            )
        ]
        assert {r.tid for r in p.rows} == {"XT-0004", "XT-0005"}

    def test_new_row_without_a_known_note_goes_to_the_inbox_or_stays(self) -> None:
        ctx, tasks = kb()
        p = plan(ctx, tasks, [row("", "Suelta", donde="Otro")], {})
        assert [t.rel for t in p.kb_new] == [INBOX]
        ctx, tasks = kb(cfg=kt.Config(prefix="XT"))
        p = plan(ctx, tasks, [row("", "Suelta", donde="Otro")], {})
        assert p.kb_new == []
        assert [(r.titulo, r.tid) for r in p.rows] == [("Suelta", "")]
        assert p.warnings

    def test_closed_rows_leave_after_the_configured_days(self) -> None:
        line = "- [x] XT-0001 · Viejo | plazo: — | complejidad: low | owner: @ana"
        state = {"XT-0001": base("Viejo", None, "Hecha", cerrada="2026-11-14")}
        ctx, tasks = kb(line)
        p = plan(ctx, tasks, [row("XT-0001", "Viejo", None, "Hecha")], state)
        assert p.rows == [] and p.state == {}
        keep = sync.SheetConfig(title="T", gws=("g",), keep_closed=True)
        ctx, tasks = kb(line, scfg=keep)
        p = plan(ctx, tasks, [row("XT-0001", "Viejo", None, "Hecha")], state)
        assert [r.tid for r in p.rows] == ["XT-0001"]

    def test_rows_in_id_order_keep_closed_ones_in_place(self) -> None:
        scfg = sync.SheetConfig(title="T", gws=("g",), order="id", keep_closed=True)
        ctx, tasks = kb(
            "- [ ] XT-0003 · C | plazo: 2026-11-23 | complejidad: low | owner: @ana",
            "- [x] XT-0002 · B | plazo: — | complejidad: low | owner: @ana",
            "- [ ] XT-0001 · A | plazo: — | complejidad: low | owner: @ana",
            scfg=scfg,
        )
        state = {"XT-0002": base("B", None, "Hecha", cerrada="2026-10-01")}
        p = plan(ctx, tasks, [row("XT-0002", "B", None, "Hecha")], state)
        assert [r.tid for r in p.rows] == ["XT-0001", "XT-0002", "XT-0003"]

    def test_columns_out_of_kb_writes_keep_the_sheet_cells(self) -> None:
        scfg = sync.SheetConfig(
            title="T", gws=("g",), columns=(*sync.DEFAULT_COLUMNS, "novedad"), kb_writes=frozenset()
        )
        ctx, tasks = kb(
            "- [ ] XT-0001 · A | plazo: — | complejidad: low | owner: @ana",
            "  - Contexto (2026-11-20): Largo, con M-0001 (mail).",
            scfg=scfg,
        )
        sheet = row("XT-0001", "A", donde="Otra", novedad="20-11: corto")
        p = plan(ctx, tasks, [sheet], {"XT-0001": base("A", None, "Pendiente")})
        assert (p.rows[0].donde, p.rows[0].novedad) == ("Otra", "20-11: corto")
        ctx, tasks = kb(*[t.render() for t in tasks], "  - Contexto (2026-11-20): Largo (mail).")
        p = plan(ctx, tasks, [sheet], {"XT-0001": base("A", None, "Pendiente")})
        assert (p.rows[0].donde, p.rows[0].novedad) == ("Huerto", "20-11: Largo (mail).")

    @pytest.mark.parametrize("kb_writes", [frozenset(), frozenset(sync.MERGED)])
    def test_an_unreadable_cell_stays_unless_the_kb_writes_it(self, kb_writes: frozenset) -> None:
        scfg = sync.SheetConfig(
            title="T", gws=("g",), kb_writes=kb_writes, sheet_writes=frozenset()
        )
        ctx, tasks = kb("- [ ] XT-0001 · A | plazo: — | complejidad: low | owner: @ana", scfg=scfg)
        warnings: list[str] = []
        cells = ["A", "Huerto", "Tesoreria", "mañana", "Quizá", "", "", "XT-0001"]
        sheet = sync.parse_row(2, cells, ctx, warnings)
        assert sheet is not None and len(warnings) == 3
        p = plan(ctx, tasks, [sheet], {"XT-0001": base("A", None, "Pendiente")})
        written = sync.row_cells(p.rows[0], scfg)
        if kb_writes:
            assert written[2:5] == ["Ana", "", "Pendiente"]
            assert "hoja ← KB  XT-0001 Quién: (unreadable) → Ana" in p.report
        else:
            assert written[2:5] == ["Tesoreria", "mañana", "Quizá"]
            assert p.state["XT-0001"] == base("A", None, "Pendiente")

    def test_the_report_names_each_cell_the_kb_changes(self) -> None:
        scfg = sync.SheetConfig(title="T", gws=("g",), columns=(*sync.DEFAULT_COLUMNS, "novedad"))
        ctx, tasks = kb(
            "- [ ] XT-0001 · A | plazo: — | complejidad: low | owner: @ana | espera: @ana",
            "  - Contexto (2026-11-20): Llamada (tel).",
            scfg=scfg,
        )
        state = {"XT-0001": base("A", None, "Esperando", espera="Bea")}
        sheet = row("XT-0001", "A", None, "Esperando", espera="Bea", donde="Otra")
        assert plan(ctx, tasks, [sheet], state).report == [
            "hoja ← KB  XT-0001 Esperando a: Bea → Ana",
            "hoja ← KB  XT-0001 Dónde: Otra → Huerto",
            "hoja ← KB  XT-0001 Última novedad: — → 20-11: Llamada (tel).",
        ]

    def test_a_sheet_that_writes_nothing_takes_no_new_rows(self) -> None:
        scfg = sync.SheetConfig(title="T", gws=("g",), sheet_writes=frozenset())
        ctx, tasks = kb(scfg=scfg)
        p = plan(ctx, tasks, [row("", "Nueva")], {})
        assert not p.kb_new
        assert [r.titulo for r in p.rows] == ["Nueva"]
        assert p.warnings == ["new row «Nueva»: the sheet writes nothing; add it in the KB"]

    def test_rows_the_kb_does_not_know(self) -> None:
        ctx, tasks = kb("- [ ] XT-0002 · B | plazo: — | complejidad: low | owner: @ana")
        rows = [
            row("XT-0001", "Borrada"),
            row("XT-0099", "Rara"),
            row("XT-0002", "B"),
            row("XT-0002", "B otra"),
        ]
        state = {
            "XT-0001": base("Borrada", None, "Pendiente"),
            "XT-0002": base("B", None, "Pendiente"),
        }
        p = plan(ctx, tasks, rows, state)
        assert [r.tid for r in p.rows] == ["XT-0002", "XT-0099", "XT-0002"]
        assert len(p.warnings) == 2

    def test_owners_show_as_labels_and_come_back_as_handles(self) -> None:
        ctx, tasks = kb("- [ ] XT-0001 · A | plazo: — | complejidad: low | owner: @ana")
        state = {"XT-0001": base("A", None, "Pendiente")}
        p = plan(ctx, tasks, [row("XT-0001", "A", quien="Ana, Beatriz")], state)
        assert p.kb_lines[(HUERTO, 3)].endswith("| owner: @ana, @bea")
        assert p.kb_history[(HUERTO, 3)] == ["Quién (2026-11-22, hoja): Ana → Ana, Beatriz"]

    def test_without_an_espera_column_waiting_keeps_whom(self) -> None:
        scfg = sync.SheetConfig(title="T", gws=("g",), columns=("tarea", "plazo", "estado", "id"))
        line = "- [ ] XT-0001 · A | plazo: — | complejidad: low | espera: @bea"
        state = {"XT-0001": base("A", None, "Esperando", espera="Bea", quien="")}
        ctx, tasks = kb(line, scfg=scfg)
        assert not plan(ctx, tasks, [row("XT-0001", "A", None, "Esperando")], state).kb_lines
        ctx, tasks = kb(line, scfg=scfg)
        p = plan(ctx, tasks, [row("XT-0001", "A", None, "Pendiente")], state)
        assert p.kb_lines[(HUERTO, 3)] == "- [ ] XT-0001 · A | plazo: — | complejidad: low"

    def test_task_row_shows_the_last_novedad(self) -> None:
        ctx, tasks = kb(
            "- [/] XT-0001 · `Regar` [[riego|el huerto]] | plazo: — | complejidad: low"
            " | owner: @ana, @bea",
            "  - Contexto (2026-11-02): → en marcha. Primer paso (mail).",
            "  - Contexto (2026-11-20): Llamada a la tienda (tel).",
            "  - Contexto (2026-11-20): Pedido el presupuesto (mail).",
            "  - Contexto: sin fecha",
        )
        r = sync.task_row(tasks[0], ctx)
        assert (r.titulo, r.quien, r.novedad) == (
            "Regar el huerto",
            "Ana, Beatriz",
            "20-11: Pedido el presupuesto (mail).",
        )


class TestEspera:
    CFG = sync.SheetConfig(title="T", gws=("g",), labels={"@proveedor": "Proveedores"})

    def ctx(self) -> sync.Context:
        waits = {"Ana": "@ana", "Proveedores": "@proveedor"}
        return sync.Context(CFG, self.CFG, {}, HANDLES, waits=waits, today=TODAY)

    def test_the_sheet_shows_labels_and_day_month(self) -> None:
        assert sync.espera_cell("@proveedor", self.CFG) == "Proveedores"
        assert sync.espera_cell("@ana, 2026-12-01", self.CFG) == "Ana, 1-12"
        assert sync.espera_cell("Ayuntamiento", self.CFG) == "Ayuntamiento"
        assert sync.espera_cell("2026-13-45", self.CFG) == "2026-13-45"

    def test_the_kb_gets_handles_and_the_next_date(self) -> None:
        assert sync.espera_from_cell("Proveedores", self.ctx()) == "@proveedor"
        assert sync.espera_from_cell("Ana, 1-12", self.ctx()) == "@ana, 2026-12-01"
        assert sync.espera_from_cell("3-1", self.ctx()) == "2027-01-03"
        assert sync.espera_from_cell("31-2", self.ctx()) == "31-2"
        assert sync.espera_from_cell("Ayuntamiento", self.ctx()) == "Ayuntamiento"

    def test_waiting_from_the_sheet_is_written_in_kb_terms(self) -> None:
        line = "- [ ] XT-0001 · A | plazo: — | complejidad: low | owner: @ana"
        ctx, tasks = kb(line)
        ctx.waits = {"Ana": "@ana"}
        state = {"XT-0001": base("A", None, "Pendiente")}
        p = plan(ctx, tasks, [row("XT-0001", "A", None, "Esperando", espera="Ana")], state)
        assert p.kb_lines[(HUERTO, 3)] == f"{line} | espera: @ana"
        assert p.kb_history[(HUERTO, 3)][1] == "Esperando a (2026-11-22, hoja): — → Ana"
        assert (p.rows[0].espera, p.state["XT-0001"]["espera"]) == ("Ana", "Ana")

    def test_a_new_waiting_row_arrives_in_kb_terms(self) -> None:
        ctx, tasks = kb()
        ctx.waits = {"Ana": "@ana"}
        p = plan(ctx, tasks, [row("", "Nueva", None, "Esperando", espera="Ana, 1-12")], {})
        assert p.kb_new[0].fields["espera"] == "@ana, 2026-12-01"


class TestApplyToFile:
    def test_history_goes_after_the_sub_items_with_their_indent(self) -> None:
        lines = [
            "## Tasks",
            "",
            "- [ ] XT-0001 · A | plazo: —",
            "    - Contexto: x",
            "",
            "    - Enlace: y",
            "- [ ] B",
        ]
        p = sync.Plan(today="2026-11-22")
        p.kb_lines[("n.md", 3)] = "- [x] XT-0001 · A | plazo: —"
        p.kb_history[("n.md", 3)] = ["Estado (2026-11-22, hoja): Pendiente → Hecha"]
        assert sync.apply_to_file(lines, "n.md", p, "## Tasks") == [
            "## Tasks",
            "",
            "- [x] XT-0001 · A | plazo: —",
            "    - Contexto: x",
            "",
            "    - Enlace: y",
            "    - Estado (2026-11-22, hoja): Pendiente → Hecha",
            "- [ ] B",
        ]

    def new_task(self) -> kt.Task:
        return kt.Task(
            kt.ROOT / HUERTO, 0, " ", "XT-0009", "Pan", {"plazo": "—", "complejidad": "medium"}
        )

    def test_history_of_a_task_without_sub_items_takes_the_note_indent(self) -> None:
        lines = ["## Tasks", "- [ ] XT-0001 · A", "- [ ] XT-0002 · B", "\t- Contexto: b"]
        p = sync.Plan(today="2026-11-22")
        p.kb_history[("n.md", 2)] = ["Plazo (2026-11-22, hoja): — → 2026-11-30"]
        assert sync.apply_to_file(lines, "n.md", p, "## Tasks")[2] == (
            "\t- Plazo (2026-11-22, hoja): — → 2026-11-30"
        )

    def test_new_tasks_go_first_in_the_section_with_the_note_indent(self) -> None:
        lines = [
            "## Tasks",
            "",
            "Lo de esta semana.",
            "- [x] Hecha",
            "\t- Contexto: h",
            "- [/] B",
            "---",
        ]
        p = sync.Plan(today="2026-11-22")
        p.kb_new.append(self.new_task())
        assert sync.apply_to_file(lines, HUERTO, p, "## Tasks") == [
            "## Tasks",
            "",
            "Lo de esta semana.",
            "- [ ] XT-0009 · Pan | plazo: — | complejidad: medium",
            "\t- Creada en la hoja el 2026-11-22.",
            "- [x] Hecha",
            "\t- Contexto: h",
            "- [/] B",
            "---",
        ]

    @pytest.mark.parametrize(
        ("section", "at"),
        [(["## TODOs", "", "## Log"], 1), (["## TODOs", "", "Nada aún.", "", "## Log"], 3)],
    )
    def test_new_task_in_a_section_without_tasks_goes_after_its_text(
        self, section: list[str], at: int
    ) -> None:
        p = sync.Plan(today="2026-11-22")
        p.kb_new.append(self.new_task())
        out = sync.apply_to_file(section, HUERTO, p, "## TODOs")
        assert out[at : at + 2] == [
            "- [ ] XT-0009 · Pan | plazo: — | complejidad: medium",
            "  - Creada en la hoja el 2026-11-22.",
        ]
        assert out[at + 2 :] == section[at:]


class TestReadRows:
    def read(self, monkeypatch: pytest.MonkeyPatch, *rows: list[str]) -> list[sync.Row]:
        values = {"values": [[SCFG.header(c) for c in SCFG.columns], *rows]}
        monkeypatch.setattr(sync, "gws", lambda *_args, **_kwargs: values)
        return sync.read_rows("sheet-id", sync.Context(CFG, SCFG, {}, HANDLES))[0]

    def test_rows_with_this_kb_ids_and_new_rows(self, monkeypatch: pytest.MonkeyPatch) -> None:
        rows = self.read(monkeypatch, ["A", "", "", "", "", "", "", "XT-0001"], ["B"])
        assert [(r.tid, r.titulo) for r in rows] == [("XT-0001", "A"), ("", "B")]

    def test_header_cells_right_of_the_columns_stop_the_sync(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        header = [SCFG.header(c) for c in SCFG.columns]
        values = {"values": [[*header, "", "Notas"], ["A"]]}
        monkeypatch.setattr(sync, "gws", lambda *_args, **_kwargs: values)
        with pytest.raises(sync.SyncError, match="Notas"):
            sync.read_rows("sheet-id", sync.Context(CFG, SCFG, {}, HANDLES))
        values["values"][0] = [*header, "", ""]
        assert len(sync.read_rows("sheet-id", sync.Context(CFG, SCFG, {}, HANDLES))[0]) == 1

    def test_a_row_id_with_another_prefix_stops_the_sync(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        with pytest.raises(sync.SyncError, match=r"1 row ID\(s\) are not XT-####: fila 3 «T-0001»"):
            self.read(
                monkeypatch, ["A", "", "", "", "", "", "", "XT-0001"], ["B", *[""] * 6, "T-0001"]
            )

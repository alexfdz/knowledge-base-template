"""Tests for scripts/kb_todos.py (the ranked list) and scripts/kb_sheet_setup.py (the formulas)."""

import argparse
import datetime as dt

import pytest

import kb_sheet_setup as setup
import kb_sheet_sync as sync
import kb_tasks as kt
import kb_todos as todos

HUERTO = "projects/huerto.md"
SCFG = sync.SheetConfig(title="Tareas · KB prueba", gws=("scripts/gws_fake.sh",))


def task(line: str) -> kt.Task:
    parsed = kt.parse_line(kt.ROOT / HUERTO, 4, line)
    assert parsed is not None
    return parsed


def filters(fuente: str = "", actor: str = "", tag: str = "") -> argparse.Namespace:
    return argparse.Namespace(fuente=fuente, actor=actor, tag=tag)


class TestTodos:
    LINE = (
        "- [/] XT-0001 · Regar | plazo: 2026-11-20 | complejidad: low | owner: @ana"
        " | espera: @riego | tags: agua | fuente: mail info@"
    )

    @pytest.mark.parametrize(
        ("args", "kept"),
        [
            (filters(), True),
            (filters(fuente="MAIL"), True),
            (filters(fuente="whatsapp"), False),
            (filters(actor="@riego"), True),
            (filters(actor="@bea"), False),
            (filters(tag="Agua"), True),
            (filters(tag="sol"), False),
        ],
    )
    def test_filters(self, args: argparse.Namespace, kept: bool) -> None:
        assert todos.keep(task(self.LINE), args) is kept

    def test_line(self) -> None:
        assert todos.task_line(task(self.LINE)) == (
            "2026-11-20  low     XT-0001  [en marcha] Regar  (@ana · espera @riego)  [mail info@]"
            f"  ({HUERTO})"
        )

    def test_today_line_separates_the_overdue(self, capsys: pytest.CaptureFixture[str]) -> None:
        tasks = [
            task("- [ ] XT-0001 · Vencida | plazo: 2026-11-01 | complejidad: low"),
            task("- [ ] XT-0004 · Hoy | plazo: 2026-11-22 | complejidad: low"),
            task("- [ ] XT-0002 · Futura | plazo: 2026-12-01 | complejidad: low"),
            task("- [ ] XT-0003 · Sin fecha | plazo: — | complejidad: low"),
        ]
        assert todos.print_list(tasks, dt.date(2026, 11, 22)) == 2
        lines = capsys.readouterr().out.splitlines()
        assert "Vencida" in lines[0] and "Hoy" in lines[1] and "today 2026-11-22" in lines[2]
        assert "Futura" in lines[3] and lines[4].startswith("—")

    def test_priority_order(self) -> None:
        tasks = [
            task("- [ ] XT-0001 · Sin fecha | plazo: — | complejidad: low"),
            task("- [ ] XT-0002 · Alta | plazo: 2026-11-25 | complejidad: high"),
            task("- [ ] XT-0003 · Baja | plazo: 2026-11-25 | complejidad: low"),
        ]
        assert [t.tid for t in sorted(tasks, key=kt.priority_key)] == [
            "XT-0003",
            "XT-0002",
            "XT-0001",
        ]


class TestSetup:
    def test_needs_estado_and_plazo(self) -> None:
        scfg = sync.SheetConfig(title="T", gws=("g",), columns=("tarea", "id"))
        with pytest.raises(kt.ConfigError, match="estado"):
            setup.Sheet(scfg, [])

    def test_card_uses_the_columns_there_are(self) -> None:
        full = setup.Sheet(SCFG, ["Huerto"]).card(icon=False)
        assert "Tareas!B2:B" in full and "Tareas!F2:F" in full and "Tareas!G2:G" in full
        lean = sync.SheetConfig(title="T", gws=("g",), columns=("tarea", "plazo", "estado", "id"))
        card = setup.Sheet(lean, []).card(icon=True)
        assert "Esperando a" not in card and "📁" not in card and card.startswith("IF(Tareas!C2:C")

    def test_boards_follow_the_config(self) -> None:
        scfg = sync.SheetConfig(
            title="T",
            gws=("g",),
            boards=("Tablero",),
            by=("quien", "Por quién", ("Ana", "Bea")),
        )
        boards = setup.Sheet(scfg, []).boards()
        assert list(boards) == ["Tablero", "Por quién"]
        assert [lane[0] for lane in boards["Por quién"]["lanes"]] == ["ANA", "BEA", "OTROS"]

    def test_board_formulas_count_and_sort(self) -> None:
        sheet = setup.Sheet(SCFG, [])
        head, cells = setup.board_formulas(sheet, sheet.boards()["Tablero"])
        assert len(head) == len(cells) == 8
        assert head[0].startswith('="⬜ PENDIENTE · " & IFERROR(ROWS(FILTER(Tareas!A2:A;')
        assert cells[1] == ""

    def test_card_colors_past_column_h(self) -> None:
        rules = setup.card_colors(0, 5, "OTROS")
        formula = rules[0]["addConditionalFormatRule"]["rule"]["booleanRule"]["condition"]
        assert formula["values"][0]["userEnteredValue"].startswith('=AND($L3<>""')

    def test_howto_numbers_only_the_steps_there_are(self) -> None:
        lean = sync.SheetConfig(title="T", gws=("g",), columns=("tarea", "plazo", "estado", "id"))
        lines = setup.howto(lean, ["Tablero"], inbox=False)
        assert lines[0] == "Cómo se usa"
        assert [line.split(".")[0] for line in lines[1:]] == [str(n) for n in range(1, 8)]
        assert (
            lines[3]
            == "3. Las tareas nuevas se escriben en el KB; la sincronización las trae a «Tareas»."
        )
        assert len(setup.howto(SCFG, ["Tablero"], inbox=True)) == 10

    def test_howto_tells_how_to_stop_waiting_and_when_rows_leave(self) -> None:
        text = "\n".join(setup.howto(SCFG, ["Tablero"], inbox=False))
        assert "Para dejar de esperar, cambia el Estado: el KB borra «Esperando a»." in text
        assert "y deja el ID vacío. Sin Dónde no entra en el KB." in text
        assert "Salen de «Tareas» a los 7 días." in text
        kept = sync.SheetConfig(title="T", gws=("g",), keep_closed=True)
        text = "\n".join(setup.howto(kept, ["Tablero"], inbox=True))
        assert "Salen de" not in text and "Sin Dónde" not in text

"""End to end: a throwaway KB with the real scripts and a fake gws that keeps the sheet in JSON."""

import json
import pathlib
import shutil
import subprocess
import sys

import pytest

SCRIPTS = pathlib.Path(__file__).resolve().parent.parent / "scripts"
FAKE_GWS = """#!/usr/bin/env python3
import json, pathlib, sys
store = pathlib.Path(__file__).with_name("fake_sheet.json")
args = sys.argv[1:]
body = json.loads(args[args.index("--json") + 1]) if "--json" in args else None
data = json.loads(store.read_text())
print("Using keyring backend: file")
if "batchUpdate" in args:
    data.setdefault("requests", []).extend(body["requests"])
    store.write_text(json.dumps(data, ensure_ascii=False))
    print(json.dumps({"replies": [{}]}))
elif "get" in args and "values" not in args:
    number_format = data.get("plazo_format")
    cell = {"userEnteredFormat": {"numberFormat": number_format}} if number_format else {}
    sheet = {"properties": {"sheetId": 7}, "data": [{"rowData": [{"values": [cell]}]}]}
    print(json.dumps({"sheets": [sheet]}))
elif "get" in args:
    print(json.dumps({"values": data["values"]}))
elif "update" in args:
    rows = [r for r in body["values"] if any(c != "" for c in r)]
    data["values"] = data["values"][:1] + rows
    store.write_text(json.dumps(data, ensure_ascii=False))
    print(json.dumps({"updatedRows": len(body["values"])}))
"""
CONFIG = """prefix = "XT"
dirs = ["projects"]
actors_page = "context.md"
[places]
"projects/huerto.md" = "Huerto"
[sheet]
title = "Tareas · KB prueba"
gws = ["scripts/fake_gws.py"]
"""
CONTEXT = """# Contexto

## Actors

| Actor | Kind | What it is | Now |
|---|---|---|---|
| `@ana` | person | Ana | — |
| `@bea` | person | Bea | — |
"""
HUERTO = """# Huerto

## Tasks

- [ ] Comprar semillas | plazo: 2026-12-01 | complejidad: low | owner: @ana
- [ ] XT-0001 · Pedir agua | plazo: — | complejidad: medium | owner: @bea | espera: Ayuntamiento
  - Contexto: el riego necesita la toma.

## Log
"""
HEADER = ["Tarea", "Dónde", "Quién", "Plazo", "Estado", "Esperando a", "Depende de", "ID"]
STATE = {
    "XT-0001": {
        "titulo": "Pedir agua",
        "quien": "Bea",
        "plazo": None,
        "estado": "Esperando",
        "espera": "Ayuntamiento",
        "depende": "",
    }
}


@pytest.fixture
def kb(tmp_path: pathlib.Path) -> pathlib.Path:
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    for name in ("kb_tasks.py", "kb_sheet_sync.py", "kb_todos.py", "kb_check.py"):
        shutil.copy(SCRIPTS / name, scripts / name)
    (scripts / "kb_tasks.toml").write_text(CONFIG)
    (scripts / "fake_gws.py").write_text(FAKE_GWS)
    (scripts / "fake_gws.py").chmod(0o755)
    (scripts / "kb_sheet_state.json").write_text(
        json.dumps({"spreadsheet_id": "fake", "tareas": STATE})
    )
    sheet = [
        HEADER,
        ["Pedir agua", "Huerto", "Bea", "", "Hecha", "Ayuntamiento", "", "XT-0001"],
        ["Regar", "Huerto", "Ana", 46357, "Pendiente", "", "", ""],
    ]
    (scripts / "fake_sheet.json").write_text(json.dumps({"values": sheet}))
    (tmp_path / "context.md").write_text(CONTEXT)
    (tmp_path / "projects").mkdir()
    (tmp_path / "projects" / "huerto.md").write_text(HUERTO)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    return tmp_path


def run(kb: pathlib.Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, *args], cwd=kb, capture_output=True, text=True, check=False
    )


def test_checks_skip_a_note_deleted_but_not_staged(kb: pathlib.Path) -> None:
    assert run(kb, "scripts/kb_tasks.py", "ids").returncode == 0
    (kb / "projects" / "notas.md").write_text("# Notas\n")
    subprocess.run(["git", "add", "-A"], cwd=kb, check=True)
    (kb / "projects" / "notas.md").unlink()
    for script in (["scripts/kb_check.py"], ["scripts/kb_tasks.py", "check"]):
        done = run(kb, *script)
        assert done.returncode == 0, done.stderr


def test_a_sync_round_trip(kb: pathlib.Path) -> None:
    before = (kb / "projects" / "huerto.md").read_text()
    dry = run(kb, "scripts/kb_sheet_sync.py", "--dry-run")
    assert dry.returncode == 0, dry.stderr
    assert "nothing written" in dry.stdout
    assert (kb / "projects" / "huerto.md").read_text() == before

    done = run(kb, "scripts/kb_sheet_sync.py")
    assert done.returncode == 0, done.stderr
    note = (kb / "projects" / "huerto.md").read_text().splitlines()
    state = json.loads((kb / "scripts" / "kb_sheet_state.json").read_text())["tareas"]
    today = state["XT-0001"]["cerrada"]
    assert note[4:12] == [
        "- [ ] XT-0003 · Regar | plazo: 2026-12-01 | complejidad: medium | owner: @ana",
        f"  - Creada en la hoja el {today}.",
        "- [ ] XT-0002 · Comprar semillas | plazo: 2026-12-01 | complejidad: low | owner: @ana",
        "- [x] XT-0001 · Pedir agua | plazo: — | complejidad: medium | owner: @bea",
        "  - Contexto: el riego necesita la toma.",
        f"  - Estado ({today}, hoja): Esperando → Hecha",
        f"  - Esperando a ({today}, hoja): Ayuntamiento → —",
        "",
    ]
    sheet = json.loads((kb / "scripts" / "fake_sheet.json").read_text())["values"]
    assert [r[7] for r in sheet[1:]] == ["XT-0002", "XT-0003", "XT-0001"]
    assert sheet[3][4:6] == ["Hecha", ""]
    [request] = json.loads((kb / "scripts" / "fake_sheet.json").read_text())["requests"]
    assert request["updateCells"]["start"] == {"sheetId": 7, "rowIndex": 1, "columnIndex": 3}
    assert len(request["updateCells"]["rows"]) == len(sheet) - 1
    assert plazo_pattern(request) == "ddd d-m-yy"
    assert not (kb / "scripts" / ".kb_sheet_sync.lock").exists()

    again = run(kb, "scripts/kb_sheet_sync.py")
    assert again.returncode == 0, again.stderr
    assert again.stdout.startswith("No changes.")
    assert "Warnings" not in again.stdout

    subprocess.run(["git", "add", "-A"], cwd=kb, check=True)
    check = run(kb, "scripts/kb_tasks.py", "check")
    assert check.returncode == 0, check.stdout
    assert "kb-tasks: OK (3 tasks)" in check.stdout


def plazo_pattern(request: dict) -> str:
    cells = [
        row["values"][0]["userEnteredFormat"]["numberFormat"]
        for row in request["updateCells"]["rows"]
    ]
    assert all(c == cells[0] for c in cells)
    return cells[0]["pattern"]


def test_a_sync_keeps_the_date_format_the_plazo_column_has(kb: pathlib.Path) -> None:
    store = kb / "scripts" / "fake_sheet.json"
    data = json.loads(store.read_text())
    data["plazo_format"] = {"type": "DATE", "pattern": "dd/mm/yyyy"}
    store.write_text(json.dumps(data))
    done = run(kb, "scripts/kb_sheet_sync.py")
    assert done.returncode == 0, done.stderr
    [request] = json.loads(store.read_text())["requests"]
    assert plazo_pattern(request) == "dd/mm/yyyy"


def test_a_held_lock_stops_the_sync(kb: pathlib.Path) -> None:
    (kb / "scripts" / ".kb_sheet_sync.lock").write_text("pid 1 since 2026-12-15T10:00:00\n")
    result = run(kb, "scripts/kb_sheet_sync.py")
    assert result.returncode == 1
    assert "another sync is running" in result.stderr
    assert (kb / "scripts" / ".kb_sheet_sync.lock").exists()


def test_a_reordered_header_stops_the_sync(kb: pathlib.Path) -> None:
    store = kb / "scripts" / "fake_sheet.json"
    data = json.loads(store.read_text())
    data["values"][0] = ["Dónde", "Tarea", *HEADER[2:]]
    store.write_text(json.dumps(data))
    result = run(kb, "scripts/kb_sheet_sync.py")
    assert result.returncode == 1
    assert "row 1 of «Tareas»" in result.stderr
    assert not (kb / "scripts" / ".kb_sheet_sync.lock").exists()


def test_ids_and_todos(kb: pathlib.Path) -> None:
    ids = run(kb, "scripts/kb_tasks.py", "ids")
    assert ids.returncode == 0, ids.stderr
    assert ids.stdout.splitlines()[0] == "XT-0002  projects/huerto.md:5"
    todos = run(kb, "scripts/kb_todos.py")
    assert "XT-0002  Comprar semillas  (@ana)" in todos.stdout
    assert "Next free ID: XT-0003." in todos.stdout

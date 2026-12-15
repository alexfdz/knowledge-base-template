"""Tests for scripts/kb_tasks.py: config, task lines, sub-bullets, checks and IDs."""

import pathlib

import pytest

import kb_tasks as kt

HUERTO = "projects/huerto.md"
CFG = kt.Config(prefix="XT")
ACTORS = {
    "@ana": kt.Actor("@ana", "person", "Ana", "M-0001"),
    "@riego": kt.Actor("@riego", "team", "Riego", "M-0002"),
    "@proveedor": kt.Actor("@proveedor", "fuera", "Proveedor", "—"),
}


def task(line: str, rel: str = HUERTO, number: int = 3) -> kt.Task:
    parsed = kt.parse_line(kt.ROOT / rel, number, line)
    assert parsed is not None
    return parsed


def errors(line: str, cfg: kt.Config = CFG) -> list[str]:
    return kt.task_errors(task(line), cfg, ACTORS)


class TestConfig:
    def test_missing_file_says_what_to_do(self, tmp_path: pathlib.Path) -> None:
        with pytest.raises(kt.ConfigError, match="copy the template"):
            kt.load_config(tmp_path / "kb_tasks.toml")

    def test_reads_the_values(self, tmp_path: pathlib.Path) -> None:
        path = tmp_path / "kb_tasks.toml"
        path.write_text('prefix = "CT"\ndirs = ["projects"]\n[places]\n"projects/a.md" = "A"\n')
        cfg = kt.load_config(path)
        assert (cfg.prefix, cfg.dirs, cfg.places) == ("CT", ("projects",), {"projects/a.md": "A"})
        assert cfg.heading == "## Tasks"

    @pytest.mark.parametrize(
        ("text", "message"),
        [
            ('prefix = "ct"\n', "capital letters"),
            ('prefix = "ABCD"\n', "capital letters"),
            ('prefixx = "CT"\n', "unknown keys"),
            ("prefix = \n", "not valid TOML"),
        ],
    )
    def test_refuses_bad_files(self, tmp_path: pathlib.Path, text: str, message: str) -> None:
        path = tmp_path / "kb_tasks.toml"
        path.write_text(text)
        with pytest.raises(kt.ConfigError, match=message):
            kt.load_config(path)

    def test_task_id_references_use_the_prefix(self) -> None:
        assert kt.Config(prefix="CT").tid_re.findall("CT-0001, T-0002 y MT-0003") == ["CT-0001"]


class TestTaskLine:
    def test_reads_id_text_and_fields(self) -> None:
        t = task(
            "- [/] XT-0012 · Regar | plazo: 2026-12-20 | complejidad: low | owner: @ana, @riego"
            " | espera: @proveedor | depende: xt-0009 XT-0010 | tags: Agua, verano | hoja: Riego"
        )
        assert (t.box, t.tid, t.text, t.is_open) == ("/", "XT-0012", "Regar", True)
        assert t.owners == ["@ana", "@riego"]
        assert t.depends == ["XT-0009", "XT-0010"]
        assert t.tags == ["agua", "verano"]
        assert (t.due, t.complexity, t.fields["hoja"]) == ("2026-12-20", "low", "Riego")

    def test_a_line_without_id(self) -> None:
        t = task("- [ ] Regar | plazo: — | complejidad: high")
        assert (t.tid, t.text, t.due) == ("", "Regar", None)

    def test_wiki_link_alias_stays_in_the_text(self) -> None:
        t = task("- [ ] Leer [[notas/riego|el riego]] | plazo: — | complejidad: low")
        assert t.text == "Leer [[notas/riego|el riego]]"
        assert set(t.fields) == {"plazo", "complejidad"}

    def test_capital_x_is_done(self) -> None:
        assert task("- [X] A | plazo: — | complejidad: low").box == "x"

    def test_indented_checkbox_is_not_a_task(self) -> None:
        assert kt.parse_line(kt.ROOT / HUERTO, 1, "  - [ ] sub | plazo: —") is None

    def test_render_keeps_a_canonical_line(self) -> None:
        line = (
            "- [-] XT-0003 · A | plazo: 2026-11-25 | complejidad: low | owner: @ana"
            " | espera: Ayuntamiento | depende: XT-0001 | tags: a | fuente: mail | hoja: B"
        )
        assert task(line).render() == line

    def test_render_orders_known_fields_and_keeps_unknown_ones_last(self) -> None:
        t = task("- [ ] A | complejidad: low | raro: x | plazo: —")
        assert t.render() == "- [ ] A | plazo: — | complejidad: low | raro: x"

    def test_bad_complexity_ranks_as_medium(self) -> None:
        assert task("- [ ] A | plazo: — | complejidad: urgent").complexity == "medium"


class TestSubBullets:
    @pytest.mark.parametrize(
        ("line", "expected"),
        [
            ("  - Contexto: el detalle", ("Contexto", "", "el detalle")),
            (
                "  - Contexto (2026-12-14): → en marcha. X (mail)",
                ("Contexto", "2026-12-14", "→ en marcha. X (mail)"),
            ),
            (
                "  - Plazo (2026-12-15, hoja): 2026-12-18 → 2026-12-20",
                ("Cambio", "2026-12-15", "Plazo: 2026-12-18 → 2026-12-20"),
            ),
            (
                "  - Esperando a (2026-12-15, hoja): — → @ana",
                ("Cambio", "2026-12-15", "Esperando a: — → @ana"),
            ),
            ("  - Enlace: https://example.org", ("Enlace", "", "https://example.org")),
            ("  - Creada en la hoja el 2026-12-15.", None),
            ("- Contexto: not indented", None),
        ],
    )
    def test_kinds(self, line: str, expected: tuple | None) -> None:
        assert kt.parse_sub(line) == expected

    def test_sub_bullets_belong_to_the_task_above(self) -> None:
        lines = [
            "## Tasks",
            "- [ ] XT-0001 · A | plazo: — | complejidad: low",
            "  - Contexto: a",
            "",
            "  - Propuesta: b",
            "Texto suelto",
            "  - Contexto: no es de A",
            "- [x] XT-0002 · B | plazo: — | complejidad: low",
        ]
        a, b = kt.read_tasks(kt.ROOT / HUERTO, lines)
        assert [s[0] for s in a.subs] == ["Contexto", "Propuesta"]
        assert (a.line, b.line, b.subs) == (2, 8, [])


class TestPlazo:
    @pytest.mark.parametrize(
        ("raw", "iso"), [("2026-12-15", "2026-12-15"), ("—", None), ("-", None)]
    )
    def test_valid(self, raw: str, iso: str | None) -> None:
        assert kt.parse_plazo(raw) == iso

    @pytest.mark.parametrize("raw", ["2026-13-01", "20261215", "15/12/2026", "mañana", ""])
    def test_invalid(self, raw: str) -> None:
        with pytest.raises(ValueError):
            kt.parse_plazo(raw)


class TestTaskErrors:
    def test_a_good_task_has_none(self) -> None:
        line = (
            "- [ ] XT-0001 · A | plazo: 2026-12-01 | complejidad: low | owner: @ana | espera: Juan"
        )
        assert errors(line) == []

    @pytest.mark.parametrize(
        ("line", "message"),
        [
            ("- [ ] A | plazo: — | complejidad: low", "without an ID"),
            ("- [ ] T-0001 · A | plazo: — | complejidad: low", "prefix XT-"),
            ("- [ ] XT-0001 · A | complejidad: low", "no plazo"),
            ("- [ ] XT-0001 · A | plazo: 5d | complejidad: low", "must be YYYY-MM-DD"),
            ("- [ ] XT-0001 · A | plazo: —", "complejidad must be"),
            (
                "- [ ] XT-0001 · A | plazo: — | complejidad: low | estado: esperando",
                "unknown field 'estado'",
            ),
            ("- [ ] XT-0001 · A | plazo: — | complejidad: low | owner: @nadie", "owner @nadie"),
            (
                "- [ ] XT-0001 · A | plazo: — | complejidad: low | owner: @proveedor",
                "owner @proveedor",
            ),
            ("- [ ] XT-0001 · A | plazo: — | complejidad: low | espera: @nadie", "espera @nadie"),
            ("- [ ] XT-0001 · A | plazo: — | complejidad: low | espera:", "espera is empty"),
            ("- [ ] XT-0001 · A | plazo: — | complejidad: low | hoja:", "hoja is empty"),
            ("- [?] XT-0001 · A | plazo: — | complejidad: low", "box [?]"),
            ("- [x] XT-0001 · A | plazo: — | complejidad: lo", "complejidad must be"),
        ],
    )
    def test_each_error(self, line: str, message: str) -> None:
        found = errors(line)
        assert any(message in e for e in found), found
        assert all(e.startswith(f"task at {HUERTO}:3: ") for e in found)

    def test_espera_can_be_an_outside_actor_or_a_date(self) -> None:
        assert errors("- [ ] XT-0001 · A | plazo: — | complejidad: low | espera: @proveedor") == []
        assert errors("- [ ] XT-0001 · A | plazo: — | complejidad: low | espera: 2027-01-15") == []

    def test_old_closed_tasks_without_id_are_not_checked(self) -> None:
        assert errors("- [x] Algo viejo") == []
        assert errors("- [-] Algo viejo | plazo: 5d") == []


class TestIdsAndReferences:
    def tasks(self, *lines: str) -> list[kt.Task]:
        return [task(line, number=n) for n, line in enumerate(lines, 1)]

    def test_duplicate_ids(self) -> None:
        found = kt.id_errors(self.tasks("- [ ] XT-0001 · A", "- [x] XT-0001 · B"))
        assert found == [f"duplicate task ID XT-0001 at {HUERTO}:2 and {HUERTO}:1"]

    def test_depende_must_name_a_task(self) -> None:
        found = kt.id_errors(
            self.tasks("- [ ] XT-0001 · A | depende: XT-0002, XT-0009", "- [ ] XT-0002 · B")
        )
        assert found == [f"task at {HUERTO}:1: depende XT-0009 is not a task of this KB"]

    def test_dangling_references_skip_illustrative_pages(self) -> None:
        texts = [
            ("projects/a.md", "Ver XT-0001 y XT-0007; T-0007 es de otra KB."),
            ("kb-framework.md", "Ejemplo: XT-0042"),
            ("templates/project.md", "XT-0043"),
        ]
        assert kt.reference_errors(CFG, {"XT-0001"}, texts) == [
            "dangling task reference XT-0007 in projects/a.md"
        ]

    def test_actors_without_a_table(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(kt, "actors", lambda cfg: {})
        found = kt.check_tasks(
            CFG, self.tasks("- [ ] XT-0001 · A | plazo: — | complejidad: low | owner: @ana"), []
        )
        assert any("has no Actors table" in e for e in found)

    def test_next_number_ignores_other_prefixes(self) -> None:
        assert kt.next_number(CFG, {"XT-0003", "T-0099", "XT-0010"}) == 11
        assert kt.next_number(CFG, set()) == 1

    def test_assign_ids_in_priority_order(self) -> None:
        tasks = self.tasks(
            "- [ ] Tarde | plazo: 2026-12-01 | complejidad: low",
            "- [/] Pronto alta | plazo: 2026-11-25 | complejidad: high",
            "- [ ] Pronto baja | plazo: 2026-11-25 | complejidad: low",
            "- [x] Cerrada | plazo: — | complejidad: low",
            "- [ ] XT-0004 · Ya tiene | plazo: — | complejidad: low",
        )
        changes = kt.assign_ids(CFG, tasks, {"XT-0004"})
        assert changes == {HUERTO: {3: "XT-0005", 2: "XT-0006", 1: "XT-0007"}}

    def test_with_id_only_inserts_the_id(self) -> None:
        line = "- [/]  Regar  |plazo: —|complejidad: low"
        assert kt.with_id(line, "XT-0001") == "- [/]  XT-0001 · Regar  |plazo: —|complejidad: low"
        with pytest.raises(ValueError, match="not a task line"):
            kt.with_id("  - Contexto: x", "XT-0001")


class TestTemplateWarnings:
    def test_no_template_configured(self) -> None:
        assert kt.template_warnings(CFG) == []

    def test_missing_template_is_a_warning(self, tmp_path: pathlib.Path) -> None:
        cfg = kt.Config(template=str(tmp_path / "nope"))
        assert "not found" in kt.template_warnings(cfg)[0]

    def test_a_copy_that_differs(self, tmp_path: pathlib.Path) -> None:
        (tmp_path / "scripts").mkdir()
        (tmp_path / "scripts" / "kb_tasks.py").write_text("# another version\n")
        (tmp_path / "scripts" / "kb_todos.py").write_text(
            (kt.ROOT / "scripts" / "kb_todos.py").read_text()
        )
        warnings = kt.template_warnings(kt.Config(template=str(tmp_path)))
        assert warnings == [
            "scripts/kb_tasks.py differs from the template's copy: copy it from the template"
        ]

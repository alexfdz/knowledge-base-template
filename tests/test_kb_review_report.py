"""Tests for scripts/kb_review_report.py: the settings, the page and the recorded decisions."""

import json
import pathlib
import re

import pytest

import kb_review_report as rr

TITLE = "Repaso de fuentes · test-kb"
REPORT = f'[report]\ntitle = "{TITLE}"\ndir = "reviews"\n'


def kb(tmp_path: pathlib.Path, toml: str = REPORT) -> pathlib.Path:
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "kb_review.toml").write_text(toml, encoding="utf-8")
    return tmp_path


def content(**extra: object) -> dict:
    base: dict = {"id": "2026-12-31-1109", "period": "del 24-12 09:30 al 31-12 11:09"}
    return {**base, **extra}


def write(path: pathlib.Path, data: object) -> pathlib.Path:
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def rendered(tmp_path: pathlib.Path, data: dict) -> str:
    root = kb(tmp_path)
    page = rr.render(write(tmp_path / "report.json", data), rr.load_settings(root))
    return page.read_text(encoding="utf-8")


def body(page: str) -> str:
    """The part of the page the content fills, without the fixed template around it."""
    return page.split("<main>", 1)[1].split('<div id="fstartwrap">', 1)[0]


FULL = content(
    subtitle="primer repaso",
    status=[{"ok": True, "name": "Correo"}, {"ok": False, "name": "Chats"}],
    stats=[{"n": 51, "text": "correos"}],
    decided=["Ya hablado: **sí**"],
    due=["T-0001 vence hoy"],
    outside=["Lo de Crafters, a su sesión"],
    seen=[
        {
            "source": "Correo · tic@",
            "items": [
                {"tag": "new", "text": "La cena del 9-01 [R1]", "refs": ["R1", "D1"]},
                {"tag": "kb", "text": "Ya apuntado", "refs": []},
            ],
        }
    ],
    replies=[{"code": "R1", "title": "Contestar", "meta": "correo", "text": "Hola,\n¿vale?"}],
    decisions=[
        {"code": "D1", "title": "Fecha", "meta": "", "options": "a o b", "recommendation": "a"}
    ],
    tasks=[{"code": "T1", "title": "Nueva", "where": "projects/x.md", "line": "- [ ] Algo"}],
    kb=[{"code": "K1", "title": "Registro", "what": "Una fila", "where": "registry"}],
    learn=[
        {"code": "L1", "title": "Chat nuevo", "what": "Leerlo en **Chats**", "where": "sources.md"}
    ],
)


class TestSettings:
    def test_reads_the_report_table(self, tmp_path: pathlib.Path) -> None:
        root = kb(tmp_path, REPORT + 'replies_note = "desde el buzón al que llegó"\n')
        settings = rr.load_settings(root)
        assert settings == rr.Settings(TITLE, root / "reviews", "desde el buzón al que llegó")

    def test_an_absolute_folder_stays_as_it_is(self, tmp_path: pathlib.Path) -> None:
        elsewhere = tmp_path / "elsewhere"
        root = kb(tmp_path, f'[report]\ntitle = "t"\ndir = "{elsewhere}"\n')
        assert rr.load_settings(root).folder == elsewhere

    def test_missing_file(self, tmp_path: pathlib.Path) -> None:
        with pytest.raises(rr.ReportError, match="missing"):
            rr.load_settings(tmp_path)

    @pytest.mark.parametrize(
        ("toml", "message"),
        [
            ('log = "x"\n', "no \\[report\\] table"),
            (REPORT + 'colour = "red"\n', "unknown key"),
            ('[report]\ntitle = " "\ndir = "reviews"\n', "`title` must be"),
            ('[report]\ntitle = "t"\n', "`dir` must be"),
        ],
    )
    def test_bad_settings(self, tmp_path: pathlib.Path, toml: str, message: str) -> None:
        with pytest.raises(rr.ReportError, match=message):
            rr.load_settings(kb(tmp_path, toml))


class TestRender:
    def test_the_page_goes_to_the_folder_named_after_the_cut(self, tmp_path: pathlib.Path) -> None:
        root = kb(tmp_path)
        page = rr.render(write(tmp_path / "report.json", FULL), rr.load_settings(root))
        assert page == root / "reviews" / "2026-12-31-1109.html"
        text = page.read_text(encoding="utf-8")
        assert f"<title>{TITLE} · del 24-12 09:30 al 31-12 11:09</title>" in text
        assert f"<h1>{TITLE}</h1>" in text

    def test_every_section_and_card(self, tmp_path: pathlib.Path) -> None:
        page = rendered(tmp_path, FULL)
        for heading in (
            "Ya decidido",
            "Vence hoy y próximo",
            "Qué he visto",
            "Respuestas propuestas",
            "Necesita tu decisión",
            "Cambios de tareas",
            "También al aplicar",
            "Aprendizajes",
            "Fuera del repaso",
        ):
            assert f"<h2>{heading}" in page
        cards = re.findall(r'<section class="card" id="([^"]+)"', page)
        assert cards == ["R1", "D1", "T1", "K1", "L1"]
        assert '<div class="kind">Aprendizaje</div>' in page
        assert "Leerlo en <b>Chats</b>" in page
        assert '<span class="st st-bad">✕ Chats</span>' in page

    def test_empty_sections_are_left_out(self, tmp_path: pathlib.Path) -> None:
        page = body(rendered(tmp_path, content(replies=[], due=[])))
        assert "<h2>" not in page
        assert '<section class="card"' not in page

    def test_why_shows_the_seen_items_that_lead_to_a_card(self, tmp_path: pathlib.Path) -> None:
        page = rendered(tmp_path, FULL)
        r1 = page.split('id="R1"', 1)[1].split("</section>", 1)[0]
        t1 = page.split('id="T1"', 1)[1].split("</section>", 1)[0]
        assert "Por qué" in r1
        assert "La cena del 9-01" in r1
        assert "Por qué" not in t1

    def test_text_is_escaped(self, tmp_path: pathlib.Path) -> None:
        hostile = '<img src=x onerror="alert(1)">'
        data = content(
            due=[hostile],
            seen=[{"source": hostile, "items": [{"tag": "", "text": hostile, "refs": []}]}],
            replies=[{"code": "R1", "title": hostile, "meta": hostile, "text": hostile}],
        )
        page = body(rendered(tmp_path, data))
        assert "<img" not in page
        assert "&lt;img src=x onerror=&quot;alert(1)&quot;&gt;" in page

    def test_the_only_markup_is_bold_code_and_card_links(self, tmp_path: pathlib.Path) -> None:
        page = rendered(tmp_path, content(due=["**hoy** en `make sync`, ver [R2] y no [otro]"]))
        assert (
            '<b>hoy</b> en <code>make sync</code>, ver <a class="ref" href="#R2">R2</a> y no [otro]'
        ) in page

    def test_a_reply_is_shown_as_it_is_sent(self, tmp_path: pathlib.Path) -> None:
        reply = {"code": "R1", "title": "t", "meta": "m", "text": "**no** es negrita\n[R1]"}
        page = rendered(tmp_path, content(replies=[reply]))
        assert '<pre class="mail">**no** es negrita\n[R1]</pre>' in page

    def test_the_replies_note_comes_from_the_settings(self, tmp_path: pathlib.Path) -> None:
        root = kb(tmp_path, REPORT + 'replies_note = "correo desde el buzón"\n')
        reply = {"code": "R1", "title": "t", "meta": "m", "text": "x"}
        page = rr.render(
            write(tmp_path / "r.json", content(replies=[reply])), rr.load_settings(root)
        )
        assert '<span class="h2sub">correo desde el buzón</span>' in page.read_text()

    def test_script_values_cannot_close_the_script(self, tmp_path: pathlib.Path) -> None:
        template = rr.PAGE.read_text(encoding="utf-8")
        page = rendered(tmp_path, content(period="</script><script>alert(1)//"))
        assert page.count("</script>") == template.count("</script>")
        assert f"const TITLE = {json.dumps(TITLE, ensure_ascii=False)};" in page

    def test_the_browser_key_names_the_kb_and_the_cut(self, tmp_path: pathlib.Path) -> None:
        page = rendered(tmp_path, content())
        key = json.dumps(f"{TITLE} · 2026-12-31-1109", ensure_ascii=False)
        assert f"const KEY = {key};" in page

    def test_the_page_loads_nothing_from_outside(self) -> None:
        template = rr.PAGE.read_text(encoding="utf-8")
        assert "default-src 'none'" in template
        assert not re.search(r"https?://|<link|<img|src=", template)

    @pytest.mark.parametrize(
        ("data", "message"),
        [
            ({"period": "p"}, "`id` must be"),
            (content(id="31-12-2026"), "`id` must be"),
            ({"id": "2026-12-31-1109"}, "`period` is missing"),
            (["not", "an", "object"], "`id` must be"),
        ],
    )
    def test_bad_content(self, tmp_path: pathlib.Path, data: object, message: str) -> None:
        settings = rr.load_settings(kb(tmp_path))
        with pytest.raises(rr.ReportError, match=message):
            rr.render(write(tmp_path / "report.json", data), settings)

    def test_content_that_is_not_json(self, tmp_path: pathlib.Path) -> None:
        settings = rr.load_settings(kb(tmp_path))
        (tmp_path / "report.json").write_text("{", encoding="utf-8")
        with pytest.raises(rr.ReportError, match="not valid JSON"):
            rr.render(tmp_path / "report.json", settings)

    def test_missing_content(self, tmp_path: pathlib.Path) -> None:
        settings = rr.load_settings(kb(tmp_path))
        with pytest.raises(rr.ReportError, match="no report content"):
            rr.render(tmp_path / "nope.json", settings)

    def test_a_page_is_rendered_again_until_it_keeps_decisions(
        self, tmp_path: pathlib.Path
    ) -> None:
        settings = rr.load_settings(kb(tmp_path))
        source = write(tmp_path / "report.json", content())
        page = rr.render(source, settings)
        assert rr.render(source, settings) == page
        rr.record(page, write(tmp_path / "d.json", {"date": "2026-12-31", "items": {}}))
        with pytest.raises(rr.ReportError, match="already keeps"):
            rr.render(source, settings)


class TestRecord:
    def page(self, tmp_path: pathlib.Path) -> pathlib.Path:
        return rr.render(write(tmp_path / "report.json", FULL), rr.load_settings(kb(tmp_path)))

    def test_keeps_the_decisions_in_the_page(self, tmp_path: pathlib.Path) -> None:
        page = self.page(tmp_path)
        decisions = {
            "date": "2026-12-31",
            "items": {"R1": {"v": "ok", "n": ""}, "D1": {"v": "change", "n": "</script> b"}},
            "general": "todo bien",
        }
        rr.record(page, write(tmp_path / "d.json", decisions))
        kept = rr.RECORDED.search(page.read_text(encoding="utf-8"))
        assert kept is not None
        assert json.loads(kept[2]) == decisions
        assert "</script> b" not in kept[2]

    @pytest.mark.parametrize(
        ("decisions", "message"),
        [
            ({"items": {}}, "`date` must be"),
            ({"date": "31-12", "items": {}}, "`date` must be"),
            ({"date": "2026-12-31", "items": []}, "`items` must map"),
            ({"date": "2026-12-31", "items": {"R1": {"v": "yes"}}}, "R1: `v` must be"),
            ({"date": "2026-12-31", "items": {"R1": "ok"}}, "R1: `v` must be"),
            ({"date": "2026-12-31", "items": {"R1": {"v": "ok", "n": 3}}}, "R1: `n` must be"),
            ({"date": "2026-12-31", "items": {}, "general": 1}, "`general` must be"),
        ],
    )
    def test_bad_decisions(self, tmp_path: pathlib.Path, decisions: dict, message: str) -> None:
        page = self.page(tmp_path)
        before = page.read_text(encoding="utf-8")
        with pytest.raises(rr.ReportError, match=message):
            rr.record(page, write(tmp_path / "d.json", decisions))
        assert page.read_text(encoding="utf-8") == before

    def test_a_page_not_made_here(self, tmp_path: pathlib.Path) -> None:
        page = tmp_path / "other.html"
        page.write_text("<html></html>", encoding="utf-8")
        with pytest.raises(rr.ReportError, match="no recorded-decisions block"):
            rr.record(page, write(tmp_path / "d.json", {"date": "2026-12-31", "items": {}}))

    def test_a_missing_page(self, tmp_path: pathlib.Path) -> None:
        with pytest.raises(rr.ReportError, match="no page"):
            rr.record(
                tmp_path / "x.html", write(tmp_path / "d.json", {"date": "2026-12-31", "items": {}})
            )


class TestMain:
    def test_render_prints_where_the_page_went(
        self, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        root = kb(tmp_path)
        source = write(tmp_path / "report.json", content())
        assert rr.main(["kb_review_report.py", "render", str(source)], root) == 0
        assert capsys.readouterr().out.strip() == str(root / "reviews" / "2026-12-31-1109.html")

    def test_an_error_is_one_line_and_exit_1(
        self, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        root = kb(tmp_path)
        assert rr.main(["kb_review_report.py", "render", str(tmp_path / "nope.json")], root) == 1
        assert capsys.readouterr().err.startswith("kb_review_report: no report content")

    @pytest.mark.parametrize(
        "args", [[], ["render"], ["record", "a.html"], ["render", "a", "b"], ["show", "a"]]
    )
    def test_wrong_usage(self, args: list[str], capsys: pytest.CaptureFixture[str]) -> None:
        assert rr.main(["kb_review_report.py", *args]) == 2
        assert "render <report.json>" in capsys.readouterr().err

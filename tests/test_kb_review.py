"""Tests for scripts/kb_review.py: the config, the period, collecting, media and the index."""

import pathlib
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

import kb_review as kr

TZ = ZoneInfo("Europe/Madrid")
PY = sys.executable
SOURCES_MD = """# Sources & access

## Sources

### Chat

### Mail

### Chat media

## Review log

| Cut | From | Seen |
|---|---|---|
| 2026-12-01 10:00 | 2026-11-30 09:00 | first |
| 2026-12-04 13:40 | 2026-12-01 09:30 | second |

## Other

| 2027-01-01 00:00 | not a cut |
"""


def kb(tmp_path: pathlib.Path, toml: str, sources: str = SOURCES_MD) -> pathlib.Path:
    (tmp_path / "scripts").mkdir()
    (tmp_path / "sources.md").write_text(sources, encoding="utf-8")
    (tmp_path / "scripts" / "kb_review.toml").write_text(toml, encoding="utf-8")
    return tmp_path


def source(name: str, file: str, code: str, extra: str = "") -> str:
    return f"""
[[source]]
name = "{name}"
file = "{file}"
cmd = ["{{python}}", "-c", {code!r}]
{extra}
"""


def collected(root: pathlib.Path, tmp_path: pathlib.Path) -> tuple[pathlib.Path, dict, kr.Config]:
    cfg = kr.load_config(root)
    outdir = tmp_path / "out"
    outdir.mkdir()
    since = datetime(2026, 12, 4, 13, 10, tzinfo=TZ)
    values = kr.placeholders(since, datetime(2026, 12, 5, 9, 0, tzinfo=TZ), cfg, outdir)
    return outdir, kr.collect(root, outdir, cfg, values), cfg


class TestConfig:
    def test_missing_file(self, tmp_path: pathlib.Path) -> None:
        with pytest.raises(kr.ConfigError, match="not found"):
            kr.load_config(tmp_path)

    @pytest.mark.parametrize(
        ("toml", "message"),
        [
            ('logg = "x"\n' + source("Chat", "chat.txt", "1"), "unknown key"),
            ('log = "x"\n', "no \\[\\[source\\]\\]"),
            (source("Nope", "chat.txt", "1"), "has no `### Nope`"),
            (source("Chat", "a.txt", "1") + source("Mail", "a.txt", "1"), "share a name or a file"),
            (source("Chat", "a.txt", "1", 'list = "("'), "not a valid regex"),
            (source("Chat", "a.txt", "1", 'colour = "red"'), "unknown key"),
            ('[[source]]\nname = "Chat"\nfile = "a.txt"\n', "needs name, file and cmd"),
            (
                source("Chat", "a.txt", "1", 'after = "Mail"')
                + source("Mail", "b.txt", "1", 'after = "Chat"'),
                "after must name",
            ),
        ],
    )
    def test_bad_config(self, tmp_path: pathlib.Path, toml: str, message: str) -> None:
        with pytest.raises(kr.ConfigError, match=message):
            kr.load_config(kb(tmp_path, toml))

    def test_the_report_table_is_left_to_the_report_script(self, tmp_path: pathlib.Path) -> None:
        toml = '[report]\ntitle = "t"\ndir = "reviews"\n' + source("Chat", "chat.txt", "1")
        assert len(kr.load_config(kb(tmp_path, toml)).sources) == 1

    def test_sources_sharing_a_section(self, tmp_path: pathlib.Path) -> None:
        toml = source("Sent", "a.txt", "1", 'section = "Mail"') + source(
            "Family", "b.txt", "1", 'section = "Mail"'
        )
        assert len(kr.load_config(kb(tmp_path, toml)).sources) == 2

    def test_a_section_must_exist(self, tmp_path: pathlib.Path) -> None:
        root = kb(tmp_path, source("Sent", "a.txt", "1", 'section = "Nope"'))
        with pytest.raises(kr.ConfigError, match="has no `### Nope`"):
            kr.load_config(root)

    def test_good_config(self, tmp_path: pathlib.Path) -> None:
        toml = (
            'folder = "~/Downloads/x-review"\n[media]\ndir = "media"\n'
            + source("Chat", "chat.txt", "1", 'lane = "google"\ntimeout = 60')
            + source("Chat media", "media.txt", "1", 'after = "Chat"')
        )
        cfg = kr.load_config(kb(tmp_path, toml))
        assert [s.name for s in cfg.sources] == ["Chat", "Chat media"]
        assert cfg.sources[0].lane == "google" and cfg.sources[0].timeout == 60
        assert cfg.media == kr.Media(dir="media")


class TestPeriod:
    def test_last_cut_is_the_newest_under_the_log_heading(self, tmp_path: pathlib.Path) -> None:
        root = kb(tmp_path, source("Chat", "chat.txt", "1"))
        assert kr.last_cut(root, "Review log", TZ) == datetime(2026, 12, 4, 13, 40, tzinfo=TZ)

    def test_another_heading_name(self, tmp_path: pathlib.Path) -> None:
        root = kb(tmp_path, "", SOURCES_MD.replace("## Review log", "### Registro de repasos"))
        assert kr.last_cut(root, "Registro de repasos", TZ) is not None
        assert kr.last_cut(root, "Review log", TZ) is None

    def test_start_without_a_cut_asks_for_since(
        self, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root = kb(
            tmp_path, source("Chat", "chat.txt", "1"), SOURCES_MD.split("## Review", maxsplit=1)[0]
        )
        monkeypatch.setattr(kr, "ROOT", root)
        cfg = kr.load_config(root)
        with pytest.raises(kr.ConfigError, match="pass --since"):
            kr.start(cfg, None, TZ)
        assert kr.start(cfg, "2026-12-01T08:00", TZ).hour == 8

    def test_start_is_the_cut_minus_the_overlap(
        self, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root = kb(tmp_path, source("Chat", "chat.txt", "1"))
        monkeypatch.setattr(kr, "ROOT", root)
        assert kr.start(kr.load_config(root), None, TZ) == datetime(2026, 12, 4, 13, 10, tzinfo=TZ)

    def test_the_review_folder_stays_out_of_the_repo(
        self, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (tmp_path / "kb").mkdir()
        toml = f'folder = "{tmp_path / "reviews"}"\n' + source("Chat", "chat.txt", "1")
        root = kb(tmp_path / "kb", toml)
        monkeypatch.setattr(kr, "ROOT", root)
        cfg = kr.load_config(root)
        now = datetime(2026, 12, 5, 9, 0, tzinfo=TZ)
        with pytest.raises(kr.ConfigError, match="inside the repo"):
            kr.review_folder(cfg, root / "out", now)
        folder = kr.review_folder(cfg, None, now)
        assert folder.name == "20261205-0900"
        folder.mkdir(parents=True)
        with pytest.raises(kr.ConfigError, match="already exists"):
            kr.review_folder(cfg, None, now)
        assert kr.review_folder(cfg, folder, now) == folder


class TestCollect:
    def test_output_and_placeholders(self, tmp_path: pathlib.Path) -> None:
        code = "import sys; print(sys.argv[1]); print('x', file=sys.stderr)"
        toml = source("Chat", "chat.txt", code).replace('"]', '", "{since}"]')
        outdir, errors, _ = collected(kb(tmp_path, toml), tmp_path)
        assert errors == {}
        assert (outdir / "chat.txt").read_text() == "2026-12-04T13:10\n"
        assert (outdir / "chat.txt.err").read_text() == "x\n"

    def test_a_failure_is_retried_once(self, tmp_path: pathlib.Path) -> None:
        flag = tmp_path / "flag"
        code = (
            f"import pathlib, sys; f = pathlib.Path({str(flag)!r})\n"
            "if not f.exists(): f.touch(); sys.exit('first try fails')\nprint('ok')"
        )
        outdir, errors, _ = collected(kb(tmp_path, source("Chat", "chat.txt", code)), tmp_path)
        assert errors == {} and (outdir / "chat.txt").read_text() == "ok\n"

    def test_retries_zero_runs_once(self, tmp_path: pathlib.Path) -> None:
        flag = tmp_path / "flag"
        code = (
            f"import pathlib, sys; f = pathlib.Path({str(flag)!r})\n"
            "if not f.exists(): f.touch(); sys.exit('first try fails')\nprint('ok')"
        )
        toml = source("Chat", "chat.txt", code, "retries = 0")
        _, errors, _ = collected(kb(tmp_path, toml), tmp_path)
        assert errors == {"Chat": "exit code 1: first try fails"}

    def test_errors_and_skipped_dependants(self, tmp_path: pathlib.Path) -> None:
        toml = (
            source("Chat", "chat.txt", "import sys; sys.exit('no session')")
            + source("Chat media", "media.txt", "print(1)", 'after = "Chat"')
            + source("Mail", "mail.txt", "import time; time.sleep(5)", "timeout = 1")
        )
        _, errors, _ = collected(kb(tmp_path, toml), tmp_path)
        assert errors == {
            "Chat": "exit code 1: no session",
            "Chat media": "skipped: Chat failed",
            "Mail": "timed out after 1 s",
        }

    def test_a_missing_command(self, tmp_path: pathlib.Path) -> None:
        toml = '[[source]]\nname = "Chat"\nfile = "c.txt"\ncmd = ["no-such-reader-xyz"]\n'
        _, errors, _ = collected(kb(tmp_path, toml), tmp_path)
        assert errors == {"Chat": "command not found: no-such-reader-xyz"}

    def test_a_lane_runs_in_order(self, tmp_path: pathlib.Path) -> None:
        log = tmp_path / "log"
        first = f"import time; time.sleep(0.5); open({str(log)!r}, 'a').write('A')"
        second = f"open({str(log)!r}, 'a').write('B')"
        toml = source("Chat", "a.txt", first, 'lane = "g"') + source(
            "Mail", "b.txt", second, 'lane = "g"'
        )
        collected(kb(tmp_path, toml), tmp_path)
        assert log.read_text() == "AB"


class TestMediaAndIndex:
    def test_media_without_a_model(self, tmp_path: pathlib.Path) -> None:
        folder = tmp_path / "media"
        folder.mkdir()
        for name in ("a.opus", "b.ogg", "b.ogg.txt", "c.pdf"):
            (folder / name).write_text("x")
        errors = kr.process_media(folder, kr.Media())
        assert errors == ["a.opus: no whisper model, the voice note is not transcribed"]
        assert kr.process_media(tmp_path / "none", kr.Media()) == []

    def test_index(self, tmp_path: pathlib.Path) -> None:
        tsv = "import sys; print('# box\\tsubject'); print('info\\ta'); print('info\\tb')"
        chat = "print('===== Group (2) ====='); print('hi')"
        toml = (
            "[media]\n"
            + source("Mail", "mail.tsv", tsv, "count_by = 1")
            + source("Chat", "chat.txt", chat, 'list = "^===== (.+?) ====="')
            + source("Chat media", "m.txt", "import sys; sys.exit(3)", 'after = "Chat"')
        )
        outdir, errors, cfg = collected(kb(tmp_path, toml), tmp_path)
        (outdir / "media").mkdir()
        (outdir / "media" / "n.opus").write_text("x")
        (outdir / "media" / "n.opus.txt").write_text("hola")
        (outdir / "media" / "p.heic").write_text("x")
        (outdir / "media" / "p.jpg").write_text("x")
        (outdir / "media" / "n.16k.wav").write_text("x")
        period = (datetime(2026, 12, 4, 13, 10, tzinfo=TZ), datetime(2026, 12, 5, 9, tzinfo=TZ))
        text = kr.index(outdir, cfg, period, errors)
        assert "# Review from 2026-12-04 13:10 to 2026-12-05 09:00" in text
        assert "- **Mail** (`mail.tsv`): 3 lines\n  - info: 2" in text
        assert "- **Chat** (`chat.txt`): 2 lines\n  - Group (2)" in text
        assert "- **Chat media** (`m.txt`): not read" in text
        assert "- 2 files, 1 voice notes transcribed" in text
        assert "- Chat media: exit code 3: (no message)" in text


def test_main_end_to_end(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "kb").mkdir()
    root = kb(tmp_path / "kb", source("Chat", "chat.txt", "print('hi')"))
    monkeypatch.setattr(kr, "ROOT", root)
    outdir = tmp_path / "review"
    monkeypatch.setattr(sys, "argv", ["kb_review.py", "--dir", str(outdir)])
    assert kr.main() == 0
    assert (
        outdir / "index.md"
    ).exists() and "Review from 2026-12-04 13:10" in capsys.readouterr().out
    monkeypatch.setattr(sys, "argv", ["kb_review.py", "--since", "yesterday"])
    assert kr.main() == 2

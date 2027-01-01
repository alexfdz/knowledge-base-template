#!/usr/bin/env python3
"""Render a source review's report as a page of cards, and record the owner's decisions in it.

The `source-review` skill writes the report's content to `report.json` in the review folder,
outside the repo. `render` turns it into a page in the folder that `[report]` names in
scripts/kb_review.toml, named after the cut (`<YYYY-MM-DD-HHMM>.html`). The owner goes through the
proposals one card at a time (OK, Cambiar, No, Luego), or sees them all with «Ver todo», and copies
the decisions into the chat. Once the review is applied, `record` writes them into the page, so
the KB keeps what was decided. The page's labels are in Spanish, the language every KB built on
this template writes to its owner in. This file and its page (kb_review_report.html) are the same
in every KB: copy them from the template, never edit them in a KB.

Content (report.json):
    id          the cut, YYYY-MM-DD-HHMM; it names the page
    period      the review's period, e.g. "del 24-12 09:30 al 31-12 11:09"
    subtitle    one line under the title
    status      [{ok, name}]: each source, read or not
    stats       [{n, text}]: the counts
    decided     lines: what the owner already settled in the conversation
    due         lines: due today and soon
    outside     lines: what belongs to another KB and went to its session
    seen        [{source, items: [{tag: "new" | "kb" | "", text, refs: [codes]}]}]
    replies     [{code, title, meta, text, note}]: text is the message, shown as it is sent
    decisions   [{code, title, meta, options, recommendation}]
    tasks       [{code, title, where, line}]
    kb          [{code, title, what, where}]: also when applying
    learn       [{code, title, what, where}]: what the review taught, for the next one
Only id and period are required; an empty or missing section is left out. Text is plain and
always escaped. In lines, seen items, options, recommendation, what and note, the only markup is
`**bold**`, code between backticks and `[R1]`, a link to that card. Each card shows, under «Por
qué», the seen items whose refs name it.

Decisions (decisions.json): {"date": "YYYY-MM-DD", "items": {code: {"v", "n"}}, "general"}, where
v is ok, change, no, later or "" and n is the owner's note.

Usage:
    python3 scripts/kb_review_report.py render <report.json>
    python3 scripts/kb_review_report.py record <page.html> <decisions.json>
"""

from __future__ import annotations

import dataclasses
import html
import json
import pathlib
import re
import sys
import tomllib
from collections.abc import Callable
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
PAGE = pathlib.Path(__file__).resolve().with_name("kb_review_report.html")
REPORT_KEYS = {"title", "dir", "replies_note"}
CUT = re.compile(r"\d{4}-\d{2}-\d{2}-\d{4}")
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
RECORDED = re.compile(
    r'(<script type="application/json" id="recorded">)(.*?)(</script>)', re.DOTALL
)
OPTIONS = (("ok", "OK"), ("change", "Cambiar"), ("no", "No"), ("later", "Luego"))
VALUES = {value for value, _ in OPTIONS} | {""}
TAGS = {
    "new": '<span class="tag tag-new">nuevo</span>',
    "kb": '<span class="tag tag-kb">ya en la KB</span>',
}
CODE = re.compile(r"`([^`]+)`")
BOLD = re.compile(r"\*\*(.+?)\*\*")
LINK = re.compile(r"\[([A-Z]{1,2}\d{1,3})\]")
HINT = (
    "Las propuestas salen una a una: marca OK, Cambiar, No o Luego y pasa a la siguiente (con "
    "Cambiar, escribe qué cambias y pulsa Siguiente). Al final, <b>Copiar decisiones</b> y pégalo "
    "en el chat. <b>Ver todo</b> enseña la página entera. Lo que marques se guarda en este "
    "navegador, y lo «ya en la KB» lo aplicaron repasos anteriores."
)

Content = dict[str, Any]


class ReportError(Exception):
    """The config, the content or the decisions are not what this script expects."""


@dataclasses.dataclass(frozen=True)
class Settings:
    """What differs between KBs: `[report]` in scripts/kb_review.toml."""

    title: str
    folder: pathlib.Path
    replies_note: str = ""


def load_settings(root: pathlib.Path) -> Settings:
    """Read `[report]` from the KB's scripts/kb_review.toml.

    Raises:
        ReportError: if the file or the table is missing, or a key is unknown or empty.
    """
    path = root / "scripts" / "kb_review.toml"
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as err:
        raise ReportError(f"missing {path}: copy the template's and fill in [report]") from err
    table = data.get("report")
    if not isinstance(table, dict):
        raise ReportError(f"{path}: no [report] table; add its title and dir (see the template's)")
    extra = sorted(set(table) - REPORT_KEYS)
    if extra:
        raise ReportError(f"{path} [report]: unknown key(s) {', '.join(extra)}")
    for key in ("title", "dir"):
        if not isinstance(table.get(key), str) or not table[key].strip():
            raise ReportError(f"{path} [report]: `{key}` must be a non-empty string")
    folder = pathlib.Path(table["dir"]).expanduser()
    return Settings(
        title=table["title"],
        folder=folder if folder.is_absolute() else root / folder,
        replies_note=str(table.get("replies_note", "")),
    )


def esc(text: object) -> str:
    """Escape a value for HTML, quotes included."""
    return html.escape(str(text), quote=True)


def inline(text: object) -> str:
    """Escape text and turn its only markup into HTML: bold, code and links to a card."""
    out = CODE.sub(r"<code>\1</code>", esc(text))
    out = BOLD.sub(r"<b>\1</b>", out)
    return LINK.sub(r'<a class="ref" href="#\1">\1</a>', out)


def script_value(value: object) -> str:
    """A value as JavaScript inside a <script>: JSON that cannot close the element."""
    return json.dumps(value, ensure_ascii=False).replace("</", "<\\/")


def refs_html(refs: list[str]) -> str:
    """The links to the proposals an item leads to."""
    if not refs:
        return ""
    chips = "".join(f'<a class="ref" href="#{esc(r)}">{esc(r)}</a>' for r in refs)
    return f' <span class="refs">→ {chips}</span>'


def decision(code: str, title: str) -> str:
    """The OK / Cambiar / No / Luego buttons and the note of one proposal."""
    radios = "".join(
        f'<label class="opt opt-{value}"><input type="radio" name="d-{esc(code)}" '
        f'value="{value}">{label}</label>'
        for value, label in OPTIONS
    )
    return (
        f'<div class="decide" data-code="{esc(code)}" data-title="{esc(title)}">{radios}'
        '<textarea class="note" placeholder="Qué cambio o nota (opcional)"></textarea></div>'
    )


def card(item: Content, meta: str, body: str, kind: str) -> str:
    """One proposal: its kind, code, title, where it goes, its body and its buttons."""
    code, title = str(item["code"]), str(item["title"])
    return (
        f'<section class="card" id="{esc(code)}"><div class="kind">{esc(kind)}</div>'
        f'<header><span class="code">{esc(code)}</span><span class="title">{esc(title)}</span>'
        f'</header><div class="meta">{esc(meta)}</div>{body}{decision(code, title)}</section>'
    )


def bullets(heading: str, lines: list[str]) -> str:
    """A section of lines written by the review."""
    if not lines:
        return ""
    items = "".join(f"<li>{inline(line)}</li>" for line in lines)
    return f'<h2>{heading}</h2><ul class="plain">{items}</ul>'


def header(c: Content, settings: Settings) -> str:
    """Title, period, the state of each source and the counts."""
    status = "".join(
        f'<span class="st st-{"ok" if s["ok"] else "bad"}">{"✓" if s["ok"] else "✕"} '
        f"{esc(s['name'])}</span>"
        for s in c.get("status", [])
    )
    stats = "".join(
        f'<div class="stat"><b>{esc(s["n"])}</b>{esc(s["text"])}</div>' for s in c.get("stats", [])
    )
    subtitle = f" · {esc(c['subtitle'])}" if c.get("subtitle") else ""
    return (
        f'<header class="top"><h1>{esc(settings.title)}</h1>'
        f'<p class="sub">{esc(c["period"])}{subtitle}</p>'
        f'<div id="banner" class="banner"></div><div class="status">{status}</div>'
        f'<div class="stats">{stats}</div><p class="hint">{HINT}</p></header>'
    )


def seen(c: Content) -> str:
    """What the review saw, by source."""
    if not c.get("seen"):
        return ""
    parts = ["<h2>Qué he visto</h2>"]
    for group in c["seen"]:
        items = "".join(
            f"<li{' class=done' if i.get('tag') == 'kb' else ''}>{TAGS.get(i.get('tag', ''), '')}"
            f"{inline(i['text'])}{refs_html(i.get('refs', []))}</li>"
            for i in group["items"]
        )
        parts.append(
            f"<details open><summary>{esc(group['source'])} "
            f'<span class="count">{len(group["items"])}</span></summary><ul>{items}</ul></details>'
        )
    return "".join(parts)


def context(c: Content) -> dict[str, list[str]]:
    """The seen items each proposal comes from, by proposal code."""
    ctx: dict[str, list[str]] = {}
    for group in c.get("seen", []):
        for item in group["items"]:
            line = f'<li><span class="src">{esc(group["source"])}</span>{inline(item["text"])}</li>'
            for ref in item.get("refs", []):
                ctx.setdefault(ref, []).append(line)
    return ctx


def why(lines: list[str]) -> str:
    """The «Por qué» block of a card."""
    if not lines:
        return ""
    return (
        f'<details class="why" open><summary>Por qué</summary><ul>{"".join(lines)}</ul></details>'
    )


def reply_body(r: Content) -> tuple[str, str]:
    """A proposed reply: the message as it would be sent, and a note."""
    note = f'<p class="small">{inline(r["note"])}</p>' if r.get("note") else ""
    return r.get("meta", ""), f'<pre class="mail">{esc(r["text"])}</pre>{note}'


def decision_body(d: Content) -> tuple[str, str]:
    """A decision for the owner: the options and the recommendation."""
    return d.get("meta", ""), (
        f"<p>{inline(d['options'])}</p>"
        f'<p class="small">Recomiendo: {inline(d["recommendation"])}</p>'
    )


def task_body(t: Content) -> tuple[str, str]:
    """A task change: the line as it goes into the KB."""
    return t.get("where", ""), f'<div class="kbline">{esc(t["line"])}</div>'


def kb_body(k: Content) -> tuple[str, str]:
    """Something else to do when applying, or a learning: what it is and where it goes."""
    return k.get("where", ""), f"<p>{inline(k['what'])}</p>"


Builder = Callable[[Content], tuple[str, str]]
# Key in the content, the kind shown on each card, the section heading and how its cards are made.
SECTIONS: tuple[tuple[str, str, str, Builder], ...] = (
    ("replies", "Respuesta propuesta", "Respuestas propuestas", reply_body),
    ("decisions", "Necesita tu decisión", "Necesita tu decisión", decision_body),
    ("tasks", "Cambio de tarea", "Cambios de tareas", task_body),
    ("kb", "También al aplicar", "También al aplicar", kb_body),
    ("learn", "Aprendizaje", "Aprendizajes", kb_body),
)
SUBTITLES = {
    "decisions": "OK es la recomendación",
    "tasks": "líneas de contexto",
    "learn": "para el próximo repaso",
}


def proposals(c: Content, settings: Settings) -> str:
    """Every proposal and learning, by section, each with its buttons and its «Por qué»."""
    ctx = context(c)
    subtitles = {**SUBTITLES, "replies": settings.replies_note}
    parts = []
    for key, kind, heading, build in SECTIONS:
        if not c.get(key):
            continue
        sub = subtitles.get(key, "")
        subtitle = f' <span class="h2sub">{esc(sub)}</span>' if sub else ""
        parts.append(f"<h2>{heading}{subtitle}</h2>")
        for item in c[key]:
            meta, body = build(item)
            parts.append(card(item, meta, body + why(ctx.get(item["code"], [])), kind))
    return "".join(parts)


def page_html(c: Content, settings: Settings) -> str:
    """The whole page from its content."""
    intro = (
        header(c, settings)
        + bullets("Ya decidido", c.get("decided", []))
        + bullets("Vence hoy y próximo", c.get("due", []))
        + seen(c)
    )
    body = "\n".join(
        [
            f'<div class="intro">{intro}</div>',
            proposals(c, settings),
            f'<div class="outside">{bullets("Fuera del repaso", c.get("outside", []))}</div>',
        ]
    )
    return (
        PAGE.read_text(encoding="utf-8")
        .replace("{{TITLE}}", esc(settings.title))
        .replace("{{PERIOD}}", esc(c["period"]))
        .replace("{{KEY_JSON}}", script_value(f"{settings.title} · {c['id']}"))
        .replace("{{TITLE_JSON}}", script_value(settings.title))
        .replace("{{PERIOD_JSON}}", script_value(c["period"]))
        .replace("{{BODY}}", body)
    )


def read_json(path: pathlib.Path, what: str) -> Any:
    """Read a JSON file, or say which one is wrong.

    Raises:
        ReportError: if it is missing or not JSON.
    """
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as err:
        raise ReportError(f"no {what} at {path}") from err
    except json.JSONDecodeError as err:
        raise ReportError(f"{path} is not valid JSON: {err}") from err


def has_decisions(page: pathlib.Path) -> bool:
    """Whether a page already keeps the owner's decisions."""
    if not page.exists():
        return False
    match = RECORDED.search(page.read_text(encoding="utf-8"))
    return bool(match) and match.group(2).strip() != "null"


def render(content: pathlib.Path, settings: Settings) -> pathlib.Path:
    """Write the report page from its JSON content and return where it went.

    Raises:
        ReportError: if the content lacks its cut or period, or the page already keeps decisions.
    """
    c = read_json(content, "report content")
    if not isinstance(c, dict) or not CUT.fullmatch(str(c.get("id", ""))):
        raise ReportError(f"{content}: `id` must be the review's cut, as YYYY-MM-DD-HHMM")
    if not isinstance(c.get("period"), str) or not c["period"].strip():
        raise ReportError(f"{content}: `period` is missing")
    out = settings.folder / f"{c['id']}.html"
    if has_decisions(out):
        raise ReportError(f"{out} already keeps the owner's decisions: it is not rendered again")
    settings.folder.mkdir(parents=True, exist_ok=True)
    out.write_text(page_html(c, settings), encoding="utf-8")
    return out


def check_decisions(data: Any, path: pathlib.Path) -> None:
    """The decisions have a date, one known value and a note per code, and a general note.

    Raises:
        ReportError: naming what is wrong.
    """
    if not isinstance(data, dict) or not DATE.fullmatch(str(data.get("date", ""))):
        raise ReportError(f"{path}: `date` must be YYYY-MM-DD")
    items = data.get("items")
    if not isinstance(items, dict):
        raise ReportError(f"{path}: `items` must map each card's code to {{v, n}}")
    for code, item in items.items():
        if not isinstance(item, dict) or item.get("v", "") not in VALUES:
            raise ReportError(f"{path}: {code}: `v` must be one of ok, change, no, later or empty")
        if not isinstance(item.get("n", ""), str):
            raise ReportError(f"{path}: {code}: `n` must be text")
    if not isinstance(data.get("general", ""), str):
        raise ReportError(f"{path}: `general` must be text")


def record(page: pathlib.Path, decisions: pathlib.Path) -> None:
    """Write the owner's decisions into the page.

    Raises:
        ReportError: if the decisions are wrong or the page was not made by this script.
    """
    data = read_json(decisions, "decisions")
    check_decisions(data, decisions)
    try:
        text = page.read_text(encoding="utf-8")
    except FileNotFoundError as err:
        raise ReportError(f"no page at {page}") from err
    if not RECORDED.search(text):
        raise ReportError(f"{page}: no recorded-decisions block; render it with this script")
    payload = script_value(data)
    page.write_text(RECORDED.sub(lambda m: m[1] + payload + m[3], text, count=1), encoding="utf-8")


def main(argv: list[str], root: pathlib.Path = ROOT) -> int:
    """Run `render` or `record`; 2 on wrong usage, 1 on an error."""
    if not (argv[1:2] == ["render"] and len(argv) == 3) and not (
        argv[1:2] == ["record"] and len(argv) == 4
    ):
        print(__doc__.split("Usage:")[1].strip(), file=sys.stderr)
        return 2
    try:
        if argv[1] == "render":
            print(render(pathlib.Path(argv[2]), load_settings(root)))
        else:
            record(pathlib.Path(argv[2]), pathlib.Path(argv[3]))
    except ReportError as err:
        print(f"kb_review_report: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

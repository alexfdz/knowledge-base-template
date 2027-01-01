#!/usr/bin/env python3
"""Collect a review's sources into one folder outside the repo (`source-review` skill, step 1).

What it reads comes from scripts/kb_review.toml: one [[source]] per source that the review
collects, each with the read-only command that reads it. What each source is, its rules and how
deep a review reads it live in sources.md, under the same `### <name>`. This file is the same in
every KB: copy it from the template, never edit it here.

Each source's command writes to one file in the review folder (stderr to <file>.err). Sources run
in parallel, except those that share a `lane`, which run one after another; a source with `after`
starts once every source without `after` has finished, and is skipped if the one it names failed.
A failed source is run again `retries` times (once by default). Then, if [media] is set,
it transcribes the voice notes the readers left in the media folder (whisper.cpp) and converts
HEIC and WebP images to JPEG. index.md sums up what each source brought and what failed.

Placeholders in a command: {python} (this Python), {since} and {now} (YYYY-MM-DDTHH:MM, local
time), {since_date}, {ahead_date} (today plus `ahead_days`), {since_epoch}, {dir} (the review
folder) and {media} (the media folder).

Usage:
    scripts/kb_review.py                       # since the last cut in sources.md, minus the overlap
    scripts/kb_review.py --since 2026-12-04T13:40
    scripts/kb_review.py --no-media            # skip the voice notes and the image conversion

Exit codes: 0 every source was read; 1 a source failed (index.md says which); 2 bad config.
"""

from __future__ import annotations

import argparse
import dataclasses
import pathlib
import re
import subprocess
import sys
import tomllib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

ROOT = pathlib.Path(__file__).resolve().parent.parent
CONFIG_FILE = "scripts/kb_review.toml"
# `report` is read by kb_review_report.py, not here.
TOP_KEYS = {
    "log",
    "folder",
    "timezone",
    "overlap_minutes",
    "ahead_days",
    "media",
    "source",
    "report",
}
SOURCE_KEYS = {
    "name",
    "section",
    "file",
    "cmd",
    "lane",
    "after",
    "timeout",
    "retries",
    "list",
    "count_by",
}
MEDIA_KEYS = {"dir", "whisper_model"}
CUT_RE = re.compile(r"^\|\s*(\d{4}-\d{2}-\d{2} \d{2}:\d{2})\s*\|")
AUDIO = {".oga", ".ogg", ".opus", ".m4a", ".mp3", ".aac", ".wav"}
CONVERT = {".heic", ".webp", ".jfif"}
TIME_FORMAT = "%Y-%m-%dT%H:%M"


class ConfigError(Exception):
    """kb_review.toml or sources.md is not what the collector needs."""


@dataclasses.dataclass(frozen=True)
class Source:
    """One source the review collects."""

    name: str
    file: str
    cmd: tuple[str, ...]
    section: str = ""
    lane: str = ""
    after: str = ""
    timeout: int = 1800
    retries: int = 1
    list: str = ""
    count_by: int = 0


@dataclasses.dataclass(frozen=True)
class Media:
    """Where readers leave media, and the whisper.cpp model for the voice notes."""

    dir: str = "media"
    whisper_model: str = ""


@dataclasses.dataclass(frozen=True)
class Config:
    """kb_review.toml."""

    sources: tuple[Source, ...]
    log: str = "Review log"
    folder: str = "~/Downloads/kb-review"
    timezone: str = "Europe/Madrid"
    overlap_minutes: int = 30
    ahead_days: int = 15
    media: Media | None = None


def unknown_keys(table: dict, allowed: set[str], where: str) -> None:
    """Fail on a key the collector does not know, so a typo never goes unnoticed."""
    extra = sorted(set(table) - allowed)
    if extra:
        raise ConfigError(f"{where}: unknown key(s) {', '.join(extra)}")


def parse_source(table: dict) -> Source:
    """One [[source]] table, checked."""
    name = str(table.get("name", "?"))
    unknown_keys(table, SOURCE_KEYS, f"source {name}")
    cmd = table.get("cmd")
    if not table.get("name") or not table.get("file") or not isinstance(cmd, list) or not cmd:
        raise ConfigError(f"source {name}: needs name, file and cmd (a list of strings)")
    pattern = str(table.get("list", ""))
    if pattern:
        try:
            re.compile(pattern)
        except re.error as err:
            raise ConfigError(f"source {name}: list is not a valid regex ({err})") from err
    return Source(
        name=name,
        file=str(table["file"]),
        cmd=tuple(str(part) for part in cmd),
        section=str(table.get("section", "")),
        lane=str(table.get("lane", "")),
        after=str(table.get("after", "")),
        timeout=int(table.get("timeout", 1800)),
        retries=int(table.get("retries", 1)),
        list=pattern,
        count_by=int(table.get("count_by", 0)),
    )


def check_sources(sources: tuple[Source, ...], sections: set[str]) -> None:
    """Unique names and files, a sources.md section for each, `after` naming a first-wave one.

    Several sources may share one section (`section`, which defaults to the name).
    """
    names = [s.name for s in sources]
    files = [s.file for s in sources]
    if len(set(names)) != len(names) or len(set(files)) != len(files):
        raise ConfigError("two sources share a name or a file")
    first_wave = {s.name for s in sources if not s.after}
    for source in sources:
        section = source.section or source.name
        if section not in sections:
            raise ConfigError(f"source {source.name}: sources.md has no `### {section}`")
        if source.after and source.after not in first_wave:
            raise ConfigError(f"source {source.name}: after must name a source that waits for none")


def source_sections(root: pathlib.Path) -> set[str]:
    """The `### <name>` headings of sources.md."""
    path = root / "sources.md"
    if not path.exists():
        raise ConfigError("sources.md not found")
    lines = path.read_text(encoding="utf-8").splitlines()
    return {line[4:].strip() for line in lines if line.startswith("### ")}


def load_config(root: pathlib.Path) -> Config:
    """Read and check scripts/kb_review.toml."""
    path = root / CONFIG_FILE
    if not path.exists():
        raise ConfigError(f"{CONFIG_FILE} not found: copy the template's and list the sources")
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    unknown_keys(data, TOP_KEYS, CONFIG_FILE)
    sources = tuple(parse_source(table) for table in data.pop("source", []))
    if not sources:
        raise ConfigError(f"{CONFIG_FILE} lists no [[source]]")
    check_sources(sources, source_sections(root))
    data.pop("report", None)
    media = data.pop("media", None)
    if media is not None:
        unknown_keys(media, MEDIA_KEYS, "[media]")
        media = Media(**media)
    return Config(sources=sources, media=media, **data)


def last_cut(root: pathlib.Path, log: str, tz: ZoneInfo) -> datetime | None:
    """The newest cut in the table under the `log` heading of sources.md, if there is one."""
    cuts, inside = [], False
    for line in (root / "sources.md").read_text(encoding="utf-8").splitlines():
        if line.startswith("#"):
            inside = line.lstrip("#").strip() == log
        elif inside and (match := CUT_RE.match(line)):
            cuts.append(match.group(1))
    if not cuts:
        return None
    return datetime.strptime(max(cuts), "%Y-%m-%d %H:%M").replace(tzinfo=tz)


def placeholders(since: datetime, now: datetime, cfg: Config, outdir: pathlib.Path) -> dict:
    """The values a command may use."""
    media = outdir / (cfg.media.dir if cfg.media else "media")
    return {
        "python": sys.executable,
        "since": since.strftime(TIME_FORMAT),
        "now": now.strftime(TIME_FORMAT),
        "since_date": f"{since:%Y-%m-%d}",
        "ahead_date": f"{now + timedelta(days=cfg.ahead_days):%Y-%m-%d}",
        "since_epoch": str(int(since.timestamp())),
        "dir": str(outdir),
        "media": str(media),
    }


def run_once(root: pathlib.Path, outdir: pathlib.Path, source: Source, values: dict) -> str:
    """Run a source's command; stdout to its file, stderr to <file>.err. Returns an error or ""."""
    cmd = [part.format(**values) for part in source.cmd]
    try:
        done = subprocess.run(
            cmd, cwd=root, capture_output=True, text=True, timeout=source.timeout, check=False
        )
    except FileNotFoundError:
        return f"command not found: {cmd[0]}"
    except subprocess.TimeoutExpired:
        return f"timed out after {source.timeout} s"
    (outdir / source.file).write_text(done.stdout, encoding="utf-8")
    if done.stderr.strip():
        (outdir / f"{source.file}.err").write_text(done.stderr, encoding="utf-8")
    if done.returncode:
        last = (done.stderr.strip().splitlines() or ["(no message)"])[-1]
        return f"exit code {done.returncode}: {last[:160]}"
    return ""


def run_source(root: pathlib.Path, outdir: pathlib.Path, source: Source, values: dict) -> str:
    """Run a source, and again up to `retries` times while it fails. Returns the error left."""
    error = run_once(root, outdir, source, values)
    for _ in range(source.retries):
        if not error:
            break
        error = run_once(root, outdir, source, values)
    return error


def lanes(sources: list[Source]) -> list[list[Source]]:
    """Sources sharing a lane run one after another; every other source runs on its own."""
    grouped: dict[str, list[Source]] = {}
    alone = []
    for source in sources:
        if source.lane:
            grouped.setdefault(source.lane, []).append(source)
        else:
            alone.append([source])
    return list(grouped.values()) + alone


def collect(root: pathlib.Path, outdir: pathlib.Path, cfg: Config, values: dict) -> dict:
    """Run every source, the ones with `after` once the rest are done. Returns name → error."""
    errors: dict[str, str] = {}
    waves = [[s for s in cfg.sources if not s.after], [s for s in cfg.sources if s.after]]
    for wave in waves:
        ready = [s for s in wave if not errors.get(s.after)]
        errors |= {s.name: f"skipped: {s.after} failed" for s in wave if errors.get(s.after)}
        groups = lanes(ready)
        if not groups:
            continue
        with ThreadPoolExecutor(max_workers=len(groups)) as pool:
            done = pool.map(
                lambda group: {s.name: run_source(root, outdir, s, values) for s in group}, groups
            )
            for result in done:
                errors |= result
    return {name: error for name, error in errors.items() if error}


def transcribe(audio: pathlib.Path, model: pathlib.Path) -> str:
    """whisper.cpp transcript next to the audio, as <audio>.txt. Returns an error or ""."""
    wav = audio.with_suffix(".16k.wav")
    steps = [
        ["ffmpeg", "-loglevel", "error", "-y", "-i", str(audio), "-ar", "16000", "-ac", "1"],
        ["whisper-cli", "-m", str(model), "-l", "auto", "-np", "-otxt", "-of", str(audio)],
    ]
    steps[0].append(str(wav))
    steps[1].append(str(wav))
    for cmd in steps:
        try:
            done = subprocess.run(cmd, capture_output=True, text=True, timeout=900, check=False)
        except FileNotFoundError:
            return f"{audio.name}: {cmd[0]} is not installed"
        if done.returncode:
            return f"{audio.name}: {cmd[0]} failed: {done.stderr.strip()[-160:]}"
    wav.unlink(missing_ok=True)
    return ""


def convert_image(path: pathlib.Path) -> str:
    """A JPEG copy of a HEIC or WebP image, with macOS sips. Returns an error or ""."""
    cmd = ["sips", "-s", "format", "jpeg", str(path), "--out", str(path.with_suffix(".jpg"))]
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=False)
    except FileNotFoundError:
        return f"{path.name}: sips is not installed, the image is not converted"
    return f"{path.name}: sips failed: {done.stderr.strip()[-160:]}" if done.returncode else ""


def media_step(path: pathlib.Path, model: pathlib.Path | None) -> str:
    """Transcribe a voice note or convert an image, if it needs it. Returns an error or ""."""
    suffix = path.suffix.lower()
    if suffix in AUDIO and not path.name.endswith(".16k.wav"):
        if path.with_name(path.name + ".txt").exists():
            return ""
        if model is None or not model.exists():
            return f"{path.name}: no whisper model, the voice note is not transcribed"
        return transcribe(path, model)
    if suffix in CONVERT and not path.with_suffix(".jpg").exists():
        return convert_image(path)
    return ""


def process_media(folder: pathlib.Path, media: Media) -> list[str]:
    """Transcribe the voice notes not yet transcribed and convert images. Returns the errors."""
    if not folder.is_dir():
        return []
    model = pathlib.Path(media.whisper_model).expanduser() if media.whisper_model else None
    files = sorted(p for p in folder.rglob("*") if p.is_file())
    return [error for path in files if (error := media_step(path, model))]


def source_lines(outdir: pathlib.Path, source: Source) -> list[str]:
    """What a source brought: its lines, and the listed or counted values when configured."""
    path = outdir / source.file
    rows = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    lines = [f"- **{source.name}** (`{source.file}`): {len(rows)} lines"]
    if source.list:
        pattern = re.compile(source.list)
        lines += [f"  - {m.group(1)}" for row in rows if (m := pattern.search(row))]
    if source.count_by:
        counts: dict[str, int] = {}
        for row in rows:
            cells = row.split("\t")
            if not row.startswith("#") and len(cells) >= source.count_by:
                key = cells[source.count_by - 1]
                counts[key] = counts.get(key, 0) + 1
        lines += [f"  - {key}: {n}" for key, n in sorted(counts.items())]
    if (outdir / f"{source.file}.err").exists():
        lines.append(f"  - messages from the reader in `{source.file}.err`: read them")
    return lines


def media_lines(folder: pathlib.Path) -> list[str]:
    """How many media files and transcripts the review folder holds."""
    files = sorted(p for p in folder.rglob("*") if p.is_file()) if folder.is_dir() else []
    notes = [p for p in files if p.name.endswith(tuple(f"{a}.txt" for a in AUDIO))]
    converted = {p.with_suffix(".jpg") for p in files if p.suffix.lower() in CONVERT}
    media = [
        p
        for p in files
        if p not in notes and p not in converted and not p.name.endswith(".16k.wav")
    ]
    lines = [f"- {len(media)} files, {len(notes)} voice notes transcribed"]
    return lines + [f"  - `{p.relative_to(folder.parent)}`" for p in notes]


def index(
    outdir: pathlib.Path, cfg: Config, period: tuple[datetime, datetime], errors: dict
) -> str:
    """index.md: the period, what each source brought and what failed."""
    since, now = period
    lines = [f"# Review from {since:%Y-%m-%d %H:%M} to {now:%Y-%m-%d %H:%M}", ""]
    lines += [f"Folder: `{outdir}`", "", "## Sources", ""]
    for source in cfg.sources:
        if source.name in errors:
            lines.append(f"- **{source.name}** (`{source.file}`): not read")
        else:
            lines += source_lines(outdir, source)
    if cfg.media:
        lines += ["", "## Media", "", *media_lines(outdir / cfg.media.dir)]
    lines += ["", "## Errors", ""]
    lines += [f"- {name}: {error}" for name, error in errors.items()] or ["- none"]
    return "\n".join(lines) + "\n"


def review_folder(cfg: Config, given: pathlib.Path | None, now: datetime) -> pathlib.Path:
    """The folder of this review: outside the repo, and new unless it was given."""
    base = pathlib.Path(cfg.folder).expanduser()
    outdir = (given or base / f"{now:%Y%m%d-%H%M}").resolve()
    if outdir == ROOT or ROOT in outdir.parents:
        raise ConfigError(f"{outdir} is inside the repo: downloads stay out of it")
    if given is None and outdir.exists():
        raise ConfigError(f"{outdir} already exists: wait a minute or pass --dir")
    return outdir


def start(cfg: Config, given: str | None, tz: ZoneInfo) -> datetime:
    """The start of the period: --since, or the last cut minus the overlap."""
    if given:
        return datetime.strptime(given, TIME_FORMAT).replace(tzinfo=tz)
    cut = last_cut(ROOT, cfg.log, tz)
    if cut is None:
        raise ConfigError(f"no cut in sources.md under `{cfg.log}`: pass --since")
    return cut - timedelta(minutes=cfg.overlap_minutes)


def main() -> int:
    """Collect, write index.md and print it."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n", 1)[0])
    parser.add_argument("--since", help="local time YYYY-MM-DDTHH:MM (default: last cut - overlap)")
    parser.add_argument("--dir", type=pathlib.Path, help="review folder (default: folder/<now>)")
    parser.add_argument("--no-media", action="store_true", help="skip voice notes and images")
    args = parser.parse_args()
    try:
        cfg = load_config(ROOT)
        tz = ZoneInfo(cfg.timezone)
        now = datetime.now(tz)
        since = start(cfg, args.since, tz)
        outdir = review_folder(cfg, args.dir, now)
    except (ConfigError, tomllib.TOMLDecodeError, TypeError, ValueError) as err:
        print(f"kb_review: {err}", file=sys.stderr)
        return 2
    outdir.mkdir(parents=True, exist_ok=True)
    print(f"review from {since:%Y-%m-%d %H:%M} -> {outdir}", flush=True)
    errors = collect(ROOT, outdir, cfg, placeholders(since, now, cfg, outdir))
    if cfg.media and not args.no_media:
        problems = process_media(outdir / cfg.media.dir, cfg.media)
        errors |= {f"media {n}": problem for n, problem in enumerate(problems, 1)}
    summary = index(outdir, cfg, (since, now), errors)
    (outdir / "index.md").write_text(summary, encoding="utf-8")
    print(summary)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())

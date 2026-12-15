"""Tests for scripts/kb_check.py: reading a registry's IDs."""

import pathlib

import pytest

import kb_check


def test_a_missing_registry_defines_nothing(tmp_path: pathlib.Path) -> None:
    assert kb_check.registry_ids("I", tmp_path / "ideas.md") == (set(), [])


def test_registry_ids_and_duplicates(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(kb_check, "ROOT", tmp_path)
    registry = tmp_path / "ideas.md"
    row = "| {} | idea | a | b | c | d |"
    registry.write_text(
        "\n".join(
            [row.format("I-0001"), row.format("I-0001"), row.format("I-0002"), "| I-0003 | short |"]
        ),
        encoding="utf-8",
    )
    ids, errors = kb_check.registry_ids("I", registry)
    assert ids == {"I-0001", "I-0002"}
    assert len(errors) == 1 and errors[0] == "duplicate ID I-0001 in ideas.md"

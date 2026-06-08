"""Tests for rubric iteration caps from environment."""

from __future__ import annotations

import importlib

import docbuilder.evaluation.rubric as rubric_mod


def test_max_review_iterations_reads_env(monkeypatch) -> None:
    monkeypatch.setenv("DOCBUILDER_MAX_REVIEW_ITERATIONS", "2")
    importlib.reload(rubric_mod)
    assert rubric_mod.max_review_iterations == 2
    importlib.reload(rubric_mod)


def test_max_formatter_iterations_reads_env(monkeypatch) -> None:
    monkeypatch.setenv("DOCBUILDER_MAX_FORMATTER_ITERATIONS", "1")
    importlib.reload(rubric_mod)
    assert rubric_mod.max_formatter_review_iterations == 1
    importlib.reload(rubric_mod)

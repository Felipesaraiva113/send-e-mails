from __future__ import annotations

import pytest

from app.templates import render


def test_render_substitutes_name() -> None:
    email = render("welcome", "Maria Silva")
    assert "Maria Silva" in email.subject
    assert "Maria Silva" in email.html
    assert "Maria Silva" in email.text
    assert "{{" not in email.html


def test_render_empty_name_uses_fallback() -> None:
    email = render("day_1", "   ")
    assert "aluno(a)" in email.html


def test_render_escapes_html_but_not_text() -> None:
    email = render("day_2", "<b>Ana</b>")
    assert "&lt;b&gt;Ana&lt;/b&gt;" in email.html
    assert "<b>Ana</b>" not in email.html
    assert "<b>Ana</b>" in email.text


def test_render_rejects_unknown_template() -> None:
    with pytest.raises(ValueError):
        render("bogus", "Maria")

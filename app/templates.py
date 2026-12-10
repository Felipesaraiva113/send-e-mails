from __future__ import annotations

import html
import re
from pathlib import Path

from .models import RenderedEmail

TEMPLATE_DIR = Path(__file__).parent / "email_templates"
TEMPLATE_KEYS = ("welcome", "day_1", "day_2")
FALLBACK_NAME = "aluno(a)"

_PLACEHOLDER = re.compile(r"\{\{\s*nome\s*\}\}")


def _read(key: str, suffix: str) -> str:
    path = TEMPLATE_DIR / f"{key}.{suffix}"
    if not path.is_file():
        raise FileNotFoundError(f"Template ausente: {path}")
    content = path.read_text(encoding="utf-8").strip()
    if not content:
        raise ValueError(f"Template vazio: {path}. Preencha o conteudo antes de enviar.")
    return content


def _substitute(template: str, value: str) -> str:
    return _PLACEHOLDER.sub(lambda _match: value, template)


def render(key: str, nome: str | None) -> RenderedEmail:
    if key not in TEMPLATE_KEYS:
        raise ValueError(f"template_key invalido: {key}")

    safe_nome = (nome or "").strip() or FALLBACK_NAME
    subject = _substitute(_read(key, "subject.txt"), safe_nome)
    html_body = _substitute(_read(key, "body.html"), html.escape(safe_nome, quote=False))
    text_body = _substitute(_read(key, "body.txt"), safe_nome)
    return RenderedEmail(subject=subject, html=html_body, text=text_body)

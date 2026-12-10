from __future__ import annotations

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class Student:
    id: int
    nome: str
    email: str


@dataclass(frozen=True)
class Delivery:
    id: int
    student_id: int
    template_key: str
    scheduled_for: date
    status: str
    attempts: int


@dataclass(frozen=True)
class RenderedEmail:
    subject: str
    html: str
    text: str

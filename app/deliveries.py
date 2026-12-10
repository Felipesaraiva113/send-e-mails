from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Protocol

from .config import Settings
from .email_provider import PermanentProviderError, ProviderError
from .models import Delivery, Student
from .templates import render

logger = logging.getLogger(__name__)

TEMPLATE_KEYS = ("welcome", "day_1", "day_2")
DAY_OFFSETS = {"day_1": 1, "day_2": 2}
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class Repository(Protocol):
    async def list_students(self) -> list[Student]: ...
    async def get_student(self, student_id: int) -> Student | None: ...
    async def list_optouts(self) -> set[int]: ...
    async def get_welcome(self, student_id: int) -> Delivery | None: ...
    async def get_delivery(
        self, student_id: int, template_key: str, scheduled_for: date
    ) -> Delivery | None: ...
    async def insert_delivery(
        self, student_id: int, template_key: str, scheduled_for: date
    ) -> Delivery | None: ...
    async def mark_sent(self, delivery_id: int, provider_message_id: str) -> None: ...
    async def mark_failed(self, delivery_id: int, error: str) -> None: ...
    async def mark_skipped(self, delivery_id: int, reason: str) -> None: ...


class Provider(Protocol):
    async def send(
        self,
        *,
        to: str,
        subject: str,
        html: str,
        text: str,
        idempotency_key: str,
        from_address: str,
        reply_to: str | None = None,
    ) -> str: ...


@dataclass
class Action:
    student: Student
    template_key: str
    scheduled_for: date
    delivery: Delivery | None
    reason: str


@dataclass
class Summary:
    planned: int = 0
    sent: int = 0
    failed: int = 0
    filtered: int = 0


class DeliveryService:
    def __init__(
        self,
        repository: Repository,
        provider: Provider | None,
        settings: Settings,
        today: date,
    ) -> None:
        self._repo = repository
        self._provider = provider
        self._settings = settings
        self._today = today

    def _eligibility(self, student: Student, optouts: set[int]) -> str | None:
        email = (student.email or "").strip().lower()
        if not email or not _EMAIL_RE.match(email):
            return "invalid_email"
        if student.id in optouts:
            return "opted_out"
        allowed = self._settings.allowed_recipients
        if allowed and email not in allowed:
            return "recipient_not_allowed"
        return None

    def _welcome_action(self, student: Student, welcome: Delivery | None) -> Action | None:
        if welcome is None:
            return Action(student, "welcome", self._today, None, "new")
        if welcome.status in ("sent", "skipped"):
            return None
        if welcome.status == "failed" and welcome.attempts >= self._settings.max_attempts:
            return None
        return Action(student, "welcome", welcome.scheduled_for, welcome, "retry")

    async def _actions_for_student(
        self, student: Student, template: str | None, force: bool
    ) -> list[Action]:
        welcome = await self._repo.get_welcome(student.id)
        actions: list[Action] = []

        if template in (None, "welcome"):
            action = self._welcome_action(student, welcome)
            if action is not None:
                actions.append(action)

        if template in ("day_1", "day_2"):
            keys = [template]
        elif template is None:
            keys = ["day_1", "day_2"]
        else:
            keys = []

        if keys and (welcome is None or welcome.status != "sent"):
            return actions

        for key in keys:
            target = welcome.scheduled_for + timedelta(days=DAY_OFFSETS[key])
            if not force and self._today < target:
                continue
            existing = await self._repo.get_delivery(student.id, key, target)
            if existing is None:
                actions.append(Action(student, key, target, None, "new"))
            elif existing.status in ("sent", "skipped") or (
                existing.status == "failed"
                and existing.attempts >= self._settings.max_attempts
            ):
                continue
            else:
                actions.append(Action(student, key, target, existing, "retry"))

        return actions

    async def _actions_for_students(
        self, students: list[Student], template: str | None, force: bool
    ) -> tuple[list[Action], list[tuple[Student, str]]]:
        optouts = await self._repo.list_optouts()
        actions: list[Action] = []
        filtered: list[tuple[Student, str]] = []
        for student in students:
            reason = self._eligibility(student, optouts)
            if reason is not None:
                filtered.append((student, reason))
                continue
            actions.extend(await self._actions_for_student(student, template, force))
        return actions, filtered

    async def _claim(self, action: Action) -> Delivery | None:
        if action.delivery is not None:
            return action.delivery
        delivery = await self._repo.insert_delivery(
            action.student.id, action.template_key, action.scheduled_for
        )
        if delivery is not None:
            return delivery
        if action.template_key == "welcome":
            return await self._repo.get_welcome(action.student.id)
        return await self._repo.get_delivery(
            action.student.id, action.template_key, action.scheduled_for
        )

    async def _send(self, student: Student, delivery: Delivery) -> Delivery | None:
        if delivery.status in ("sent", "skipped"):
            return None
        if (
            delivery.status == "failed"
            and delivery.attempts >= self._settings.max_attempts
        ):
            return None
        if self._provider is None:
            raise RuntimeError("provider ausente com DRY_RUN=false")

        rendered = render(delivery.template_key, student.nome)
        recipient = self._settings.test_email or student.email
        idempotency_key = (
            f"{delivery.student_id}:{delivery.template_key}:"
            f"{delivery.scheduled_for.isoformat()}"
        )

        try:
            message_id = await self._provider.send(
                to=recipient,
                subject=rendered.subject,
                html=rendered.html,
                text=rendered.text,
                idempotency_key=idempotency_key,
                from_address=self._settings.email_from,
                reply_to=self._settings.email_reply_to,
            )
        except PermanentProviderError as exc:
            await self._repo.mark_failed(delivery.id, f"permanent: {exc}")
            logger.error(
                "send_failed student_id=%s template=%s permanent=true",
                delivery.student_id,
                delivery.template_key,
            )
            return None
        except ProviderError as exc:
            await self._repo.mark_failed(delivery.id, f"transient: {exc}")
            logger.warning(
                "send_failed student_id=%s template=%s permanent=false",
                delivery.student_id,
                delivery.template_key,
            )
            return None

        await self._repo.mark_sent(delivery.id, message_id)
        logger.info(
            "sent student_id=%s template=%s scheduled_for=%s",
            delivery.student_id,
            delivery.template_key,
            delivery.scheduled_for.isoformat(),
        )
        return delivery

    async def run(
        self,
        *,
        template: str | None = None,
        student_id: int | None = None,
        force: bool = False,
    ) -> Summary:
        if template is not None and template not in TEMPLATE_KEYS:
            raise ValueError(f"template invalido: {template}")

        if student_id is not None:
            student = await self._repo.get_student(student_id)
            if student is None:
                logger.error("student_not_found student_id=%s", student_id)
                return Summary()
            students = [student]
        else:
            students = await self._repo.list_students()

        actions, filtered = await self._actions_for_students(students, template, force)
        summary = Summary(planned=len(actions), filtered=len(filtered))
        for student, reason in filtered:
            logger.info(
                "student_filtered student_id=%s reason=%s", student.id, reason
            )

        if self._settings.dry_run:
            for action in actions:
                logger.info(
                    "dry_run student_id=%s template=%s scheduled_for=%s reason=%s",
                    action.student.id,
                    action.template_key,
                    action.scheduled_for.isoformat(),
                    action.reason,
                )
            return summary

        pending: list[tuple[Student, Delivery]] = []
        for action in actions:
            delivery = await self._claim(action)
            if delivery is None:
                continue
            if delivery.status in ("sent", "skipped"):
                continue
            if (
                delivery.status == "failed"
                and delivery.attempts >= self._settings.max_attempts
            ):
                continue
            pending.append((action.student, delivery))

        semaphore = asyncio.Semaphore(self._settings.send_concurrency)

        async def send_one(student: Student, delivery: Delivery) -> Delivery | None:
            async with semaphore:
                return await self._send(student, delivery)

        results = await asyncio.gather(
            *(send_one(student, delivery) for student, delivery in pending)
        )
        for result in results:
            if result is not None:
                summary.sent += 1
            else:
                summary.failed += 1

        return summary

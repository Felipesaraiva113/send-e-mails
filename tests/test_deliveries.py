from __future__ import annotations

from datetime import date

from app.deliveries import DeliveryService
from app.email_provider import PermanentProviderError, TransientProviderError
from app.models import Student

from .conftest import FakeProvider, InMemoryRepository, make_settings

DAY_0 = date(2026, 1, 1)


def _service(repo, provider, settings, today=DAY_0):
    return DeliveryService(repository=repo, provider=provider, settings=settings, today=today)


def _student(student_id=1, email="maria@exemplo.com") -> Student:
    return Student(id=student_id, nome="Maria Silva", email=email)


async def test_welcome_is_sent_once() -> None:
    repo = InMemoryRepository()
    repo.add_student(_student())
    provider = FakeProvider()
    settings = make_settings(allowed_recipients=("maria@exemplo.com",))

    first = await _service(repo, provider, settings).run()
    assert first.sent == 1
    assert len(provider.calls) == 1
    assert str(provider.calls[0]["idempotency_key"]).split(":")[1] == "welcome"
    assert "Maria Silva" in str(provider.calls[0]["subject"])

    second = await _service(repo, provider, settings).run()
    assert second.sent == 0
    assert len(provider.calls) == 1
    assert len(repo.all_deliveries()) == 1


async def test_full_sequence_day_1_and_day_2() -> None:
    repo = InMemoryRepository()
    repo.add_student(_student())
    provider = FakeProvider()
    settings = make_settings(allowed_recipients=("maria@exemplo.com",))

    assert (await _service(repo, provider, settings, DAY_0).run()).sent == 1
    assert (await _service(repo, provider, settings, date(2026, 1, 2)).run()).sent == 1
    assert (await _service(repo, provider, settings, date(2026, 1, 3)).run()).sent == 1
    assert (await _service(repo, provider, settings, date(2026, 1, 4)).run()).sent == 0

    templates = [str(call["idempotency_key"]).split(":")[1] for call in provider.calls]
    assert templates == ["welcome", "day_1", "day_2"]
    assert all("Maria Silva" in str(call["subject"]) for call in provider.calls)


async def test_recipient_allowlist_filters_before_claim() -> None:
    repo = InMemoryRepository()
    repo.add_student(_student(email="outro@exemplo.com"))
    provider = FakeProvider()
    settings = make_settings(allowed_recipients=("maria@exemplo.com",))

    summary = await _service(repo, provider, settings).run()
    assert summary.filtered == 1
    assert summary.sent == 0
    assert provider.calls == []
    assert repo.all_deliveries() == []


async def test_optout_and_invalid_email_are_filtered() -> None:
    repo = InMemoryRepository()
    repo.add_student(_student(1, "maria@exemplo.com"))
    repo.add_student(_student(2, "sem-arroba"))
    repo.optouts.add(1)
    provider = FakeProvider()
    settings = make_settings()

    summary = await _service(repo, provider, settings).run()
    assert summary.filtered == 2
    assert summary.sent == 0


async def test_dry_run_does_not_write_or_send() -> None:
    repo = InMemoryRepository()
    repo.add_student(_student())
    settings = make_settings(dry_run=True, allowed_recipients=("maria@exemplo.com",))

    summary = await _service(repo, None, settings).run()
    assert summary.planned == 1
    assert summary.sent == 0
    assert repo.all_deliveries() == []


async def test_test_email_redirects_recipient() -> None:
    repo = InMemoryRepository()
    repo.add_student(_student())
    provider = FakeProvider()
    settings = make_settings(
        allowed_recipients=("maria@exemplo.com",), test_email="inbox@exemplo.com"
    )

    await _service(repo, provider, settings).run()
    assert provider.calls[0]["to"] == "inbox@exemplo.com"


async def test_transient_failure_increments_attempts_then_retries() -> None:
    repo = InMemoryRepository()
    repo.add_student(_student())
    provider = FakeProvider(error=TransientProviderError("boom"))
    settings = make_settings(allowed_recipients=("maria@exemplo.com",))

    failed = await _service(repo, provider, settings).run()
    assert failed.failed == 1
    welcome = await repo.get_welcome(1)
    assert welcome is not None
    assert welcome.status == "failed"
    assert welcome.attempts == 1

    provider.error = None
    retried = await _service(repo, provider, settings).run()
    assert retried.sent == 1
    welcome = await repo.get_welcome(1)
    assert welcome is not None
    assert welcome.status == "sent"
    assert welcome.attempts == 1


async def test_permanent_failure_marks_failed() -> None:
    repo = InMemoryRepository()
    repo.add_student(_student())
    provider = FakeProvider(error=PermanentProviderError("invalid"))
    settings = make_settings(allowed_recipients=("maria@exemplo.com",))

    summary = await _service(repo, provider, settings).run()
    assert summary.failed == 1
    welcome = await repo.get_welcome(1)
    assert welcome is not None
    assert welcome.status == "failed"


async def test_max_attempts_stops_retries() -> None:
    repo = InMemoryRepository()
    repo.add_student(_student())
    provider = FakeProvider(error=TransientProviderError("boom"))
    settings = make_settings(allowed_recipients=("maria@exemplo.com",), max_attempts=1)

    await _service(repo, provider, settings).run()
    provider.error = None
    summary = await _service(repo, provider, settings).run()
    assert summary.planned == 0
    assert summary.sent == 0

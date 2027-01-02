"""Whether a source's current settings have been applied by a sync (spec 018)."""

from openrag.core.config import AccessConfig, SourceConfig
from openrag.core.interfaces import SyncState
from openrag.core.models import SourceType
from openrag.worker.pipeline import settings_applied, source_settings, unapplied_sources


def files_source(
    name: str = "ledger", path: str = "/data/ledger", **access: object
) -> SourceConfig:
    return SourceConfig(
        type=SourceType.FILES,
        name=name,
        options={"path": path},
        access=AccessConfig(**(access or {"public": True})),  # type: ignore[arg-type]
    )


def synced(source: SourceConfig, settings: str | None = "same") -> SyncState:
    """A stored state; ``settings="same"`` records the source's current fingerprint."""
    return SyncState(
        source=source.name,
        cursor="1767000000.0",
        settings=source_settings(source) if settings == "same" else settings,
    )


# --- settings_applied (T002)


def test_no_recorded_sync_is_not_applied() -> None:
    assert settings_applied(files_source(), None) is False


def test_recorded_sync_without_settings_is_not_applied() -> None:
    source = files_source()
    assert settings_applied(source, synced(source, settings=None)) is False


def test_sync_with_the_current_settings_is_applied() -> None:
    source = files_source()
    assert settings_applied(source, synced(source)) is True


def test_changed_access_is_not_applied() -> None:
    """Principle I: a source just restricted to a group must show as pending."""
    state = synced(files_source())
    assert settings_applied(files_source(groups={"payments"}), state) is False


def test_changed_options_are_not_applied() -> None:
    before = files_source()
    state = synced(before)
    after = files_source()
    after.options["include"] = ["**/*.md"]
    assert settings_applied(after, state) is False


def test_changed_secrets_or_schedule_are_still_applied() -> None:
    before = files_source()
    state = synced(before)
    after = files_source()
    after.auth = {"secret_ref": "env:OTHER_TOKEN"}
    after.sync = {"schedule": "0 * * * *"}
    assert settings_applied(after, state) is True


# --- unapplied_sources (T003)


def test_unapplied_sources_in_configuration_order_with_their_state() -> None:
    fresh = files_source("fresh")
    changed = files_source("changed")
    current = files_source("current")
    changed_state = synced(files_source("changed", path="/elsewhere"))
    states = {
        "current": synced(current),
        "changed": changed_state,
        "removed": synced(files_source("removed")),  # no longer configured: left out
    }
    result = unapplied_sources([fresh, current, changed], states)
    assert result == [(fresh, None), (changed, changed_state)]


def test_unapplied_sources_is_empty_when_everything_is_applied() -> None:
    a, b = files_source("a"), files_source("b")
    assert unapplied_sources([a, b], {"a": synced(a), "b": synced(b)}) == []

"""Target guard for the restore drill. Rejection happens before any action."""

from __future__ import annotations

import pytest

from scripts.deck_restore_drill import DrillError, guard_target

OK_URL = "postgresql://user:pass@db.example/deck_drill_test"
PROD_URL = "postgresql://user:pass@db.example/deck_test"
KB_URL = "postgresql://user:pass@db.example/deck_kb_test"


def test_bare_test_database_is_accepted() -> None:
    guarded = guard_target(
        "deck_drill_test",
        deck_database_url=None,
        deck_kb_database_url=None,
    )
    assert guarded.database_name == "deck_drill_test"


def test_url_test_database_is_accepted() -> None:
    guarded = guard_target(
        OK_URL,
        deck_database_url="postgresql://user:pass@db.example/deck",
        deck_kb_database_url="postgresql://user:pass@db.example/deck_kb",
    )
    assert guarded.database_name == "deck_drill_test"


@pytest.mark.parametrize(
    "target",
    [
        "deck",
        "deck_prod",
        "test",
        "postgresql://user:pass@db.example/deck",
        "postgresql://user:pass@db.example/deck_prod",
    ],
)
def test_target_without_test_suffix_is_rejected(target: str) -> None:
    with pytest.raises(DrillError) as caught:
        guard_target(target, deck_database_url=None, deck_kb_database_url=None)
    assert caught.value.step == "guard"
    assert "://" not in str(caught.value)
    assert "db.example" not in str(caught.value)


@pytest.mark.parametrize("target", [None, "", "   ", "\n"])
def test_missing_target_is_rejected(target: str | None) -> None:
    with pytest.raises(DrillError) as caught:
        guard_target(target, deck_database_url=PROD_URL, deck_kb_database_url=KB_URL)
    assert caught.value.step == "guard"
    assert str(caught.value) == "missing target"


def test_production_url_is_rejected_even_when_it_ends_with_test() -> None:
    with pytest.raises(DrillError) as caught:
        guard_target(PROD_URL, deck_database_url=PROD_URL, deck_kb_database_url=None)
    assert caught.value.step == "guard"
    assert str(caught.value) == "target matches a production database"


def test_knowledge_production_url_is_rejected_even_when_it_ends_with_test() -> None:
    with pytest.raises(DrillError) as caught:
        guard_target(KB_URL, deck_database_url=None, deck_kb_database_url=KB_URL)
    assert str(caught.value) == "target matches a production database"


def test_same_production_database_name_is_rejected() -> None:
    target = "postgresql://user:pass@db.example/deck_test"
    production = "postgresql://user:pass@other.example/deck_test"
    with pytest.raises(DrillError) as caught:
        guard_target(target, deck_database_url=production, deck_kb_database_url=None)
    assert str(caught.value) == "target matches a production database"
    assert "other.example" not in str(caught.value)


def test_casefold_production_name_is_rejected() -> None:
    with pytest.raises(DrillError) as caught:
        guard_target(
            "postgresql://user:pass@db.example/Deck_test",
            deck_database_url="postgresql://user:pass@db.example/deck_test",
            deck_kb_database_url=None,
        )
    assert caught.value.step == "guard"


@pytest.mark.parametrize(
    "target",
    [
        "deck_TEST",
        "deck_Test",
        "DECK_TEST",
        "deck_test_x",
        "deck_test_extra",
        "_TEST",
        "postgresql://user:pass@db.example/deck_TEST",
        "postgresql://user:pass@db.example/deck_test_x",
        "postgresql://user:pass@db.example/Deck_TEST",
    ],
)
def test_case_and_suffix_tricks_are_rejected(target: str) -> None:
    with pytest.raises(DrillError) as caught:
        guard_target(target, deck_database_url=None, deck_kb_database_url=None)
    assert caught.value.step == "guard"
    assert str(caught.value) == "target database name must end with _test"


@pytest.mark.parametrize(
    "target",
    [
        "/tmp/deck_test",
        "./deck_test",
        "../deck_test",
        "~/deck_test",
        "backups/deck_test",
        "deck_test\\extra",
    ],
)
def test_path_target_is_rejected(target: str) -> None:
    with pytest.raises(DrillError) as caught:
        guard_target(target, deck_database_url=None, deck_kb_database_url=None)
    assert str(caught.value) == "target path rejected"


def test_empty_database_url_is_rejected() -> None:
    with pytest.raises(DrillError) as caught:
        guard_target(
            "postgresql://user:pass@db.example",
            deck_database_url=None,
            deck_kb_database_url=None,
        )
    assert caught.value.step == "guard"


def test_unparsed_production_url_does_not_block_another_test_database() -> None:
    guarded = guard_target(
        OK_URL,
        deck_database_url="not a url",
        deck_kb_database_url="",
    )
    assert guarded.database_name == "deck_drill_test"

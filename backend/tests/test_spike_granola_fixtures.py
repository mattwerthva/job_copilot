"""Sanity tests for the SPIKE-1/SPIKE-2 fixture captures (PRD §11).

These do NOT hit the network and do NOT depend on `GRANOLA_API_KEY` — they just
assert the redacted fixture files under `tests/fixtures/` are well-formed and
match the exact shape captured live from the Granola public API, so whoever
picks up WP1.4 can trust them as ground truth for `granola_client.py` parsing.

This is throwaway-spike scaffolding, not the WP1.4 implementation itself
(`app/granola_client.py` and `app/services/granola.py` are still
`NotImplementedError` stubs owned by WP1.4).
"""

import json
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures"


def _load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


def test_granola_list_fixture_matches_live_shape() -> None:
    data = _load("granola_list.json")
    assert set(data) >= {"notes", "hasMore", "cursor"}
    assert isinstance(data["notes"], list) and len(data["notes"]) > 0
    for note in data["notes"]:
        assert note["id"].startswith("not_")
        assert note["object"] == "note"
        assert set(note) >= {"id", "object", "title", "owner", "created_at", "updated_at"}
        assert set(note["owner"]) >= {"name", "email"}
        # exact sync-cursor field name confirmed by SPIKE-2
        assert note["updated_at"].endswith("Z")


def test_granola_get_fixture_is_a_hand_typed_note_with_a_summary() -> None:
    """SPIKE-1: no calendar_event, still carries a real summary."""
    data = _load("granola_get.json")
    assert data["id"].startswith("not_")
    assert data["calendar_event"] is None
    assert data["transcript"] is None
    assert data["summary_text"]
    assert data["summary_markdown"]
    assert isinstance(data["folder_membership"], list) and data["folder_membership"]
    for folder in data["folder_membership"]:
        assert set(folder) >= {"object", "id", "name", "parent_folder_id", "space_id"}


def test_granola_get_meeting_fixture_has_calendar_event() -> None:
    data = _load("granola_get_meeting.json")
    assert data["calendar_event"] is not None
    assert set(data["calendar_event"]) >= {
        "event_title",
        "invitees",
        "organiser",
        "calendar_event_id",
        "scheduled_start_time",
        "scheduled_end_time",
    }
    # SPIKE-1/2 finding: transcript was null on every live document we saw,
    # calendar-scheduled meetings included.
    assert data["transcript"] is None


def test_granola_folders_fixture_is_a_flat_list_with_parent_pointers() -> None:
    data = _load("granola_folders.json")
    assert set(data) >= {"folders", "hasMore", "cursor"}
    for folder in data["folders"]:
        assert folder["object"] == "folder"
        assert folder["id"].startswith("fol_")
        assert "parent_folder_id" in folder
        # SPIKE-2 finding: folders have no updated_at/created_at field at all.
        assert "updated_at" not in folder
        assert "created_at" not in folder

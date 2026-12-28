# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
import pytest

from state import StateError, load_state, save_state, is_exported, mark_exported


def test_load_state_missing_file_returns_empty(tmp_path):
    path = tmp_path / "state.json"
    assert load_state(str(path)) == {"exported_hunts": []}


def test_mark_exported_and_is_exported():
    state = {"exported_hunts": []}
    state = mark_exported(state, "H.111")
    assert is_exported(state, "H.111")
    assert not is_exported(state, "H.222")


def test_save_and_reload_state_persists(tmp_path):
    path = tmp_path / "state.json"
    state = mark_exported({"exported_hunts": []}, "H.111")
    save_state(str(path), state)

    reloaded = load_state(str(path))
    assert is_exported(reloaded, "H.111")


@pytest.mark.parametrize("content", [b"not valid json{", b"", b"[]", b"\xff\xfe"])
def test_load_state_refuses_a_damaged_file_and_leaves_it_alone(tmp_path, content):
    path = tmp_path / "state.json"
    path.write_bytes(content)
    with pytest.raises(StateError, match="state.json"):
        load_state(str(path))
    assert path.read_bytes() == content


def test_a_damaged_state_file_error_says_where(tmp_path):
    path = tmp_path / "state.json"
    path.write_text('{\n  "exported_hunts": ["H.1",]\n}')
    with pytest.raises(StateError, match="line 2"):
        load_state(str(path))


def test_mark_exported_is_idempotent_for_repeated_calls():
    state = {"exported_hunts": []}
    state = mark_exported(state, "H.111")
    state = mark_exported(state, "H.111")
    assert state["exported_hunts"].count("H.111") == 1


from state import ProcessedHunt, processed_hunts, record_failure, reset_failure, is_failed


def test_mark_exported_records_time_and_description():
    state = mark_exported({"exported_hunts": []}, "H.1", "export_x")
    meta = state["exported_meta"]["H.1"]
    assert meta["description"] == "export_x"
    assert meta["exported_at"].endswith("+00:00")


def test_mark_exported_without_description_still_works():
    state = mark_exported({"exported_hunts": []}, "H.1")
    assert state["exported_meta"]["H.1"]["description"] == ""


def test_record_failure_keeps_description():
    state = record_failure({"exported_hunts": []}, "H.1", "bad", 3, "export_x")
    assert state["failed_hunts"]["H.1"]["description"] == "export_x"


def test_reset_failure_allows_retry():
    state = record_failure({"exported_hunts": []}, "H.1", "bad", 1)
    assert is_failed(state, "H.1")
    assert not is_failed(reset_failure(state, "H.1"), "H.1")


def test_processed_hunts_newest_first_and_untimed_last():
    state = {
        "exported_hunts": ["H.A", "H.B", "H.OLD"],
        "exported_meta": {
            "H.A": {"exported_at": "2026-11-29T10:00:00+00:00", "description": "a"},
            "H.B": {"exported_at": "2026-11-29T12:00:00+00:00", "description": "b"},
        },
        "failed_hunts": {"H.F": {"status": "failed", "attempts": 3, "reason": "bad",
                                 "last_attempt": "2026-11-29T11:00:00+00:00"}},
    }
    hunts = processed_hunts(state)
    assert [h.hunt_id for h in hunts] == ["H.B", "H.F", "H.A", "H.OLD"]
    assert hunts[1] == ProcessedHunt("H.F", "failed", "", "2026-11-29T11:00:00+00:00", 3, "bad")
    assert (hunts[3].status, hunts[3].when) == ("exported", "")


def test_processed_hunts_of_empty_state():
    assert processed_hunts({"exported_hunts": []}) == []


def test_a_hunt_exported_with_missing_fields_is_a_mismatch_until_a_clean_export():
    state = mark_exported({"exported_hunts": []}, "H.1", "export_x", "A1 is missing x")
    hunt = processed_hunts(state)[0]
    assert (hunt.status, hunt.reason) == ("mismatch", "A1 is missing x")
    assert processed_hunts(mark_exported(state, "H.1", "export_x"))[0].status == "exported"


from state import is_skipped, skip_mapping, skipped_names, undo_skip


def test_skips_add_up_and_can_be_undone():
    state = skip_mapping({"exported_hunts": []}, "H.1", ["A"], False, "export_x")
    assert skipped_names(state, "H.1") == {"A"} and not is_skipped(state, "H.1")
    state = skip_mapping(state, "H.1", ["B"], True, "export_x")
    assert skipped_names(state, "H.1") == {"A", "B"} and is_skipped(state, "H.1")
    assert skipped_names(state, "H.2") == set()
    state = undo_skip(state, "H.1")
    assert skipped_names(state, "H.1") == set() and not is_skipped(state, "H.1")


def test_state_files_without_skips_still_work():
    assert skipped_names({"exported_hunts": []}, "H.1") == set()
    assert undo_skip({"exported_hunts": []}, "H.1") == {"exported_hunts": []}


def test_processed_hunts_list_fully_skipped_hunts():
    state = skip_mapping({"exported_hunts": []}, "H.1", ["A", "B"], True, "export_x")
    state = skip_mapping(state, "H.PART", ["A"], False)  # still waiting for another decision
    hunts = processed_hunts(state)
    assert [(h.hunt_id, h.status, h.description, h.skipped) for h in hunts] == [("H.1", "skipped", "export_x", 2)]
    assert "A, B" in hunts[0].reason


def test_an_exported_hunt_keeps_its_status_and_counts_its_skips():
    state = mark_exported(skip_mapping({"exported_hunts": []}, "H.1", ["A"], False), "H.1")
    assert [(h.status, h.skipped) for h in processed_hunts(state)] == [("exported", 1)]

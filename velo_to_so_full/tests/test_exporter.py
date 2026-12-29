# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
import threading
import time

import elasticsearch
import grpc
import pytest

import exporter as export_module
import velastic_log
from es_index import BulkResult

MAPPINGS = {
    "A1": {"x": {"target": "a1.x", "type": "keyword"}},
    "A2": {"x": {"target": "a2.x", "type": "keyword"}},
}


@pytest.fixture
def fake_export_deps(monkeypatch):
    """Stub out Velociraptor/ES calls for export_hunt; returns recorded calls."""
    calls = {"bulk": [], "templates": []}

    monkeypatch.setattr(export_module, "is_hunt_finished", lambda status: True)
    monkeypatch.setattr(
        export_module, "get_hunt_results",
        lambda config, hunt_id, artifact, timeout, on_batch=None: iter([{"x": artifact}]),
    )
    monkeypatch.setattr(
        export_module, "normalize_row_full",
        lambda row, artifact, mapping, hunt_id, hosts, details: {"norm": row, "mapping": mapping},
    )
    monkeypatch.setattr(
        export_module, "ensure_index_template",
        lambda es, artifact, mapping: calls["templates"].append(artifact),
    )

    def fake_stream_index(es, actions, chunk_size, on_chunk=None, workers=1):
        docs = [action["_source"] for action in actions]
        calls["bulk"].append((actions.hunt_id, actions.artifact, docs))
        return BulkResult(success=len(docs))

    monkeypatch.setattr(export_module, "stream_index", fake_stream_index)
    monkeypatch.setattr(export_module, "ensure_added_fields", lambda es, artifact, mapping: None)
    monkeypatch.setattr(export_module, "host_details", lambda config: {"C.1": {"host.ip": "10.0.0.5"}})
    monkeypatch.setattr(export_module, "hunt_row_counts", lambda config, hunt_id: {})
    monkeypatch.setattr(export_module, "sample_rows",
                        lambda config, hunt_id, artifact, limit: [{"x": artifact}])
    calls["count"] = 1
    monkeypatch.setattr(export_module, "count_hunt_docs",
                        lambda es, hunt_id, artifact: calls["count"])
    return calls


def _set_hunt_artifacts(monkeypatch, artifacts):
    monkeypatch.setattr(
        export_module, "get_hunt_status",
        lambda config, hunt_id: {"State": "STOPPED", "Artifacts": artifacts},
    )


def test_export_hunt_indexes_rows_for_each_mapped_artifact(monkeypatch, fake_export_deps):
    _set_hunt_artifacts(monkeypatch, ["A1", "A2"])

    export_module.export_hunt({}, "fake-es", "H.111", MAPPINGS)

    assert [c[1] for c in fake_export_deps["bulk"]] == ["A1", "A2"]
    assert fake_export_deps["templates"] == ["A1", "A2"]
    assert fake_export_deps["bulk"][0][2] == [{"norm": {"x": "A1"}, "mapping": MAPPINGS["A1"]}]


def test_export_hunt_skips_unmapped_artifacts(monkeypatch, fake_export_deps, capsys):
    _set_hunt_artifacts(monkeypatch, ["A1", "Unmapped.Thing"])

    export_module.export_hunt({}, "fake-es", "H.111", MAPPINGS)

    assert [c[1] for c in fake_export_deps["bulk"]] == ["A1"]
    assert "no mapping for Unmapped.Thing" in capsys.readouterr().err


def _set_samples(monkeypatch, samples):
    monkeypatch.setattr(export_module, "sample_rows",
                        lambda config, hunt_id, artifact, limit: samples[artifact])


def test_export_hunt_stops_before_indexing_when_no_mapped_field_is_in_the_results(monkeypatch, fake_export_deps):
    _set_hunt_artifacts(monkeypatch, ["A1", "A2"])
    _set_samples(monkeypatch, {"A1": [{"x": 1}], "A2": [{"renamed": 1}]})

    # An ExportVerificationError, so that watch mode gives up after --max-attempts.
    with pytest.raises(export_module.ExportVerificationError, match=r"field mismatch for H\.111: A2 .*missing: x"):
        export_module.export_hunt({}, "fake-es", "H.111", MAPPINGS)
    assert fake_export_deps["bulk"] == fake_export_deps["templates"] == []


def test_export_hunt_warns_and_exports_when_some_mapped_fields_are_missing(monkeypatch, fake_export_deps, capsys):
    _set_hunt_artifacts(monkeypatch, ["A1"])
    mappings = {"A1": {**MAPPINGS["A1"], "gone": {"target": "a1.gone", "type": "keyword"}}}
    _set_samples(monkeypatch, {"A1": [{"x": None, "extra": 1}]})

    result = export_module.export_hunt({}, "fake-es", "H.111", mappings)

    assert result["field_warning"] == "A1 is missing gone"
    assert len(fake_export_deps["bulk"]) == 1
    err = capsys.readouterr().err
    assert err.startswith("LOG: FIELD MISMATCH: H.111/A1") and "naming convention" in err
    assert "missing: gone" in err and "extra" not in err


def test_export_hunt_skips_the_field_check_without_sample_rows(monkeypatch, fake_export_deps, capsys):
    _set_hunt_artifacts(monkeypatch, ["A1"])
    _set_samples(monkeypatch, {"A1": []})

    export_module.export_hunt({}, "fake-es", "H.111", MAPPINGS)

    assert len(fake_export_deps["bulk"]) == 1
    assert "missing" not in capsys.readouterr().err


def test_export_hunt_goes_on_when_sample_rows_cannot_be_read(monkeypatch, fake_export_deps, capsys):
    _set_hunt_artifacts(monkeypatch, ["A1"])
    _set_samples(monkeypatch, {})  # KeyError

    export_module.export_hunt({}, "fake-es", "H.111", MAPPINGS)

    assert len(fake_export_deps["bulk"]) == 1
    assert "could not check the fields of H.111/A1" in capsys.readouterr().err


def test_export_hunt_raises_when_no_artifact_is_mapped(monkeypatch, fake_export_deps):
    _set_hunt_artifacts(monkeypatch, ["Unmapped.Thing"])

    with pytest.raises(SystemExit, match="no mapping file"):
        export_module.export_hunt({}, "fake-es", "H.111", MAPPINGS)
    assert fake_export_deps["bulk"] == []


def test_export_hunt_raises_for_unfinished_hunt(monkeypatch):
    monkeypatch.setattr(
        export_module, "get_hunt_status", lambda config, hunt_id: {"State": "RUNNING"},
    )
    monkeypatch.setattr(export_module, "is_hunt_finished", lambda status: False)

    with pytest.raises(SystemExit):
        export_module.export_hunt({}, "fake-es", "H.111", MAPPINGS)


def test_export_hunt_raises_for_missing_hunt(monkeypatch):
    monkeypatch.setattr(export_module, "get_hunt_status", lambda config, hunt_id: None)

    with pytest.raises(SystemExit):
        export_module.export_hunt({}, "fake-es", "H.111", MAPPINGS)


def test_export_hunt_raises_systemexit_when_template_cannot_be_created(monkeypatch, fake_export_deps):
    _set_hunt_artifacts(monkeypatch, ["A1"])

    def failing_template(es, artifact, mapping):
        raise ConnectionError("es unreachable")

    monkeypatch.setattr(export_module, "ensure_index_template", failing_template)

    with pytest.raises(SystemExit, match="index template"):
        export_module.export_hunt({}, "fake-es", "H.111", MAPPINGS)


def test_export_hunt_raises_systemexit_when_indexing_fails(monkeypatch, fake_export_deps):
    _set_hunt_artifacts(monkeypatch, ["A1"])

    def fails_midway(es, actions, chunk_size, on_chunk=None, workers=1):
        next(iter(actions))
        raise ConnectionError("es unreachable")

    monkeypatch.setattr(export_module, "stream_index", fails_midway)

    with pytest.raises(SystemExit, match="A1 after 1 rows: es unreachable"):
        export_module.export_hunt({}, "fake-es", "H.111", MAPPINGS)


def test_export_hunt_passes_settings_to_fetch_and_index(monkeypatch, fake_export_deps):
    _set_hunt_artifacts(monkeypatch, ["A1"])
    seen = {}
    monkeypatch.setattr(export_module, "get_hunt_results",
                        lambda config, hunt_id, artifact, timeout, on_batch=None:
                        seen.update(timeout=timeout) or iter([]))

    def fake_stream_index(es, actions, chunk_size, on_chunk=None, workers=1):
        seen["chunk_size"] = chunk_size
        seen["workers"] = workers
        list(actions)
        return BulkResult()
    monkeypatch.setattr(export_module, "stream_index", fake_stream_index)

    settings = export_module.ExportSettings(chunk_size=42, velo_timeout=99, es_workers=3)
    export_module.export_hunt({}, "fake-es", "H.111", MAPPINGS, settings)

    assert seen == {"timeout": 99, "chunk_size": 42, "workers": 3}


def _record_exports(monkeypatch):
    exported = []
    monkeypatch.setattr(export_module, "export_hunt",
                        lambda velo_config, es, hunt_id, mappings, settings, **kwargs: exported.append(hunt_id))
    return exported


def test_poll_once_continues_after_one_hunt_fails_and_does_not_mark_it_exported(monkeypatch, tmp_path):
    state_path = str(tmp_path / "state.json")

    monkeypatch.setattr(
        export_module, "get_all_hunts",
        lambda config: [
            {"HuntId": "H.BAD", "State": "STOPPED", "hunt_description": "export_bad", "Artifacts": ["A1"]},
            {"HuntId": "H.GOOD", "State": "STOPPED", "hunt_description": "export_good", "Artifacts": ["A1"]},
        ],
    )

    def fake_export_hunt(velo_config, es, hunt_id, mappings, settings, **kwargs):
        if hunt_id == "H.BAD":
            raise RuntimeError("boom")

    monkeypatch.setattr(export_module, "export_hunt", fake_export_hunt)

    result_state = export_module.poll_once({}, "fake-es", {"exported_hunts": []}, state_path, MAPPINGS)

    assert "H.GOOD" in result_state["exported_hunts"]
    assert "H.BAD" not in result_state["exported_hunts"]


def test_poll_once_only_exports_hunts_matching_prefix(monkeypatch, tmp_path):
    state_path = str(tmp_path / "state.json")

    monkeypatch.setattr(
        export_module, "get_all_hunts",
        lambda config: [
            {"HuntId": "H.MATCH", "State": "STOPPED", "hunt_description": "export_pslist", "Artifacts": ["A1"]},
            {"HuntId": "H.OTHER", "State": "STOPPED", "hunt_description": "adhoc pslist", "Artifacts": ["A1"]},
            {"HuntId": "H.NODESC", "State": "STOPPED", "Artifacts": ["A1"]},
        ],
    )
    exported = _record_exports(monkeypatch)

    result_state = export_module.poll_once({}, "fake-es", {"exported_hunts": []}, state_path, MAPPINGS)

    assert exported == ["H.MATCH"]
    assert result_state["exported_hunts"] == ["H.MATCH"]


def test_poll_once_uses_custom_prefix(monkeypatch, tmp_path):
    state_path = str(tmp_path / "state.json")

    monkeypatch.setattr(
        export_module, "get_all_hunts",
        lambda config: [
            {"HuntId": "H.A", "State": "STOPPED", "hunt_description": "export_pslist", "Artifacts": ["A1"]},
            {"HuntId": "H.B", "State": "STOPPED", "hunt_description": "so_pslist", "Artifacts": ["A1"]},
        ],
    )
    exported = _record_exports(monkeypatch)

    export_module.poll_once({}, "fake-es", {"exported_hunts": []}, state_path, MAPPINGS, hunt_prefix="so_")

    assert exported == ["H.B"]


def test_poll_once_ignores_prefixed_hunt_without_mapped_artifact(monkeypatch, tmp_path, capsys):
    state_path = str(tmp_path / "state.json")

    monkeypatch.setattr(
        export_module, "get_all_hunts",
        lambda config: [
            {"HuntId": "H.NOMAP", "State": "STOPPED", "hunt_description": "export_x", "Artifacts": ["Unmapped.Thing"]},
            {"HuntId": "H.PART", "State": "STOPPED", "hunt_description": "export_y",
             "Artifacts": ["Unmapped.Thing", "A2"]},
        ],
    )
    exported = _record_exports(monkeypatch)

    result_state = export_module.poll_once({}, "fake-es", {"exported_hunts": []}, state_path, MAPPINGS)

    assert exported == ["H.PART"]
    assert "H.NOMAP" not in result_state["exported_hunts"]
    assert "H.NOMAP" in capsys.readouterr().err


def test_poll_once_logs_unmapped_hunt_only_once_across_polls(monkeypatch, tmp_path, capsys):
    state_path = str(tmp_path / "state.json")
    monkeypatch.setattr(
        export_module, "get_all_hunts",
        lambda config: [
            {"HuntId": "H.NOMAP", "State": "STOPPED", "hunt_description": "export_x", "Artifacts": ["Unmapped.Thing"]},
        ],
    )
    _record_exports(monkeypatch)
    reported = set()

    state = {"exported_hunts": []}
    state = export_module.poll_once({}, "fake-es", state, state_path, MAPPINGS, reported_unmapped=reported)
    state = export_module.poll_once({}, "fake-es", state, state_path, MAPPINGS, reported_unmapped=reported)

    assert capsys.readouterr().err.count("H.NOMAP") == 1


def test_poll_once_picks_up_hunt_once_its_mapping_is_added(monkeypatch, tmp_path):
    state_path = str(tmp_path / "state.json")
    monkeypatch.setattr(
        export_module, "get_all_hunts",
        lambda config: [
            {"HuntId": "H.LATER", "State": "STOPPED", "hunt_description": "export_x", "Artifacts": ["New.Thing"]},
        ],
    )
    exported = _record_exports(monkeypatch)

    state = export_module.poll_once({}, "fake-es", {"exported_hunts": []}, state_path, MAPPINGS)
    assert exported == []

    with_new = dict(MAPPINGS, **{"New.Thing": {"x": {"target": "x", "type": "keyword"}}})
    state = export_module.poll_once({}, "fake-es", state, state_path, with_new)
    assert exported == ["H.LATER"]


def test_reload_mappings_keeps_previous_set_when_reload_fails(tmp_path, capsys):
    (tmp_path / "A.B.yaml").write_text("artifact: A.B\nfields:\n  X: {target: x, type: nope}\n")

    assert export_module.reload_mappings(str(tmp_path), MAPPINGS) is MAPPINGS
    assert "reload failed" in capsys.readouterr().err


def test_reload_mappings_keeps_previous_set_when_a_file_is_not_utf8(tmp_path, capsys):
    (tmp_path / "A.B.yaml").write_bytes(b"artifact: A.B  # caf\xe9\n")

    assert export_module.reload_mappings(str(tmp_path), MAPPINGS) is MAPPINGS
    assert "A.B.yaml: cannot read" in capsys.readouterr().err


def test_reload_mappings_returns_new_set(tmp_path):
    (tmp_path / "A.B.yaml").write_text("artifact: A.B\nfields:\n  X: {target: x, type: keyword}\n")

    assert list(export_module.reload_mappings(str(tmp_path), MAPPINGS)) == ["A.B"]


def test_export_hunt_does_not_log_already_present_docs_as_errors(monkeypatch, fake_export_deps, capsys):
    _set_hunt_artifacts(monkeypatch, ["A1"])
    conflict = {"create": {"_id": "a", "status": 409,
                           "error": {"type": "version_conflict_engine_exception"}}}
    real = {"create": {"_id": "b", "status": 400,
                       "error": {"type": "document_parsing_exception"}}}
    monkeypatch.setattr(export_module, "stream_index",
                        lambda es, actions, chunk_size, on_chunk=None, workers=1:
                        _consume(actions, _result(3, [conflict, real])))

    with pytest.raises(export_module.ExportVerificationError, match="1 rows rejected"):
        export_module.export_hunt({}, "fake-es", "H.111", MAPPINGS)

    out, err = capsys.readouterr()
    assert "3 new rows, 1 already present" in out
    assert err.count("index error") == 1
    assert "document_parsing_exception" in err


CONFLICT = {"create": {"_id": "a", "status": 409}}


def _result(success, failures=()):
    result = BulkResult(success=success)
    for item in failures:
        result.add_failure(item)
    return result


def _consume(actions, result):
    list(actions)
    return result


def _set_rows(monkeypatch, rows, bulk_result):
    monkeypatch.setattr(export_module, "get_hunt_results", lambda *a, **k: iter(rows))
    monkeypatch.setattr(export_module, "stream_index",
                        lambda es, actions, chunk_size, on_chunk=None, workers=1: _consume(actions, bulk_result))


def test_export_hunt_fails_when_documents_are_missing(monkeypatch, fake_export_deps):
    _set_hunt_artifacts(monkeypatch, ["A1"])
    _set_rows(monkeypatch, [{"x": 1}, {"x": 2}], _result(2))

    with pytest.raises(export_module.ExportVerificationError, match="expected 2 .* found 1"):
        export_module.export_hunt({}, "fake-es", "H.111", MAPPINGS)


def test_identical_rows_are_all_expected(monkeypatch, fake_export_deps, capsys):
    _set_hunt_artifacts(monkeypatch, ["A1"])
    _set_rows(monkeypatch, [{"x": 1}, {"x": 1}], _result(2))
    fake_export_deps["count"] = 2

    export_module.export_hunt({}, "fake-es", "H.111", MAPPINGS)

    assert "verified 2 documents" in capsys.readouterr().out


def test_identical_rows_missing_a_document_fail(monkeypatch, fake_export_deps):
    _set_hunt_artifacts(monkeypatch, ["A1"])
    _set_rows(monkeypatch, [{"x": 1}, {"x": 1}], _result(2))
    fake_export_deps["count"] = 1

    with pytest.raises(export_module.ExportVerificationError, match="expected 2 .* found 1"):
        export_module.export_hunt({}, "fake-es", "H.111", MAPPINGS)


def test_preexisting_docs_without_hunt_id_only_warn(monkeypatch, fake_export_deps, capsys):
    _set_hunt_artifacts(monkeypatch, ["A1"])
    _set_rows(monkeypatch, [{"x": 1}], _result(0, [CONFLICT]))
    fake_export_deps["count"] = 0

    export_module.export_hunt({}, "fake-es", "H.111", MAPPINGS)

    assert "without velociraptor.hunt_id" in capsys.readouterr().err


def test_extra_documents_only_warn(monkeypatch, fake_export_deps, capsys):
    _set_hunt_artifacts(monkeypatch, ["A1"])
    fake_export_deps["count"] = 5

    export_module.export_hunt({}, "fake-es", "H.111", MAPPINGS)

    assert "duplicates" in capsys.readouterr().err


def test_empty_result_set_is_not_counted(monkeypatch, fake_export_deps):
    _set_hunt_artifacts(monkeypatch, ["A1"])
    _set_rows(monkeypatch, [], _result(0))

    def no_count(*a):
        raise AssertionError("data stream may not exist")
    monkeypatch.setattr(export_module, "count_hunt_docs", no_count)

    export_module.export_hunt({}, "fake-es", "H.111", MAPPINGS)


def test_one_artifact_failing_verification_does_not_block_the_next(monkeypatch, fake_export_deps):
    _set_hunt_artifacts(monkeypatch, ["A1", "A2"])
    fake_export_deps["count"] = 0

    with pytest.raises(export_module.ExportVerificationError, match="A1: .*A2: "):
        export_module.export_hunt({}, "fake-es", "H.111", MAPPINGS)
    assert [c[1] for c in fake_export_deps["bulk"]] == ["A1", "A2"]


def test_count_request_failure_is_not_a_verification_failure(monkeypatch, fake_export_deps):
    _set_hunt_artifacts(monkeypatch, ["A1"])

    def boom(*a):
        raise ConnectionError("down")
    monkeypatch.setattr(export_module, "count_hunt_docs", boom)

    with pytest.raises(SystemExit, match="could not verify") as info:
        export_module.export_hunt({}, "fake-es", "H.111", MAPPINGS)
    assert not isinstance(info.value, export_module.ExportVerificationError)


def _poll_failing(monkeypatch, tmp_path, exc, polls):
    monkeypatch.setattr(export_module, "get_all_hunts", lambda config: [
        {"HuntId": "H.1", "State": "STOPPED", "hunt_description": "export_x", "Artifacts": ["A1"]}])
    calls = []

    def fail(*a, **k):
        calls.append(1)
        raise exc
    monkeypatch.setattr(export_module, "export_hunt", fail)
    path = str(tmp_path / "state.json")
    for _ in range(polls):
        # Reload every poll: attempts must survive a restart.
        export_module.poll_once({}, "fake-es", export_module.load_state(path), path, MAPPINGS,
                                max_attempts=3)
    return calls, export_module.load_state(path), path


def test_poll_gives_up_after_max_verification_failures(monkeypatch, tmp_path, capsys):
    calls, state, _ = _poll_failing(
        monkeypatch, tmp_path, export_module.ExportVerificationError("A1: bad"), 5)

    assert len(calls) == 3
    assert state["exported_hunts"] == []
    entry = state["failed_hunts"]["H.1"]
    assert (entry["status"], entry["attempts"], entry["reason"]) == ("failed", 3, "A1: bad")
    assert "giving up" in capsys.readouterr().err


def test_poll_keeps_retrying_other_failures(monkeypatch, tmp_path):
    calls, state, _ = _poll_failing(monkeypatch, tmp_path, SystemExit("es down"), 5)

    assert len(calls) == 5
    assert "failed_hunts" not in state


def test_success_clears_earlier_failure(monkeypatch, tmp_path):
    _, state, path = _poll_failing(
        monkeypatch, tmp_path, export_module.ExportVerificationError("bad"), 2)
    assert state["failed_hunts"]["H.1"]["status"] == "retrying"

    _record_exports(monkeypatch)
    state = export_module.poll_once({}, "fake-es", state, path, MAPPINGS)

    assert state["exported_hunts"] == ["H.1"]
    assert state["failed_hunts"] == {}


def test_export_hunt_memory_stays_bounded_for_large_hunts(monkeypatch, fake_export_deps):
    import tracemalloc
    import es_index

    rows = 100_000
    pad = "x" * 500
    _set_hunt_artifacts(monkeypatch, ["A1"])
    # ~55 MB of distinct row data if anything materialized all rows.
    monkeypatch.setattr(export_module, "get_hunt_results",
                        lambda *a, **k: ({"x": i, "pad": pad + str(i)} for i in range(rows)))
    monkeypatch.setattr(export_module, "normalize_row_full",
                        lambda row, artifact, mapping, hunt_id, hosts, details: dict(row))

    def chunked_bulk(es, actions, chunk_size, **kwargs):
        chunk = []
        for action in actions:
            chunk.append(action)
            if len(chunk) == chunk_size:
                yield from ((True, {}) for _ in chunk)
                chunk = []
        yield from ((True, {}) for _ in chunk)

    monkeypatch.setattr(export_module, "stream_index",
                        lambda es, actions, chunk_size, on_chunk=None, workers=1: es_index.stream_index(
                            es, actions, chunk_size, bulk_fn=chunked_bulk, on_chunk=on_chunk, workers=workers))
    fake_export_deps["count"] = rows

    tracemalloc.start()
    try:
        export_module.export_hunt({}, "fake-es", "H.111", MAPPINGS)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()

    assert peak < 20 * 1024 * 1024, f"peak {peak / 1e6:.0f} MB"


def test_export_hunt_prints_each_fetched_batch_and_indexed_chunk(monkeypatch, fake_export_deps, capsys):
    _set_hunt_artifacts(monkeypatch, ["A1"])

    def fake_results(config, hunt_id, artifact, timeout, on_batch=None):
        for batch in ([{"x": 1}, {"x": 2}], [{"x": 3}]):
            on_batch(len(batch))
            yield from batch

    def fake_stream_index(es, actions, chunk_size, on_chunk=None, workers=1):
        list(actions)
        on_chunk(2, 2, 0, 0)
        on_chunk(1, 0, 1, 0)
        return BulkResult(success=2, conflicts=1)

    monkeypatch.setattr(export_module, "get_hunt_results", fake_results)
    monkeypatch.setattr(export_module, "stream_index", fake_stream_index)
    fake_export_deps["count"] = 3

    export_module.export_hunt({}, "fake-es", "H.111", MAPPINGS)

    out = capsys.readouterr().out
    assert "H.111/A1: fetched batch 1 (2 rows), 2 rows so far" in out

    assert "H.111/A1: fetched batch 2 (1 rows), 3 rows so far" in out
    assert "H.111/A1: indexed chunk 1 (2 rows: 2 new, 0 already present, 0 failed), 2 rows so far" in out
    assert "H.111/A1: indexed chunk 2 (1 rows: 0 new, 1 already present, 0 failed), 3 rows so far" in out

    # With a known total, the lines say how far along they are.
    monkeypatch.setattr(export_module, "hunt_row_counts", lambda config, hunt_id: {"A1": 3})
    export_module.export_hunt({}, "fake-es", "H.111", MAPPINGS)
    out = capsys.readouterr().out
    assert "H.111/A1: 3 rows to export" in out
    assert "H.111/A1: fetched batch 1 (2 rows), 2 of 3 rows so far" in out
    assert "2 of 3 rows so far (" in out and "indexed chunk 1" in out


class RecordingObserver(export_module.ExportObserver):
    def __init__(self):
        self.events = []

    def hunt_started(self, hunt_id, artifacts):
        self.events.append(("started", hunt_id, list(artifacts)))

    def artifact_progress(self, hunt_id, artifact, fetched, indexed, rate, total):
        self.events.append(("progress", hunt_id, artifact, fetched, indexed, total))

    def hunt_exported(self, hunt_id, description):
        self.events.append(("exported", hunt_id, description))

    def hunt_failed(self, hunt_id, description, reason, final):
        self.events.append(("failed", hunt_id, reason, final))

    def hunt_pending(self, hunt_id, description, reason):
        self.events.append(("pending", hunt_id, reason))


def test_export_hunt_reports_start_and_progress_to_observer(monkeypatch, fake_export_deps):
    _set_hunt_artifacts(monkeypatch, ["A1"])

    def fake_results(config, hunt_id, artifact, timeout, on_batch=None):
        on_batch(1)
        yield {"x": 1}

    def fake_stream_index(es, actions, chunk_size, on_chunk=None, workers=1):
        list(actions)
        on_chunk(1, 1, 0, 0)
        return BulkResult(success=1)

    monkeypatch.setattr(export_module, "get_hunt_results", fake_results)
    monkeypatch.setattr(export_module, "stream_index", fake_stream_index)
    monkeypatch.setattr(export_module, "hunt_row_counts", lambda config, hunt_id: {"A1": 1})
    observer = RecordingObserver()

    export_module.export_hunt({}, "fake-es", "H.111", MAPPINGS, observer=observer)

    assert observer.events == [
        ("started", "H.111", ["A1"]),
        ("progress", "H.111", "A1", 1, 0, 1),
        ("progress", "H.111", "A1", 1, 1, 1),
    ]


def test_export_runs_without_a_total_when_rows_cant_be_counted(monkeypatch, fake_export_deps, capsys):
    _set_hunt_artifacts(monkeypatch, ["A1"])

    def broken(config, hunt_id):
        raise RuntimeError("hunt_flows: PermissionDenied")

    monkeypatch.setattr(export_module, "hunt_row_counts", broken)
    export_module.export_hunt({}, "fake-es", "H.111", MAPPINGS)
    assert [call[1] for call in fake_export_deps["bulk"]] == ["A1"]  # exported anyway
    assert "could not count the rows of H.111" in capsys.readouterr().err


def test_export_hunt_returns_the_hunt_status(monkeypatch, fake_export_deps):
    _set_hunt_artifacts(monkeypatch, ["A1"])
    assert export_module.export_hunt({}, "fake-es", "H.111", MAPPINGS)["Artifacts"] == ["A1"]


def test_poll_once_reports_exported_failed_and_pending_hunts(monkeypatch, tmp_path):
    monkeypatch.setattr(export_module, "get_all_hunts", lambda config: [
        {"HuntId": "H.OK", "State": "STOPPED", "hunt_description": "export_ok", "Artifacts": ["A1"]},
        {"HuntId": "H.BAD", "State": "STOPPED", "hunt_description": "export_bad", "Artifacts": ["A1"]},
        {"HuntId": "H.RUN", "State": "RUNNING", "hunt_description": "export_run", "Artifacts": ["A1"]},
        {"HuntId": "H.NOMAP", "State": "STOPPED", "hunt_description": "export_nomap", "Artifacts": ["Other"]},
        {"HuntId": "H.SKIP", "State": "RUNNING", "hunt_description": "adhoc", "Artifacts": ["A1"]},
    ])

    def fake_export(velo_config, es, hunt_id, mappings, settings, **kwargs):
        if hunt_id == "H.BAD":
            raise export_module.ExportVerificationError("A1: bad")

    monkeypatch.setattr(export_module, "export_hunt", fake_export)
    observer = RecordingObserver()

    state = export_module.poll_once({}, "fake-es", {"exported_hunts": []}, str(tmp_path / "s.json"),
                                    MAPPINGS, max_attempts=1, observer=observer)

    assert observer.events == [
        ("exported", "H.OK", "export_ok"),
        ("failed", "H.BAD", "A1: bad", True),
        ("pending", "H.RUN", "not finished"),
        ("pending", "H.NOMAP", "no mapping"),
    ]
    assert state["exported_meta"]["H.OK"]["description"] == "export_ok"
    assert state["failed_hunts"]["H.BAD"]["description"] == "export_bad"


def test_poll_once_logs_a_summary(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(export_module, "get_all_hunts", lambda config: [
        {"HuntId": "H.OK", "State": "STOPPED", "hunt_description": "export_ok", "Artifacts": ["A1"]},
        {"HuntId": "H.RUN", "State": "RUNNING", "hunt_description": "export_run", "Artifacts": ["A1"]},
    ])
    _record_exports(monkeypatch)

    export_module.poll_once({}, "fake-es", {"exported_hunts": []}, str(tmp_path / "s.json"), MAPPINGS)

    assert "poll: 2 hunts on the server, 1 exported, 0 failed, 1 waiting" in capsys.readouterr().out


def test_export_and_record_marks_hunt_exported(monkeypatch, fake_export_deps, tmp_path):
    monkeypatch.setattr(export_module, "get_hunt_status", lambda config, hunt_id: {
        "State": "STOPPED", "Artifacts": ["A1"], "hunt_description": "adhoc"})
    path = str(tmp_path / "state.json")
    observer = RecordingObserver()

    export_module.export_and_record({}, "fake-es", path, "H.111", MAPPINGS, observer=observer)

    state = export_module.load_state(path)
    assert state["exported_hunts"] == ["H.111"]
    assert state["exported_meta"]["H.111"]["description"] == "adhoc"
    assert observer.events[-1] == ("exported", "H.111", "adhoc")


def test_export_and_record_does_not_record_a_failed_export(monkeypatch, fake_export_deps, tmp_path):
    _set_hunt_artifacts(monkeypatch, ["A1"])
    fake_export_deps["count"] = 0
    path = str(tmp_path / "state.json")

    with pytest.raises(export_module.ExportVerificationError):
        export_module.export_and_record({}, "fake-es", path, "H.111", MAPPINGS)
    assert export_module.load_state(path) == {"exported_hunts": []}


def test_export_hunt_stops_when_cancelled_between_rows(monkeypatch, fake_export_deps):
    _set_hunt_artifacts(monkeypatch, ["A1"])
    cancel = threading.Event()
    closed = []

    def rows(*args, **kwargs):
        try:
            yield {"x": 1}
            cancel.set()
            yield {"x": 2}
        finally:
            closed.append(True)

    monkeypatch.setattr(export_module, "get_hunt_results", rows)

    with pytest.raises(export_module.ExportCancelled):
        export_module.export_hunt({}, "fake-es", "H.111", MAPPINGS, cancel=cancel)
    assert closed == [True]  # the Velociraptor query was closed, not left streaming


def test_export_hunt_stops_after_a_chunk_when_cancelled(monkeypatch, fake_export_deps):
    _set_hunt_artifacts(monkeypatch, ["A1", "A2"])
    cancel = threading.Event()
    closed = []

    def rows(*args, **kwargs):
        try:
            yield {"x": 1}
            yield {"x": 2}
        finally:
            closed.append(True)

    monkeypatch.setattr(export_module, "get_hunt_results", rows)

    def stream(es, actions, chunk_size, on_chunk=None, workers=1):
        next(iter(actions))  # one chunk sent, the stream still has rows
        cancel.set()
        on_chunk(1, 1, 0, 0)
        return BulkResult(success=1)

    monkeypatch.setattr(export_module, "stream_index", stream)

    with pytest.raises(export_module.ExportCancelled):
        export_module.export_hunt({}, "fake-es", "H.111", MAPPINGS, cancel=cancel)
    assert fake_export_deps["templates"] == ["A1"]  # A2 never started
    assert closed == [True]  # the Velociraptor query was ended, not left streaming


def test_cancelled_poll_neither_exports_nor_records_failure(monkeypatch, tmp_path):
    cancel = threading.Event()
    monkeypatch.setattr(export_module, "get_all_hunts", lambda config: [
        {"HuntId": "H.1", "State": "STOPPED", "hunt_description": "export_1", "Artifacts": ["A1"]},
        {"HuntId": "H.2", "State": "STOPPED", "hunt_description": "export_2", "Artifacts": ["A1"]},
    ])
    calls = []

    def fake_export(velo_config, es, hunt_id, mappings, settings, **kwargs):
        calls.append(hunt_id)
        cancel.set()
        raise export_module.ExportCancelled("export cancelled")

    monkeypatch.setattr(export_module, "export_hunt", fake_export)
    path = str(tmp_path / "state.json")

    with pytest.raises(export_module.ExportCancelled):
        export_module.poll_once({}, "fake-es", {"exported_hunts": []}, path, MAPPINGS, cancel=cancel)
    assert calls == ["H.1"]
    assert export_module.load_state(path) == {"exported_hunts": []}


def test_poll_once_checks_cancel_before_each_hunt(monkeypatch, tmp_path):
    cancel = threading.Event()
    cancel.set()
    monkeypatch.setattr(export_module, "get_all_hunts", lambda config: [
        {"HuntId": "H.1", "State": "STOPPED", "hunt_description": "export_1", "Artifacts": ["A1"]}])
    exported = _record_exports(monkeypatch)

    with pytest.raises(export_module.ExportCancelled):
        export_module.poll_once({}, "fake-es", {"exported_hunts": []}, str(tmp_path / "s.json"),
                                MAPPINGS, cancel=cancel)
    assert exported == []


def test_poll_once_tells_the_observer_about_transient_failures(monkeypatch, tmp_path):
    monkeypatch.setattr(export_module, "get_all_hunts", lambda config: [
        {"HuntId": "H.1", "State": "STOPPED", "hunt_description": "export_1", "Artifacts": ["A1"]}])

    def fail(*args, **kwargs):
        raise SystemExit("es down")

    monkeypatch.setattr(export_module, "export_hunt", fail)
    observer = RecordingObserver()
    export_module.poll_once({}, "fake-es", {"exported_hunts": []}, str(tmp_path / "s.json"), MAPPINGS,
                            observer=observer)
    assert observer.events == [("failed", "H.1", "es down", False)]


SOURCE_MAPPINGS = {
    "A1": {"x": {"target": "a1.x", "type": "keyword"}},
    "Multi.Art/Second Source": {"x": {"target": "m.x", "type": "keyword"}},
    "Multi.Art/First Source": {"x": {"target": "m.x", "type": "keyword"}},
}


def test_mapped_artifacts_expands_an_artifact_to_its_mapped_sources():
    status = {"Artifacts": ["A1", "Multi.Art", "Other"]}

    assert export_module.mapped_artifacts(status, SOURCE_MAPPINGS) == [
        "A1", "Multi.Art/First Source", "Multi.Art/Second Source"]


def test_export_hunt_fetches_and_indexes_each_mapped_source_by_full_name(monkeypatch, fake_export_deps, capsys):
    _set_hunt_artifacts(monkeypatch, ["Multi.Art"])

    export_module.export_hunt({}, "fake-es", "H.111", SOURCE_MAPPINGS)

    assert [c[1] for c in fake_export_deps["bulk"]] == ["Multi.Art/First Source", "Multi.Art/Second Source"]
    assert fake_export_deps["bulk"][0][2] == [{"norm": {"x": "Multi.Art/First Source"},
                                              "mapping": SOURCE_MAPPINGS["Multi.Art/First Source"]}]
    assert "no mapping" not in capsys.readouterr().err


def test_poll_once_exports_a_hunt_whose_artifact_is_mapped_by_source(monkeypatch, tmp_path):
    monkeypatch.setattr(
        export_module, "get_all_hunts",
        lambda config: [{"HuntId": "H.SRC", "State": "STOPPED", "hunt_description": "export_s",
                         "Artifacts": ["Multi.Art"]}],
    )
    exported = _record_exports(monkeypatch)

    export_module.poll_once({}, "fake-es", {"exported_hunts": []}, str(tmp_path / "state.json"), SOURCE_MAPPINGS)

    assert exported == ["H.SRC"]


ALLOW_SENSITIVE = export_module.ExportSettings(allow_sensitive=True)


def test_export_hunt_warns_about_sensitive_data(monkeypatch, fake_export_deps, capsys):
    monkeypatch.setattr(export_module, "SENSITIVE", {"A2": "passwords"})
    _set_hunt_artifacts(monkeypatch, ["A1", "A2"])

    export_module.export_hunt({}, "fake-es", "H.111", MAPPINGS, ALLOW_SENSITIVE)

    assert [c[1] for c in fake_export_deps["bulk"]] == ["A1", "A2"]

    err = capsys.readouterr().err
    assert "H.111" in err and "A2" in err and "passwords" in err and "sensitive" in err
    assert "A1 (" not in err


def test_export_hunt_does_not_warn_without_sensitive_data(monkeypatch, fake_export_deps, capsys):
    monkeypatch.setattr(export_module, "SENSITIVE", {"Other": "passwords"})
    _set_hunt_artifacts(monkeypatch, ["A1", "A2"])

    export_module.export_hunt({}, "fake-es", "H.111", MAPPINGS)

    assert "sensitive" not in capsys.readouterr().err


def test_export_hunt_lines_go_to_the_hunt_log(tmp_path, monkeypatch):
    def status(_config, _hunt_id):
        velastic_log.log.warning("server slow")  # doesn't name the hunt
        return None
    monkeypatch.setattr(export_module, "get_hunt_status", status)
    velastic_log.setup_file_logging(str(tmp_path))
    with pytest.raises(SystemExit):
        export_module.export_hunt({}, None, "H.CTXA", {})
    assert "server slow" in (tmp_path / "hunts" / "H.CTXA.log").read_text()


def test_poll_once_lines_go_to_the_hunt_log(tmp_path, monkeypatch):
    def failing_export(*_args, **_kwargs):
        velastic_log.log.warning("index template rejected")  # doesn't name the hunt
        raise RuntimeError("boom")
    monkeypatch.setattr(export_module, "get_all_hunts", lambda _config: [{}])
    monkeypatch.setattr(export_module, "get_hunt_id", lambda _status: "H.CTXB")
    monkeypatch.setattr(export_module, "matches_hunt_prefix", lambda _status, _prefix: True)
    monkeypatch.setattr(export_module, "get_hunt_description", lambda _status: "export_x")
    monkeypatch.setattr(export_module, "is_hunt_finished", lambda _status: True)
    monkeypatch.setattr(export_module, "mapped_artifacts", lambda _status, _mappings, _skipped: ["A.B"])
    monkeypatch.setattr(export_module, "export_hunt", failing_export)
    velastic_log.setup_file_logging(str(tmp_path / "logs"))
    export_module.poll_once({}, None, {"exported_hunts": []}, str(tmp_path / "state.json"), {})
    text = (tmp_path / "logs" / "hunts" / "H.CTXB.log").read_text()
    assert "index template rejected" in text and "failed to export H.CTXB" in text
    assert "hunts on the server" not in text  # the poll summary is not about this hunt


def test_poll_once_logs_a_stopped_export_in_the_hunt_log(monkeypatch, tmp_path):
    monkeypatch.setattr(
        export_module, "get_all_hunts",
        lambda config: [{"HuntId": "H.STOP", "State": "STOPPED", "hunt_description": "export_x", "Artifacts": ["A1"]}])

    def cancelled(*args, **kwargs):
        raise export_module.ExportCancelled()

    monkeypatch.setattr(export_module, "export_hunt", cancelled)
    velastic_log.setup_file_logging(str(tmp_path / "logs"))
    try:
        with pytest.raises(export_module.ExportCancelled):
            export_module.poll_once({}, "fake-es", {"exported_hunts": []}, str(tmp_path / "state.json"), MAPPINGS)
    finally:
        velastic_log.remove_file_logging()
    assert "export of H.STOP stopped" in (tmp_path / "logs" / "hunts" / "H.STOP.log").read_text()


def test_missing_fields_are_recorded_in_the_state(monkeypatch, tmp_path):
    hunt = {"HuntId": "H.1", "State": "STOPPED", "hunt_description": "export_x", "Artifacts": ["A1"]}
    monkeypatch.setattr(export_module, "get_all_hunts", lambda config: [hunt])
    monkeypatch.setattr(export_module, "export_hunt", lambda *a, **k: {**hunt, "field_warning": "A1 is missing x"})
    watch, single = str(tmp_path / "watch.json"), str(tmp_path / "single.json")

    export_module.poll_once({}, "fake-es", {"exported_hunts": []}, watch, MAPPINGS)
    export_module.export_and_record({}, "fake-es", single, "H.1", MAPPINGS)

    for path in (watch, single):
        assert export_module.load_state(path)["exported_meta"]["H.1"]["field_warning"] == "A1 is missing x"


@pytest.mark.parametrize("statuses, expected", [((400, 400), "failed"), ((400, 503), "retrying")])
def test_only_invalid_rows_stop_the_retries_at_once(monkeypatch, fake_export_deps, tmp_path, statuses, expected):
    hunt = {"HuntId": "H.1", "State": "STOPPED", "hunt_description": "export_x", "Artifacts": ["A1"]}
    monkeypatch.setattr(export_module, "get_all_hunts", lambda config: [hunt])
    monkeypatch.setattr(export_module, "get_hunt_status", lambda config, hunt_id: hunt)

    def rejecting(es, actions, chunk_size, on_chunk=None, workers=1):
        list(actions)
        result = BulkResult()
        for status in statuses:
            result.add_failure({"create": {"status": status, "error": {"type": "e"}}})
        return result

    monkeypatch.setattr(export_module, "stream_index", rejecting)
    state = export_module.poll_once({}, "fake-es", {"exported_hunts": []}, str(tmp_path / "s.json"), MAPPINGS,
                                    max_attempts=3)
    assert state["failed_hunts"]["H.1"]["status"] == expected


def test_missing_optional_fields_are_not_reported(monkeypatch, fake_export_deps, capsys):
    _set_hunt_artifacts(monkeypatch, ["A1"])
    mappings = {"A1": {**MAPPINGS["A1"], "rare": {"target": "a1.rare", "type": "object", "optional": True}}}

    assert export_module.export_hunt({}, "fake-es", "H.111", mappings)["field_warning"] == ""
    assert "FIELD MISMATCH" not in capsys.readouterr().err

    # No mapped field at all is still a mismatch, naming only the required one.
    _set_samples(monkeypatch, {"A1": [{"renamed": 1}]})
    with pytest.raises(export_module.ExportVerificationError, match=r"\(missing: x\)"):
        export_module.export_hunt({}, "fake-es", "H.111", mappings)


# --- hunts with results that have no mapping ---------------------------------

def _status(*artifacts):
    return {"HuntId": "H.1", "State": "STOPPED", "hunt_description": "export_x", "Artifacts": list(artifacts)}


@pytest.mark.parametrize("artifacts, mapped, skipped, stats, expected", [
    (["A1", "New"], ["A1"], set(), ({"A1": 5, "New": 7}, set()), {"New": 7}),
    (["New"], [], {"New"}, ({"New": 7}, set()), {}),
    (["New"], [], set(), ({"New": 0}, set()), {}),           # no rows: nothing to lose
    (["New"], [], set(), ({}, set()), {}),
    (["New"], [], set(), ({}, {"New"}), {"New": None}),      # rows, but how many is unknown
    (["New", "A1"], ["A1"], set(), None, {"New": None}),     # the statistics can't be read
    (["M"], ["M/one"], set(), ({"M": 9, "M/one": 4, "M/two": 5}, set()), {"M/two": 5}),
    (["M"], ["M/one"], set(), None, {}),
    (["M"], [], {"M"}, ({"M": 5, "M/two": 5}, set()), {}),   # the whole artifact was skipped
])
def test_undecided_names(artifacts, mapped, skipped, stats, expected):
    mappings = {name: {} for name in mapped}
    assert export_module.undecided_names(_status(*artifacts), mappings, skipped, stats) == expected


class _Recorder(export_module.ExportObserver):
    def __init__(self):
        self.needed, self.pending = [], []

    def mapping_needed(self, missing):
        self.needed.append(missing)

    def hunt_pending(self, hunt_id, description, reason):
        self.pending.append((hunt_id, reason))


def _poll(monkeypatch, tmp_path, status, state=None, **kwargs):
    monkeypatch.setattr(export_module, "get_all_hunts", lambda config: [status])
    observer = _Recorder()
    state = export_module.poll_once({}, "fake-es", state or {"exported_hunts": []}, str(tmp_path / "state.json"),
                                    MAPPINGS, observer=observer, **kwargs)
    return state, observer


def test_a_partly_mapped_hunt_is_held_when_the_caller_asks(monkeypatch, tmp_path):
    exported = _record_exports(monkeypatch)
    state, observer = _poll(monkeypatch, tmp_path, _status("A1", "New"),
                            ask_unmapped=lambda hunt_id: ({"A1": 1, "New": 2}, set()))
    assert exported == [] and state == {"exported_hunts": []}
    assert observer.needed == [export_module.MissingMappings("H.1", "export_x", {"New": 2}, True)]
    assert observer.pending == [("H.1", "mapping needed")]


def test_a_partly_mapped_hunt_is_exported_when_nobody_asks(monkeypatch, tmp_path):
    exported = _record_exports(monkeypatch)
    _state, observer = _poll(monkeypatch, tmp_path, _status("A1", "New"))
    assert exported == ["H.1"] and observer.needed == []


def test_a_hunt_is_exported_once_the_rest_is_skipped(monkeypatch, tmp_path):
    from state import skip_mapping
    exported = _record_exports(monkeypatch)
    state = skip_mapping({"exported_hunts": []}, "H.1", ["New"], False)
    _poll(monkeypatch, tmp_path, _status("A1", "New"), state, ask_unmapped=lambda hunt_id: ({"New": 2}, set()))
    assert exported == ["H.1"]


@pytest.mark.parametrize("ask", [None, lambda hunt_id: ({"A1": 2}, set())])
def test_a_fully_skipped_hunt_is_passed_over_even_once_mapped(monkeypatch, tmp_path, capsys, ask):
    from state import skip_mapping
    exported = _record_exports(monkeypatch)
    state = skip_mapping({"exported_hunts": []}, "H.1", ["A1"], True)
    _state, observer = _poll(monkeypatch, tmp_path, _status("A1"), state, ask_unmapped=ask)
    assert exported == [] and observer.needed == [] and observer.pending == []
    assert "no mapping" not in capsys.readouterr().err


def test_export_hunt_leaves_skipped_names_out(monkeypatch, fake_export_deps, capsys):
    _set_hunt_artifacts(monkeypatch, ["A1", "A2"])
    export_module.export_hunt({}, "fake-es", "H.1", MAPPINGS, skipped={"A2"})
    assert [c[1] for c in fake_export_deps["bulk"]] == ["A1"]
    assert "skipping H.1/A2: skipped by the user" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="Undo skip"):
        export_module.export_hunt({}, "fake-es", "H.1", MAPPINGS, skipped={"A1", "A2"})


def test_export_and_record_asks_instead_of_exporting(monkeypatch, fake_export_deps, tmp_path):
    from state import load_state
    _set_hunt_artifacts(monkeypatch, ["A1", "New"])
    path, observer = str(tmp_path / "state.json"), _Recorder()
    export_module.export_and_record({}, "fake-es", path, "H.1", MAPPINGS, observer=observer,
                                    ask_unmapped=lambda hunt_id: ({"New": 2}, set()))
    assert observer.needed[0].rows == {"New": 2} and fake_export_deps["bulk"] == []
    assert load_state(path) == {"exported_hunts": []}


def test_export_and_record_only_new_ignores_an_exported_hunt(monkeypatch, tmp_path):
    from state import mark_exported, save_state
    path = str(tmp_path / "state.json")
    save_state(path, mark_exported({"exported_hunts": []}, "H.1"))
    exported = _record_exports(monkeypatch)
    export_module.export_and_record({}, "fake-es", path, "H.1", MAPPINGS, only_new=True)
    assert exported == []


def test_sensitive_results_are_left_out_unless_allowed(monkeypatch, fake_export_deps, capsys):
    monkeypatch.setattr(export_module, "SENSITIVE", {"A2": "passwords"})
    _set_hunt_artifacts(monkeypatch, ["A1", "A2"])
    export_module.export_hunt({}, "fake-es", "H.111", MAPPINGS)
    assert [c[1] for c in fake_export_deps["bulk"]] == ["A1"]
    assert fake_export_deps["templates"] == ["A1"]
    err = capsys.readouterr().err
    assert "A2 (passwords)" in err and "allow_sensitive" in err


def test_a_hunt_with_only_sensitive_results_is_not_exported(monkeypatch, fake_export_deps, tmp_path):
    monkeypatch.setattr(export_module, "SENSITIVE", {"A2": "passwords"})
    _set_hunt_artifacts(monkeypatch, ["A2"])
    path = str(tmp_path / "state.json")
    with pytest.raises(SystemExit, match="allow_sensitive"):
        export_module.export_and_record({}, "fake-es", path, "H.1", MAPPINGS)
    assert fake_export_deps["bulk"] == []
    assert export_module.load_state(path) == {"exported_hunts": []}


def test_poll_leaves_an_only_sensitive_hunt_waiting_until_allowed(monkeypatch, fake_export_deps, tmp_path, capsys):
    monkeypatch.setattr(export_module, "SENSITIVE", {"A2": "passwords"})
    _set_hunt_artifacts(monkeypatch, ["A2"])
    monkeypatch.setattr(export_module, "get_all_hunts", lambda config: [
        {"HuntId": "H.1", "State": "STOPPED", "hunt_description": "export_x", "Artifacts": ["A2"]}])
    path, reported, observer = str(tmp_path / "state.json"), set(), _Recorder()
    state = {"exported_hunts": []}
    for _ in range(2):
        state = export_module.poll_once({}, "fake-es", state, path, MAPPINGS, reported_unmapped=reported,
                                        observer=observer)
    assert state == {"exported_hunts": []}
    assert capsys.readouterr().err.count("allow_sensitive") == 1  # logged once, not on every poll
    state = export_module.poll_once({}, "fake-es", state, path, MAPPINGS, settings=ALLOW_SENSITIVE)
    assert state["exported_hunts"] == ["H.1"]


def _api_error(status):
    from elastic_transport import ApiResponseMeta, HttpHeaders, NodeConfig
    from elasticsearch import ApiError
    meta = ApiResponseMeta(status, "1.1", HttpHeaders(), 0.1, NodeConfig("https", "x", 9200))
    return ApiError("refused", meta, {})


class _RpcError(grpc.RpcError):
    def __init__(self, code):
        self._code = code

    def code(self):
        return self._code


def _fail_template(monkeypatch, calls, artifact, exc):
    def template(es, name, mapping):
        if name == artifact:
            raise exc
        calls["templates"].append(name)
    monkeypatch.setattr(export_module, "ensure_index_template", template)


@pytest.mark.parametrize("exc, counted", [
    (_api_error(400), True),           # e.g. a mapping Elasticsearch refuses
    (ValueError("bad row"), True),
    (_api_error(503), False),          # overloaded: retried without using up attempts
    (_api_error(429), False),
    (_RpcError(grpc.StatusCode.DEADLINE_EXCEEDED), False),
])
def test_one_artifact_failing_does_not_block_the_next(monkeypatch, fake_export_deps, capsys, exc, counted):
    _set_hunt_artifacts(monkeypatch, ["A1", "A2"])
    _fail_template(monkeypatch, fake_export_deps, "A1", exc)
    with pytest.raises(SystemExit, match="A1") as info:
        export_module.export_hunt({}, "fake-es", "H.111", MAPPINGS)
    assert [c[1] for c in fake_export_deps["bulk"]] == ["A2"]
    assert isinstance(info.value, export_module.ExportVerificationError) is counted
    assert not getattr(info.value, "permanent", False)
    assert "A1" in capsys.readouterr().err  # logged when it happens, before the next artifact


@pytest.mark.parametrize("exc", [
    elasticsearch.ConnectionError("down"), elasticsearch.ConnectionTimeout("slow"), ConnectionError("down"),
    _RpcError(grpc.StatusCode.UNAVAILABLE),
])
def test_an_unreachable_server_stops_the_hunt_without_using_up_an_attempt(monkeypatch, fake_export_deps, exc):
    _set_hunt_artifacts(monkeypatch, ["A1", "A2"])
    _fail_template(monkeypatch, fake_export_deps, "A1", exc)
    with pytest.raises(SystemExit) as info:
        export_module.export_hunt({}, "fake-es", "H.111", MAPPINGS)
    assert fake_export_deps["bulk"] == []
    assert not isinstance(info.value, export_module.ExportVerificationError)


def test_an_indexing_error_in_one_artifact_still_exports_the_next(monkeypatch, fake_export_deps):
    _set_hunt_artifacts(monkeypatch, ["A1", "A2"])
    good = export_module.stream_index

    def stream(es, actions, **kwargs):
        if actions.artifact == "A1":
            next(iter(actions))
            raise ValueError("cannot serialize")
        return good(es, actions, **kwargs)
    monkeypatch.setattr(export_module, "stream_index", stream)
    with pytest.raises(export_module.ExportVerificationError, match="A1 after 1 rows: cannot serialize"):
        export_module.export_hunt({}, "fake-es", "H.111", MAPPINGS)
    assert [c[1] for c in fake_export_deps["bulk"]] == ["A2"]


def test_export_hunt_adds_host_details_to_rows(monkeypatch, fake_export_deps):
    import normalize
    _set_hunt_artifacts(monkeypatch, ["A1"])
    monkeypatch.setattr(export_module, "normalize_row_full", normalize.normalize_row_full)
    monkeypatch.setattr(export_module, "get_hunt_results", lambda config, hunt_id, artifact, timeout, on_batch=None:
                        iter([{"x": "1", "ClientId": "C.1", "FlowId": "F.9"}]))

    export_module.export_hunt({}, "fake-es", "H.111", MAPPINGS)

    (doc,) = fake_export_deps["bulk"][0][2]
    assert doc["host"] == {"id": "C.1", "ip": "10.0.0.5"}
    assert doc["velociraptor"] == {"hunt_id": "H.111", "flow_id": "F.9"}


def test_export_hunt_indexes_nothing_when_host_details_cannot_be_read(monkeypatch, fake_export_deps):
    _set_hunt_artifacts(monkeypatch, ["A1"])

    def fail(config):
        raise RuntimeError("down")
    monkeypatch.setattr(export_module, "host_details", fail)

    # Not an ExportVerificationError: watch mode retries without using an attempt.
    with pytest.raises(SystemExit, match="IP and OS for H.111: down") as error:
        export_module.export_hunt({}, "fake-es", "H.111", MAPPINGS)
    assert not isinstance(error.value, export_module.ExportVerificationError)
    assert fake_export_deps["bulk"] == []


def test_export_hunt_goes_on_when_no_clients_are_listed(monkeypatch, fake_export_deps, capsys):
    _set_hunt_artifacts(monkeypatch, ["A1"])
    monkeypatch.setattr(export_module, "host_details", lambda config: {})
    export_module.export_hunt({}, "fake-es", "H.111", MAPPINGS)
    assert len(fake_export_deps["bulk"]) == 1
    assert "without the hosts' IP and OS" in capsys.readouterr().err


# ---- auto-stop -----------------------------------------------------------------

def _poll_running(monkeypatch, tmp_path, progress=(3, 0, 1), stop=None, auto_stop=True, **changes):
    """One poll of the running hunt H.RUN and the stopped H.OK.
    `progress`: what hunt_progress() returns, or an exception it raises."""
    running = {"hunt_id": "H.RUN", "state": "RUNNING", "hunt_description": "export_run", "artifacts": ["A1"],
               "start_time": (time.time() - 120) * 1_000_000, **changes}
    done = {"hunt_id": "H.OK", "state": "STOPPED", "hunt_description": "export_ok", "artifacts": ["A1"]}
    monkeypatch.setattr(export_module, "get_all_hunts", lambda config: [running, done])
    stopped = []

    def fake_progress(config, status):
        if isinstance(progress, Exception):
            raise progress
        return progress

    def fake_stop(config, hunt_id):
        if stop:
            raise stop
        stopped.append(hunt_id)
        return {**running, "state": "STOPPED"}

    monkeypatch.setattr(export_module, "hunt_progress", fake_progress)
    monkeypatch.setattr(export_module, "stop_hunt", fake_stop)
    exported = _record_exports(monkeypatch)
    observer = RecordingObserver()
    export_module.poll_once({}, "fake-es", {"exported_hunts": []}, str(tmp_path / "s.json"), MAPPINGS,
                            settings=export_module.ExportSettings(auto_stop=auto_stop), observer=observer)
    return stopped, exported, observer.events


def test_poll_once_stops_an_answered_hunt_and_exports_it_at_once(monkeypatch, tmp_path, capsys):
    stopped, exported, _events = _poll_running(monkeypatch, tmp_path)
    assert stopped == ["H.RUN"] and exported == ["H.RUN", "H.OK"]
    assert "H.RUN stopped: 3 clients answered, 1 offline skipped" in capsys.readouterr().out


@pytest.mark.parametrize("case", [
    {"progress": (3, 1, 0)},                                # an online client hasn't answered
    {"progress": (0, 0, 0)},                                # nobody has
    {"auto_stop": False},
    {"state": "PAUSED"},
    {"start_time": time.time() * 1_000_000 + 60_000_000},   # too young
    {"start_time": 0},                                      # unknown age
])
def test_poll_once_leaves_other_hunts_running(monkeypatch, tmp_path, case):
    stopped, exported, events = _poll_running(monkeypatch, tmp_path, **case)
    assert stopped == [] and exported == ["H.OK"]
    assert ("pending", "H.RUN", "not finished") in events


def test_poll_once_never_stops_a_hunt_without_the_prefix(monkeypatch, tmp_path):
    stopped, exported, events = _poll_running(monkeypatch, tmp_path, hunt_description="adhoc")
    assert stopped == [] and exported == ["H.OK"]
    assert all(event[1] != "H.RUN" for event in events)


@pytest.mark.parametrize("case", [{"progress": RuntimeError("no answer")}, {"stop": RuntimeError("no answer")}])
def test_a_failed_auto_stop_is_logged_and_the_poll_goes_on(monkeypatch, tmp_path, capsys, case):
    stopped, exported, events = _poll_running(monkeypatch, tmp_path, **case)
    assert stopped == [] and exported == ["H.OK"]
    assert ("pending", "H.RUN", "not finished") in events
    assert "H.RUN could not be stopped, will retry next poll: no answer" in capsys.readouterr().err

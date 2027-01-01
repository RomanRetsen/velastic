# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
import threading
import time

import pytest

import es_index
from es_index import (
    normalized_artifact_name,
    index_name_for_artifact,
    doc_id_for_row,
    ActionStream,
    BulkResult,
    stream_index,
    ensure_index_template,
    ensure_added_fields,
    count_hunt_docs,
    event_dataset,
    make_es_client,
)


class FakeIndices:
    def __init__(self):
        self.calls = []

    def put_index_template(self, **kwargs):
        self.calls.append(kwargs)


class FakeES:
    def __init__(self):
        self.indices = FakeIndices()


def test_ensure_index_template_puts_typed_template_for_artifact_index():
    es = FakeES()
    mapping = {"Pid": {"target": "process.pid", "type": "long"}}

    ensure_index_template(es, "Windows.System.Pslist", mapping)

    call = es.indices.calls[0]
    assert call["name"] == "logs-velociraptor.windows_system_pslist-default"
    assert call["index_patterns"] == ["logs-velociraptor.windows_system_pslist-default"]
    assert call["data_stream"] == {}
    assert call["priority"] > 100  # beats Elasticsearch's built-in logs-*-* template
    props = call["template"]["mappings"]["properties"]
    assert props["process"]["properties"]["pid"] == {"type": "long"}
    assert props["@timestamp"]["type"] == "date"


def test_normalized_artifact_name_lowercases_and_replaces_dots():
    assert normalized_artifact_name("Windows.System.Pslist") == "windows_system_pslist"


def test_index_name_for_artifact():
    assert index_name_for_artifact("Windows.System.Pslist") == "logs-velociraptor.windows_system_pslist-default"


def test_doc_id_is_deterministic_for_same_row():
    row = {"Pid": 4, "Name": "svchost.exe"}
    id1 = doc_id_for_row("H.111", "Windows.System.Pslist", row)
    id2 = doc_id_for_row("H.111", "Windows.System.Pslist", row)
    assert id1 == id2
    assert id1.startswith("H.111-windows_system_pslist-")


def test_doc_id_differs_for_different_rows():
    id1 = doc_id_for_row("H.111", "Windows.System.Pslist", {"Pid": 4})
    id2 = doc_id_for_row("H.111", "Windows.System.Pslist", {"Pid": 5})
    assert id1 != id2


def test_action_stream_builds_create_actions_lazily_and_counts_unique_ids():
    pulled = []

    def rows():
        for row in ({"Pid": 4}, {"Pid": 5}, {"Pid": 4}):
            pulled.append(row)
            yield row

    stream = ActionStream("H.111", "Windows.System.Pslist", rows(), lambda row: {"doc": row})
    actions = iter(stream)

    first = next(actions)
    assert len(pulled) == 1  # nothing is read ahead
    assert first["_op_type"] == "create"
    assert first["_index"] == "logs-velociraptor.windows_system_pslist-default"
    assert first["_id"] == doc_id_for_row("H.111", "Windows.System.Pslist", {"Pid": 4})
    assert first["_source"] == {"doc": {"Pid": 4}}

    rest = list(actions)
    assert rest[1]["_id"] == first["_id"] + "-2"  # the identical row is kept, numbered
    assert (stream.rows, stream.unique) == (3, 3)


def test_identical_rows_are_numbered_the_same_way_on_every_export():
    rows = [{"Line": "GET /"}, {"Line": "GET /a"}, {"Line": "GET /"}, {"Line": "GET /"}]

    def ids(order):
        stream = ActionStream("H.111", "Custom.IIS", [rows[i] for i in order], lambda row: row)
        return sorted(action["_id"] for action in stream)

    first = ids([0, 1, 2, 3])
    assert len(set(first)) == 4  # nothing collapses
    assert ids([3, 1, 0, 2]) == first  # identical rows are interchangeable: same IDs in any order
    base = doc_id_for_row("H.111", "Custom.IIS", {"Line": "GET /"})
    assert {base, base + "-2", base + "-3"} <= set(first)


CONFLICT = {"create": {"_id": "a", "status": 409, "error": {"type": "version_conflict_engine_exception"}}}
REJECTED = {"create": {"_id": "b", "status": 400, "error": {"type": "document_parsing_exception"}}}


def test_bulk_result_separates_already_present_docs_from_real_errors():
    result = BulkResult()
    result.add_failure(CONFLICT)
    result.add_failure(REJECTED)

    assert (result.conflicts, result.failed, result.samples) == (1, 1, [REJECTED])


def test_bulk_result_keeps_only_a_few_error_samples():
    result = BulkResult()
    for _ in range(1000):
        result.add_failure(REJECTED)

    assert result.failed == 1000
    assert len(result.samples) == 5


def test_stream_index_counts_results_and_retries_429s():
    captured = {}

    def fake_streaming_bulk(es, actions, **kwargs):
        captured.update(kwargs)
        for action in actions:
            if action == "conflict":
                yield False, CONFLICT
            elif action == "bad":
                yield False, REJECTED
            else:
                yield True, {"create": {"status": 201}}

    result = stream_index("es", iter(["ok", "ok", "conflict", "bad"]), chunk_size=7,
                          bulk_fn=fake_streaming_bulk)

    assert (result.success, result.conflicts, result.failed) == (2, 1, 1)
    assert captured["chunk_size"] == 7
    assert captured["raise_on_error"] is False
    assert captured["max_retries"] > 0  # 429s are retried with backoff


def test_event_dataset_matches_data_stream_dataset():
    assert event_dataset("Linux.Sys.Pslist") == "velociraptor.linux_sys_pslist"
    assert index_name_for_artifact("Linux.Sys.Pslist") == f"logs-{event_dataset('Linux.Sys.Pslist')}-default"


STREAM = "logs-velociraptor.a_b-default"
HAS_FIELD = {"mappings": {"properties": {"velociraptor": {"properties": {"hunt_id": {"type": "keyword"}}}}}}


class FakeVerifyES:
    def __init__(self, exists=True, mapping=None, failed=0):
        self.indices = self
        self.calls = []
        self._exists, self._mapping, self._failed = exists, mapping or {}, failed

    def exists(self, index):
        return self._exists

    def get_mapping(self, index):
        return self._mapping

    def put_mapping(self, **kwargs):
        self.calls.append(("put_mapping", kwargs))

    def refresh(self, index):
        self.calls.append(("refresh", index))

    def count(self, **kwargs):
        self.calls.append(("count", kwargs))
        return {"count": 7, "_shards": {"failed": self._failed}}


HAS_ALL = {"mappings": {"properties": {
    "host": {"properties": {"ip": {"type": "ip"},
                            "os": {"properties": {"type": {"type": "keyword"}, "name": {"type": "keyword"}}}}},
    "velociraptor": {"properties": {"hunt_id": {"type": "keyword"}, "flow_id": {"type": "keyword"}}},
}}}


def test_ensure_added_fields_adds_missing_ones_to_existing_stream():
    es = FakeVerifyES(mapping={"b1": HAS_ALL, "b2": HAS_FIELD})
    ensure_added_fields(es, "A.B", {})
    (_, kwargs), = es.calls
    assert kwargs["index"] == STREAM
    assert kwargs["properties"] == {
        "host": {"properties": {"ip": {"type": "ip"},
                                "os": {"properties": {"type": {"type": "keyword"}, "name": {"type": "keyword"}}}}},
        "velociraptor": {"properties": {"flow_id": {"type": "keyword"}}},
    }


def test_ensure_added_fields_leaves_a_mapped_field_alone():
    es = FakeVerifyES(mapping={"b1": HAS_FIELD})
    ensure_added_fields(es, "A.B", {"IP": {"target": "host.ip", "type": "keyword"}})
    (_, kwargs), = es.calls
    assert set(kwargs["properties"]["host"]["properties"]) == {"os"}


def test_ensure_added_fields_noop_when_present_or_stream_missing():
    for es in (FakeVerifyES(mapping={"b1": HAS_ALL}), FakeVerifyES(exists=False)):
        ensure_added_fields(es, "A.B", {})
        assert es.calls == []


def test_count_hunt_docs_refreshes_then_counts():
    es = FakeVerifyES()
    assert count_hunt_docs(es, "H.1", "A.B") == 7
    assert es.calls == [
        ("refresh", STREAM),
        ("count", {"index": STREAM, "query": {"term": {"velociraptor.hunt_id": "H.1"}}}),
    ]


def test_count_hunt_docs_rejects_partial_counts():
    with pytest.raises(RuntimeError, match="shard"):
        count_hunt_docs(FakeVerifyES(failed=1), "H.1", "A.B")


def test_stream_index_reports_each_chunk():
    def fake_streaming_bulk(es, actions, **kwargs):
        for action in actions:
            yield (True, {"create": {"status": 201}}) if action == "ok" else (False, CONFLICT)

    chunks = []
    result = stream_index("es", iter(["ok", "ok", "ok", "conflict", "ok"]), chunk_size=2,
                          bulk_fn=fake_streaming_bulk,
                          on_chunk=lambda rows, new, present, failed: chunks.append((rows, new, present, failed)))

    assert chunks == [(2, 2, 0, 0), (2, 1, 1, 0), (1, 1, 0, 0)]
    assert (result.success, result.conflicts, result.failed) == (4, 1, 0)


def test_make_es_client_without_cert_verification_warns_once_not_per_request(capsys):
    import warnings

    import urllib3

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("default")
        make_es_client("https://es.example:9200", "u", "p", verify_certs=False)
        warnings.warn("x", urllib3.exceptions.InsecureRequestWarning)
    assert not [w for w in caught
                if "insecure" in str(w.message).lower()
                or w.category is urllib3.exceptions.InsecureRequestWarning]
    assert "certificate verification is off" in capsys.readouterr().err


def test_the_cert_verification_warning_is_logged_once_per_url(capsys):
    for _ in range(3):  # the GUI's status check makes a client every 30 seconds
        make_es_client("https://once.example:9200", "u", "p", verify_certs=False)
    make_es_client("https://other.example:9200", "u", "p", verify_certs=False)
    err = capsys.readouterr().err
    assert err.count("certificate verification is off for https://once.example:9200") == 1
    assert err.count("certificate verification is off for https://other.example:9200") == 1


def test_make_es_client_max_retries_is_configurable(monkeypatch):
    import es_index

    seen = []
    monkeypatch.setattr(es_index, "Elasticsearch", lambda *a, **k: seen.append(k))
    make_es_client("https://es.example:9200", "u", "p")
    make_es_client("https://es.example:9200", "u", "p", max_retries=0)
    assert [k["max_retries"] for k in seen] == [5, 0]


def test_rollover_rolls_the_artifacts_data_stream():
    import es_index

    class Indices:
        def rollover(self, alias):
            self.alias = alias
            return {"new_index": ".ds-new"}

    es = type("ES", (), {"indices": Indices()})()
    assert es_index.rollover(es, "Windows.System.Pslist") == ".ds-new"
    assert es.indices.alias == "logs-velociraptor.windows_system_pslist-default"


def test_es_info_summarizes_the_cluster():
    import es_index

    es = type("ES", (), {"info": lambda self: {"cluster_name": "so", "version": {"number": "8.14.3"}}})()
    assert es_index.es_info(es) == "so 8.14.3"


def test_es_info_reports_a_rejected_login_as_such():
    import es_index

    class Rejected(es_index.AuthenticationException):
        def __init__(self):
            pass

        def __str__(self):
            return "AuthenticationException(401, 'security_exception')"

    class ES:
        def info(self):
            raise Rejected()

    with pytest.raises(es_index.LoginRejected) as info:
        es_index.es_info(ES())
    assert str(info.value).startswith(es_index.LOGIN_REJECTED) and "401" in str(info.value)


def test_es_info_with_a_timeout_makes_one_short_attempt():
    import es_index

    seen = {}

    class ES:
        def options(self, **kw):
            seen.update(kw)
            return self

        def info(self):
            return {"cluster_name": "so", "version": {"number": "8.14.3"}}

    assert es_index.es_info(ES(), timeout=10) == "so 8.14.3"
    assert seen == {"request_timeout": 10, "max_retries": 0, "retry_on_timeout": False}


def test_tls_warning_never_logs_url_credentials(capsys):
    import es_index
    es_index.make_es_client("https://user:secret@es:9200", "u", "p", verify_certs=False)
    err = capsys.readouterr().err
    assert "secret" not in err and "https://es:9200" in err


def test_a_source_gets_its_own_data_stream():
    from es_index import event_dataset, index_name_for_artifact, normalized_artifact_name
    name = "Windows.Forensics.SRUM/Network Usage"

    assert normalized_artifact_name(name) == "windows_forensics_srum_network_usage"
    assert event_dataset(name) == "velociraptor.windows_forensics_srum_network_usage"
    assert index_name_for_artifact(name) == "logs-velociraptor.windows_forensics_srum_network_usage-default"


def test_artifact_names_without_source_keep_their_stream_name():
    from es_index import normalized_artifact_name

    assert normalized_artifact_name("Exchange.Windows.NTFS.Timestomp") == "exchange_windows_ntfs_timestomp"
    assert normalized_artifact_name("Windows.System.Pslist") == "windows_system_pslist"


def test_stream_index_sends_chunks_in_parallel_and_reports_them_in_order():
    both_sending = threading.Barrier(2, timeout=5)  # breaks unless two chunks are in flight at once
    caller = threading.get_ident()
    chunks, callback_threads = [], set()

    def fake_streaming_bulk(es, actions, **kwargs):
        both_sending.wait()
        if actions[0] == 0:
            time.sleep(0.05)  # the first chunk finishes last
        for _ in actions:
            yield True, {"create": {"status": 201}}

    def on_chunk(rows, *counts):
        callback_threads.add(threading.get_ident())
        chunks.append(rows)

    result = stream_index("es", iter(range(5)), chunk_size=3, bulk_fn=fake_streaming_bulk,
                          on_chunk=on_chunk, workers=2)

    assert result.success == 5
    assert chunks == [3, 2]
    assert callback_threads == {caller}


def test_stream_index_never_reads_far_ahead_of_elasticsearch():
    read, sent = [0], [0]
    ahead = []

    def actions():
        for i in range(100):
            read[0] += 1
            ahead.append(read[0] - sent[0])
            yield i

    def fake_streaming_bulk(es, chunk, **kwargs):
        for _ in chunk:
            yield True, {"create": {"status": 201}}

    def on_chunk(rows, *counts):
        sent[0] += rows

    stream_index("es", actions(), chunk_size=5, bulk_fn=fake_streaming_bulk, on_chunk=on_chunk, workers=2)

    assert max(ahead) <= 5 * 3  # two chunks in flight plus the one being built


def test_stream_index_raises_a_worker_error_and_stops_reading():
    read = []

    def failing_bulk(es, chunk, **kwargs):
        raise ConnectionError("down")
        yield

    with pytest.raises(ConnectionError, match="down"):
        stream_index("es", (read.append(i) or i for i in range(1000)), chunk_size=5,
                     bulk_fn=failing_bulk, workers=2)
    assert len(read) <= 15


def test_bulk_result_merge_adds_counts_and_caps_samples():
    a, b = BulkResult(success=1, conflicts=2), BulkResult(success=10)
    for result in (a, b):
        for i in range(4):
            result.add_failure({"create": {"status": 400, "i": i}})
    a.merge(b)
    assert (a.success, a.conflicts, a.failed, len(a.samples)) == (11, 2, 8, 5)


def test_bulk_result_counts_rows_with_invalid_data():
    a, b = BulkResult(), BulkResult()
    a.add_failure({"create": {"status": 400}})
    b.add_failure({"create": {"status": 503}})
    b.add_failure({"create": {"status": 409}})
    a.merge(b)
    assert (a.failed, a.invalid, a.conflicts) == (2, 1, 1)


def test_server_down_and_may_pass():
    from elastic_transport import ApiResponseMeta, HttpHeaders, NodeConfig
    import elasticsearch

    def api_error(kind, status):
        meta = ApiResponseMeta(status, "1.1", HttpHeaders(), 0.1, NodeConfig("https", "x", 9200))
        return kind("m", meta, {})

    assert es_index.server_down(elasticsearch.ConnectionError("x"))
    assert es_index.server_down(elasticsearch.ConnectionTimeout("x"))
    assert es_index.server_down(api_error(elasticsearch.AuthenticationException, 401))
    assert not es_index.server_down(ValueError())
    assert [es_index.may_pass(api_error(elasticsearch.ApiError, s)) for s in (400, 403, 408, 429, 503)] == [
        False, True, True, True, True]


def test_the_backend_has_every_function_of_the_selected_module():
    import backend
    for name in backend.NAMES:
        assert getattr(backend, name) is getattr(es_index, name)

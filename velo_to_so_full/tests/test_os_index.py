# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
from unittest.mock import MagicMock

import opensearchpy
import pytest

import backend
import os_index
from bulk_index import LoginRejected, index_name_for_artifact

ARTIFACT = "Windows.System.Pslist"
INDEX = index_name_for_artifact(ARTIFACT)
MAPPING = {"Pid": {"target": "process.pid", "type": "long"}}


def test_it_has_every_backend_function():
    assert not [name for name in backend.NAMES if not hasattr(os_index, name)]


def test_template_and_fields_are_sent_as_a_body():
    es = MagicMock()
    es.indices.exists.return_value = True
    es.indices.get_mapping.return_value = {"b": {"mappings": {"properties": {}}}}
    os_index.ensure_index_template(es, ARTIFACT, MAPPING)
    os_index.ensure_added_fields(es, ARTIFACT, MAPPING)
    sent = es.indices.put_index_template.call_args.kwargs
    assert sent["name"] == INDEX and sent["body"]["data_stream"] == {}
    assert "velociraptor" in es.indices.put_mapping.call_args.kwargs["body"]["properties"]


def test_count_refreshes_and_refuses_a_partial_answer():
    es = MagicMock()
    es.count.return_value = {"count": 3, "_shards": {"failed": 0}}
    assert os_index.count_hunt_docs(es, "H.1", ARTIFACT) == 3
    es.indices.refresh.assert_called_once_with(index=INDEX)
    es.count.return_value = {"count": 1, "_shards": {"failed": 1}}
    with pytest.raises(RuntimeError):
        os_index.count_hunt_docs(es, "H.1", ARTIFACT)


def test_server_down_and_may_pass():
    down = (opensearchpy.ConnectionError("N/A", "x", Exception()),
            opensearchpy.ConnectionTimeout("TIMEOUT", "x", Exception()),
            opensearchpy.AuthenticationException(401, "x", {}))
    assert all(map(os_index.server_down, down))
    assert not any(map(os_index.may_pass, down))
    assert not os_index.server_down(opensearchpy.RequestError(400, "x", {}))
    assert [os_index.may_pass(opensearchpy.TransportError(s, "x", {})) for s in (400, 403, 429, 503)] == [
        False, True, True, True]


def test_the_quick_check_neither_waits_nor_retries(monkeypatch):
    made = []

    def connect(url, **options):
        made.append(options)
        return MagicMock(info=lambda: {"cluster_name": "w", "version": {"number": "3.6.0"}})

    client = os_index.make_es_client("https://h:9200", "u", "p", ca_certs="/ca.pem")
    monkeypatch.setattr(os_index, "OpenSearch", connect)
    assert os_index.es_info(client, timeout=10) == "w 3.6.0"
    assert (made[0]["timeout"], made[0]["max_retries"], made[0]["retry_on_timeout"]) == (10, 0, False)
    assert made[0]["ca_certs"] == "/ca.pem"


def test_a_rejected_login_is_named():
    es = MagicMock()
    es.info.side_effect = opensearchpy.AuthenticationException(401, "Unauthorized", {})
    with pytest.raises(LoginRejected, match="^login rejected"):
        os_index.es_info(es)

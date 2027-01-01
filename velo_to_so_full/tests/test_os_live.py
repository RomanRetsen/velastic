# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""Against a real OpenSearch, with made-up rows. Skipped unless
VOPEN_TEST_URL, VOPEN_TEST_PASSWORD and VOPEN_TEST_CA are set; only for a
throwaway server: it creates and deletes logs-velociraptor.* streams."""
import os
import secrets
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import opensearchpy
import pytest

import os_index
import product
from bulk_index import ActionStream, LoginRejected, index_name_for_artifact, template_body
from mappings import load_mappings
from normalize import normalize_row_full

URL = os.environ.get("VOPEN_TEST_URL")
pytestmark = pytest.mark.skipif(not URL, reason="no test indexer")
ARTIFACT = "Windows.System.Pslist"


def connect(password=None, ca=None, user="admin", **options):
    return os_index.make_es_client(URL, user, password or os.environ["VOPEN_TEST_PASSWORD"],
                                   ca_certs=ca or os.environ["VOPEN_TEST_CA"], **options)


@pytest.fixture(scope="module")
def mappings():
    return load_mappings(product.VOPEN.path("mappings"))


@pytest.fixture
def es():
    client = connect()
    client.indices.delete_data_stream(name=f"{index_name_for_artifact(ARTIFACT)}*")
    yield client
    client.indices.delete_data_stream(name=f"{index_name_for_artifact(ARTIFACT)}*")


def send(es, mappings, hunt_id, rows):
    mapping = mappings[ARTIFACT]
    os_index.ensure_index_template(es, ARTIFACT, mapping)
    os_index.ensure_added_fields(es, ARTIFACT, mapping)
    stream = ActionStream(hunt_id, ARTIFACT, rows,
                          lambda row: normalize_row_full(row, ARTIFACT, mapping, hunt_id, {}, {}))
    return os_index.stream_index(es, stream, chunk_size=500)


def test_every_mapping_is_accepted(mappings):
    es = connect()

    def refusal(item):
        name, mapping = item
        body = template_body(name, mapping)
        body["index_patterns"] = [f"vopen-check-{uuid.uuid4().hex}"]
        try:
            es.transport.perform_request("POST", "/_index_template/_simulate", body=body)
        except opensearchpy.TransportError as exc:
            return name, str(exc)[:200]

    with ThreadPoolExecutor(4) as pool:
        refused = [answer for answer in pool.map(refusal, mappings.items()) if answer]
    assert not refused


def test_export_reexport_count_and_rollover(es, mappings):
    rows = [{"Pid": n, "Name": "a.exe", "ClientId": "C.1", "Fqdn": "pc"} for n in range(1200)]
    rows.append(rows[0])  # an identical row is a document of its own
    first = send(es, mappings, "H.LIVE1", rows)
    assert (first.success, first.conflicts, first.failed) == (1201, 0, 0)
    again = send(es, mappings, "H.LIVE1", rows)
    assert (again.success, again.conflicts, again.failed) == (0, 1201, 0)
    assert os_index.count_hunt_docs(es, "H.LIVE1", ARTIFACT) == 1201
    assert os_index.rollover(es, ARTIFACT).endswith("-000002")


def test_bad_login_untrusted_ca_and_no_server(tmp_path):
    with pytest.raises(LoginRejected):
        os_index.es_info(connect(password="wrong"), timeout=10)
    import certifi
    with pytest.raises(opensearchpy.ConnectionError) as error:
        os_index.es_info(connect(ca=certifi.where()), timeout=10)
    assert os_index.server_down(error.value)


# The role USAGE.md tells the user to create.
ROLE = {
    "cluster_permissions": ["cluster:monitor/main", "indices:data/write/bulk", "indices:admin/index_template/put"],
    "index_permissions": [{
        "index_patterns": ["logs-velociraptor.*", ".ds-logs-velociraptor.*"],
        "allowed_actions": [
            "indices:data/write/*", "indices:data/read/search*", "indices:data/read/count*", "indices:admin/get",
            "indices:admin/exists", "indices:admin/mappings/get", "indices:admin/mapping/put",
            "indices:admin/mapping/auto_put", "indices:admin/auto_create", "indices:admin/create",
            "indices:admin/data_stream/create", "indices:admin/refresh*", "indices:admin/rollover",
            "indices:monitor/stats"],
    }],
}


def test_the_limited_user_can_export_but_not_delete(es, mappings):
    password = f"Aa1.{secrets.token_hex(12)}"
    for path, body in (("roles/vopen_writer", ROLE), ("internalusers/vopen", {"password": password}),
                       ("rolesmapping/vopen_writer", {"users": ["vopen"]})):
        es.transport.perform_request("PUT", f"/_plugins/_security/api/{path}", body=body)
    time.sleep(1)  # the new login reaches the security plugin's cache
    limited = connect(password=password, user="vopen")
    assert os_index.es_info(limited, timeout=10)
    assert send(limited, mappings, "H.LIVE2", [{"Pid": 1}, {"Pid": 2}]).success == 2
    assert send(limited, mappings, "H.LIVE2", [{"Pid": 1}, {"Pid": 2}]).conflicts == 2
    assert os_index.count_hunt_docs(limited, "H.LIVE2", ARTIFACT) == 2
    assert os_index.rollover(limited, ARTIFACT)
    with pytest.raises(opensearchpy.AuthorizationException):
        limited.indices.delete_data_stream(name=index_name_for_artifact(ARTIFACT))

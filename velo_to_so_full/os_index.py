# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""OpenSearch calls of the export, for vopen (the Wazuh indexer). The same
functions as es_index.py; backend.py picks one. Checked with Wazuh 5.0.0
(OpenSearch 3.6.0)."""
import opensearchpy
from opensearchpy import AuthenticationException, OpenSearch
from opensearchpy.helpers import streaming_bulk

import bulk_index
from bulk_index import (DEFAULT_CHUNK_SIZE, DEFAULT_ES_WORKERS, DEFAULT_REQUEST_TIMEOUT, LOGIN_REJECTED, LoginRejected,
                        counted, index_name_for_artifact, missing_properties, status_may_pass, template_body,
                        warn_unverified)
from mappings import field_properties

CONNECTIONS = 16  # the most bulk requests the Settings dialog allows at once


class IndexerClient(OpenSearch):
    """Remembers its options: opensearch-py can't change the retries of one
    request, so a quick check needs a client of its own."""

    def __init__(self, url: str, **options):
        super().__init__(url, **options)
        self._made_with = (url, options)

    def quick(self, timeout: float) -> OpenSearch:
        url, options = self._made_with
        return OpenSearch(url, **{**options, "timeout": timeout, "max_retries": 0, "retry_on_timeout": False})


def make_es_client(url: str, user: str, password: str, verify_certs: bool = True,
                   request_timeout: float = DEFAULT_REQUEST_TIMEOUT, max_retries: int = 5,
                   ca_certs: str | None = None) -> IndexerClient:
    if not verify_certs:
        warn_unverified(url)
    own_ca = {"ca_certs": ca_certs} if ca_certs and verify_certs else {}
    return IndexerClient(url, http_auth=(user, password), verify_certs=verify_certs, ssl_show_warn=False,
                         timeout=request_timeout, retry_on_timeout=True, max_retries=max_retries,
                         pool_maxsize=CONNECTIONS, **own_ca)


def ensure_index_template(es, artifact: str, mapping: dict) -> None:
    es.indices.put_index_template(name=index_name_for_artifact(artifact), body=template_body(artifact, mapping))


def ensure_added_fields(es, artifact: str, mapping: dict) -> None:
    index = index_name_for_artifact(artifact)
    if not es.indices.exists(index=index):
        return
    missing = missing_properties(es.indices.get_mapping(index=index), mapping)
    if missing:
        es.indices.put_mapping(index=index, body={"properties": field_properties(missing)})


def count_hunt_docs(es, hunt_id: str, artifact: str) -> int:
    index = index_name_for_artifact(artifact)
    # New documents aren't searchable, so not counted, until a refresh.
    es.indices.refresh(index=index)
    return counted(es.count(index=index, body={"query": {"term": {"velociraptor.hunt_id": hunt_id}}}))


def stream_index(es, actions, chunk_size: int = DEFAULT_CHUNK_SIZE, bulk_fn=streaming_bulk, on_chunk=None,
                 workers: int = DEFAULT_ES_WORKERS):
    return bulk_index.stream_index(es, actions, bulk_fn, chunk_size, on_chunk, workers)


def rollover(es, artifact: str) -> str:
    """Start a new backing index, so the current template applies from now on.
    Returns its name."""
    return es.indices.rollover(alias=index_name_for_artifact(artifact)).get("new_index", "")


def es_info(es, timeout: float | None = None) -> str:
    """'<cluster name> <version>', for connection tests. With `timeout`, one
    attempt of at most that many seconds (no retries)."""
    if timeout is not None:
        es = es.quick(timeout)
    try:
        info = es.info()
    except AuthenticationException as exc:
        raise LoginRejected(f"{LOGIN_REJECTED} (wrong user or password?): {exc}") from exc
    return f"{info['cluster_name']} {info['version']['number']}"


def server_down(exc: Exception) -> bool:
    """The server can't be reached (timeouts included) or rejects the login."""
    return isinstance(exc, (opensearchpy.ConnectionError, AuthenticationException))


def may_pass(exc: Exception) -> bool:
    return isinstance(exc, opensearchpy.TransportError) and status_may_pass(exc.status_code)

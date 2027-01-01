# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""Elasticsearch calls of the export, for VElastic. os_index.py has the same
functions for OpenSearch; backend.py picks one. Each artifact goes to its own
logs-velociraptor.<artifact>-default data stream, so it is matched by Elastic
rules that query logs-*."""
import elasticsearch
from elasticsearch import AuthenticationException, Elasticsearch
from elasticsearch.helpers import streaming_bulk

import bulk_index
from bulk_index import *  # noqa: F401,F403  (names, IDs, ActionStream...: callers import them from here)
from bulk_index import (DEFAULT_CHUNK_SIZE, DEFAULT_ES_WORKERS, DEFAULT_REQUEST_TIMEOUT, LOGIN_REJECTED, LoginRejected,
                        counted, index_name_for_artifact, missing_properties, status_may_pass, template_body,
                        warn_unverified)
from mappings import field_properties


def make_es_client(url: str, user: str, password: str, verify_certs: bool = True,
                   request_timeout: float = DEFAULT_REQUEST_TIMEOUT, max_retries: int = 5,
                   ca_certs: str | None = None) -> Elasticsearch:
    if not verify_certs:
        warn_unverified(url)
    own_ca = {"ca_certs": ca_certs} if ca_certs and verify_certs else {}
    # A timed-out or dropped bulk request is retried by the client itself,
    # so one slow chunk doesn't restart the whole artifact.
    return Elasticsearch(url, basic_auth=(user, password), verify_certs=verify_certs,
                         request_timeout=request_timeout, retry_on_timeout=True, max_retries=max_retries, **own_ca)


def ensure_index_template(es, artifact: str, mapping: dict) -> None:
    es.indices.put_index_template(name=index_name_for_artifact(artifact), **template_body(artifact, mapping))


def ensure_added_fields(es, artifact: str, mapping: dict) -> None:
    """Add velociraptor.hunt_id and the detail fields (host.ip, ...) to a data
    stream created before they existed: the template alone would not reach it
    until its next rollover."""
    index = index_name_for_artifact(artifact)
    if not es.indices.exists(index=index):
        return
    missing = missing_properties(es.indices.get_mapping(index=index), mapping)
    if missing:
        es.indices.put_mapping(index=index, properties=field_properties(missing))


def count_hunt_docs(es, hunt_id: str, artifact: str) -> int:
    index = index_name_for_artifact(artifact)
    # New documents aren't searchable, so not counted, until a refresh.
    es.indices.refresh(index=index)
    return counted(es.count(index=index, query={"term": {"velociraptor.hunt_id": hunt_id}}))


def stream_index(es, actions, chunk_size: int = DEFAULT_CHUNK_SIZE, bulk_fn=streaming_bulk, on_chunk=None,
                 workers: int = DEFAULT_ES_WORKERS):
    return bulk_index.stream_index(es, actions, bulk_fn, chunk_size, on_chunk, workers)


def rollover(es, artifact: str) -> str:
    """Roll the artifact's data stream over to a new backing index, so the
    current index template (e.g. a changed field type) applies from now on.
    Returns the new backing index name."""
    response = es.indices.rollover(alias=index_name_for_artifact(artifact))
    return response.get("new_index", "")


def es_info(es, timeout: float | None = None) -> str:
    """'<cluster name> <version>', for connection tests. With `timeout`, one
    attempt of at most that many seconds (no retries)."""
    if timeout is not None:
        es = es.options(request_timeout=timeout, max_retries=0, retry_on_timeout=False)
    try:
        info = es.info()
    except AuthenticationException as exc:
        raise LoginRejected(f"{LOGIN_REJECTED} (wrong user or password?): {exc}") from exc
    return f"{info['cluster_name']} {info['version']['number']}"


def server_down(exc: Exception) -> bool:
    """The server can't be reached or rejects the login."""
    return isinstance(exc, (elasticsearch.ConnectionError, elasticsearch.ConnectionTimeout, AuthenticationException))


def may_pass(exc: Exception) -> bool:
    return isinstance(exc, elasticsearch.ApiError) and status_may_pass(exc.status_code)

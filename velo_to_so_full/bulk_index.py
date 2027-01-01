# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""The part of the export that is the same for every server: data stream
names, document IDs, and sending rows in chunks. es_index.py and os_index.py
hold the calls of each server."""
import hashlib
import json
import re
import warnings
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from itertools import islice
from urllib.parse import urlsplit, urlunsplit

import urllib3

from mappings import detail_fields, template_dynamic_templates, template_properties
from velastic_log import log

# Must beat Elasticsearch's built-in logs-*-* template (priority 100).
TEMPLATE_PRIORITY = 500
DATA_STREAM_NAMESPACE = "default"

DEFAULT_REQUEST_TIMEOUT = 120
# Connection checks (status dots, before each job) give up quickly instead of
# using the long timeouts and retries an export needs.
CHECK_TIMEOUT = 10

LOGIN_REJECTED = "login rejected"


class LoginRejected(Exception):
    """The server answered 401: wrong user or password. Its text starts with
    LOGIN_REJECTED, so callers that only get the message can tell."""


DEFAULT_CHUNK_SIZE = 2000
# Bulk requests in flight at once. Measured 2026-12-22 with 30k real USN rows:
# 2 is much faster than 1, and 4 no faster than 2.
DEFAULT_ES_WORKERS = 2
# Rows rejected with 429 (server overloaded) are re-sent with backoff
# 2, 4, 8, ... capped at 60 s: up to ~4 minutes per chunk before giving up.
BULK_429_RETRIES = 8
BULK_INITIAL_BACKOFF = 2
BULK_MAX_BACKOFF = 60
BULK_MAX_CHUNK_BYTES = 10 * 1024 * 1024
ERROR_SAMPLES = 5


def normalized_artifact_name(artifact: str) -> str:
    """Windows.System.Pslist -> windows_system_pslist. A source's full name
    (Windows.Forensics.SRUM/Network Usage) becomes one name the same way: every
    character a data stream name can't hold, or that would split it, is a _."""
    return re.sub(r"[^a-z0-9_]", "_", artifact.lower())


def event_dataset(artifact: str) -> str:
    """ECS event.dataset; also the dataset part of the data stream name."""
    return f"velociraptor.{normalized_artifact_name(artifact)}"


def index_name_for_artifact(artifact: str) -> str:
    return f"logs-{event_dataset(artifact)}-{DATA_STREAM_NAMESPACE}"


def row_hash(row: dict) -> str:
    return hashlib.sha256(
        json.dumps(row, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()[:16]


def doc_id_for_row(hunt_id: str, artifact: str, row: dict) -> str:
    return f"{hunt_id}-{normalized_artifact_name(artifact)}-{row_hash(row)}"


def without_userinfo(url: str) -> str:
    """The URL without any user:password@ part, for log messages."""
    parts = urlsplit(url)
    host = parts.netloc.rpartition("@")[2]
    return urlunsplit(parts._replace(netloc=host))


_insecure_warned = set()  # URLs already warned about


def warn_unverified(url: str) -> None:
    """Say once per address that certificates aren't checked, instead of
    urllib3's warning on every request, which drowns the progress lines."""
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
    warnings.filterwarnings("ignore", message=".*verify_certs=False is insecure")
    shown = without_userinfo(url)
    if shown not in _insecure_warned:  # once: the GUI's status check makes a client every 30 seconds
        _insecure_warned.add(shown)
        log.warning(f"TLS certificate verification is off for {shown}")


def template_body(artifact: str, mapping: dict) -> dict:
    """The data stream template carrying the mapping's field types. It only
    applies when a backing index is created, so a type change takes effect at
    the data stream's next rollover."""
    return {
        "index_patterns": [index_name_for_artifact(artifact)],
        "data_stream": {},
        "priority": TEMPLATE_PRIORITY,
        "template": {"mappings": {
            "dynamic_templates": template_dynamic_templates(mapping),
            "properties": template_properties(mapping),
        }},
    }


def _has_property(props: dict, name: str) -> bool:
    for part in name.split("."):
        if part not in props:
            return False
        props = props[part].get("properties", {})
    return True


def missing_properties(mappings_by_index: dict, mapping: dict) -> dict:
    """{field: type} of velociraptor.hunt_id and the detail fields that some
    backing index lacks."""
    streams = [backing.get("mappings", {}).get("properties", {}) for backing in mappings_by_index.values()]
    wanted = {"velociraptor.hunt_id": "keyword", **detail_fields(mapping)}
    return {name: field_type for name, field_type in wanted.items()
            if not all(_has_property(props, name) for props in streams)}


def counted(response) -> int:
    failed = response["_shards"]["failed"]
    if failed:
        raise RuntimeError(f"count incomplete: {failed} shard(s) failed")
    return response["count"]


def status_may_pass(status) -> bool:
    """A status that says more about the server than the artifact: overloaded,
    timed out, no permission yet. opensearch-py uses the text 'N/A' for none."""
    return isinstance(status, int) and (status in (403, 408, 429) or status >= 500)


class ActionStream:
    """Turns result rows into bulk create actions lazily, one at a time.

    A row's _id is a hash of the whole row. Identical rows (e.g. two equal
    log lines) are numbered: the first keeps the plain _id, the next ones get
    -2, -3, ... Identical rows are interchangeable, so a re-export gives the
    same _ids whatever order they come in, and nothing collapses.

    Remembers each row hash (64 bits, not the row) to spot repeats, and keeps
    a count only for hashes seen more than once, so memory stays flat."""

    def __init__(self, hunt_id: str, artifact: str, rows, to_doc):
        self.hunt_id = hunt_id
        self.artifact = artifact
        self._rows = rows
        self._to_doc = to_doc
        self._hashes = set()
        self._repeats = {}  # row hash -> times seen, only for hashes seen twice or more
        self.rows = 0

    @property
    def unique(self) -> int:
        """How many distinct _ids were sent: every row has its own."""
        return self.rows

    def __iter__(self):
        index = index_name_for_artifact(self.artifact)
        prefix = f"{self.hunt_id}-{normalized_artifact_name(self.artifact)}-"
        for row in self._rows:
            digest = row_hash(row)
            key = int(digest, 16)
            self.rows += 1
            if key in self._hashes:
                self._repeats[key] = self._repeats.get(key, 1) + 1
                doc_id = f"{prefix}{digest}-{self._repeats[key]}"
            else:
                self._hashes.add(key)
                doc_id = prefix + digest
            yield {
                "_op_type": "create",
                "_index": index,
                "_id": doc_id,
                "_source": self._to_doc(row),
            }


@dataclass
class BulkResult:
    """Outcome counters of a streamed bulk import; only the first few
    failures are kept, as samples for the log."""
    success: int = 0
    conflicts: int = 0
    failed: int = 0
    invalid: int = 0  # those of `failed` whose data was refused (status 400): sending them again can't help
    samples: list = field(default_factory=list)

    def add_failure(self, item) -> None:
        # Data streams only accept create, so re-exported rows whose _id
        # already exists come back as 409 conflicts: already present.
        info = next(iter(item.values()), {}) if isinstance(item, dict) else {}
        if info.get("status") == 409:
            self.conflicts += 1
            return
        self.failed += 1
        if info.get("status") == 400:
            self.invalid += 1
        if len(self.samples) < ERROR_SAMPLES:
            self.samples.append(item)

    def merge(self, other: "BulkResult") -> None:
        self.success += other.success
        self.conflicts += other.conflicts
        self.failed += other.failed
        self.invalid += other.invalid
        self.samples = (self.samples + other.samples)[:ERROR_SAMPLES]


def _index_chunk(es, chunk: list, chunk_size: int, bulk_fn) -> BulkResult:
    """Send one chunk; a chunk over BULK_MAX_CHUNK_BYTES is split into smaller
    requests. 429 rejections are retried with backoff (only the rejected rows
    are re-sent); transport errors that outlast the client's own retries raise."""
    result = BulkResult()
    for ok, item in bulk_fn(
        es, chunk,
        chunk_size=chunk_size,
        max_chunk_bytes=BULK_MAX_CHUNK_BYTES,
        raise_on_error=False,
        max_retries=BULK_429_RETRIES,
        initial_backoff=BULK_INITIAL_BACKOFF,
        max_backoff=BULK_MAX_BACKOFF,
    ):
        if ok:
            result.success += 1
        else:
            result.add_failure(item)
    return result


def stream_index(es, actions, bulk_fn, chunk_size: int = DEFAULT_CHUNK_SIZE, on_chunk=None,
                 workers: int = DEFAULT_ES_WORKERS) -> BulkResult:
    """Send actions in chunks of chunk_size as they are produced, up to
    `workers` chunks at a time. Memory stays O(chunk_size * workers). Only the
    sending runs in threads: `actions` is read, and on_chunk(rows, new,
    present, failed) called after each chunk, in order, on the caller's thread.
    If anything raises, chunks already being sent finish first."""
    result = BulkResult()
    actions = iter(actions)
    in_flight = deque()  # (rows, future), oldest first

    def finish_oldest() -> None:
        rows, future = in_flight.popleft()
        chunk_result = future.result()
        result.merge(chunk_result)
        if on_chunk:
            on_chunk(rows, chunk_result.success, chunk_result.conflicts, chunk_result.failed)

    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="bulk") as pool:
        while chunk := list(islice(actions, chunk_size)):
            if len(in_flight) >= workers:
                finish_oldest()
            in_flight.append((len(chunk), pool.submit(_index_chunk, es, chunk, chunk_size, bulk_fn)))
        while in_flight:
            finish_oldest()
    return result

# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""Core of VElastic, shared by velastic_cli.py and velastic_gui.py: export
finished Velociraptor hunt results into Elasticsearch.
Only artifacts that have a mapping file in the mappings directory are
exported, and only the fields that mapping lists are indexed. Output goes to
the "velastic" logger (see velastic_log.py), never straight to the console."""
import os
import time
from dataclasses import dataclass

import elasticsearch
import grpc

from velociraptor import (
    get_hunt_status,
    get_hunt_id,
    get_hunt_description,
    matches_hunt_prefix,
    is_hunt_finished,
    is_hunt_running,
    hunt_progress,
    hunt_started,
    stop_hunt,
    get_hunt_artifacts,
    get_hunt_results,
    get_all_hunts,
    host_details,
    hunt_row_counts,
    sample_rows,
    DEFAULT_QUERY_TIMEOUT,
)
from mappings import MappingError, detail_fields, load_mappings, missing_fields
from sensitive import SENSITIVE, describe_sensitive, sensitive_mappings, warn_sensitive
from normalize import normalize_row_full
from es_index import (
    stream_index,
    ActionStream,
    count_hunt_docs,
    ensure_added_fields,
    ensure_index_template,
    DEFAULT_CHUNK_SIZE,
    DEFAULT_ES_WORKERS,
)
from state import (load_state, save_state, is_exported, is_failed, is_skipped, mark_exported, record_failure,
                   skipped_names)
from velastic_log import FIELD_MISMATCH, hunt_context, log, progress_log

DEFAULT_HUNT_PREFIX = "export_"
DEFAULT_MAX_ATTEMPTS = 3
DEFAULT_POLL_INTERVAL = 600
AUTO_STOP_MIN_AGE = 60  # seconds a hunt runs before it may be stopped, so clients can pick it up
FIELD_CHECK_ROWS = 20  # rows read per artifact to compare with its mapping
FIELD_ADVICE = "re-check the mapping: the artifact's field names (naming convention) may have changed"
DEFAULT_MAPPINGS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mappings")


@dataclass(frozen=True)
class ExportSettings:
    chunk_size: int = DEFAULT_CHUNK_SIZE
    velo_timeout: int = DEFAULT_QUERY_TIMEOUT
    es_workers: int = DEFAULT_ES_WORKERS
    allow_sensitive: bool = False  # export the mappings listed in sensitive.py too
    auto_stop: bool = False  # poll_once() stops hunts whose online clients have all answered


DEFAULT_SETTINGS = ExportSettings()


class ExportVerificationError(SystemExit):
    """The servers answered, but the hunt isn't completely in Elasticsearch:
    documents are missing, an artifact can't be exported, or the results don't
    match the mapping (see check_fields()). Uses up one of max_attempts.
    `permanent`: a retry would fail the same way, as only invalid rows were
    refused."""

    def __init__(self, message: str, permanent: bool = False):
        super().__init__(message)
        self.permanent = permanent


class ExportCancelled(Exception):
    """The caller asked the export to stop (the GUI's Stop button). The hunt
    is neither marked exported nor counted as a failure; exporting it again
    later is safe because document _ids are deterministic."""


def _server_down(exc: Exception) -> bool:
    """True if a server can't be reached or rejects the login: the hunt's other
    artifacts would fail the same way."""
    if isinstance(exc, grpc.RpcError):
        return exc.code() in (grpc.StatusCode.UNAVAILABLE, grpc.StatusCode.UNAUTHENTICATED)
    return isinstance(exc, (ConnectionError, elasticsearch.ConnectionError, elasticsearch.ConnectionTimeout,
                            elasticsearch.AuthenticationException))


def _may_pass(exc: Exception) -> bool:
    """True for an error that says more about the server than the artifact
    (overloaded, timed out, no permission yet): it uses up no attempt."""
    if isinstance(exc, elasticsearch.ApiError):
        return exc.status_code in (403, 408, 429) or exc.status_code >= 500
    return isinstance(exc, grpc.RpcError)


def check_cancel(cancel) -> None:
    if cancel is not None and cancel.is_set():
        raise ExportCancelled("export cancelled")


def _cancellable(rows, cancel):
    """Pass rows through, stopping as soon as `cancel` is set. The source is
    closed either way, which ends its Velociraptor query."""
    try:
        for row in rows:
            check_cancel(cancel)
            yield row
    finally:
        close = getattr(rows, "close", None)
        if close is not None:
            close()


@dataclass(frozen=True)
class MissingMappings:
    """A finished hunt held back until each of `rows` is mapped or skipped."""
    hunt_id: str
    description: str
    rows: dict         # {mapping name: rows it has, or None if unknown}
    exportable: bool   # True if the hunt also has mapped results
    exported: bool = False  # exported before; the user asked for it again


class ExportObserver:
    """Structured events for a front-end; every method here does nothing. The
    GUI subclasses it to drive its hunts list and progress bar. Methods are
    called on the exporting thread, so a GUI subclass must hand events to the
    UI thread (Qt signals) and never touch widgets itself."""

    def hunt_started(self, hunt_id: str, artifacts: list) -> None:
        pass

    def artifact_progress(self, hunt_id: str, artifact: str, fetched: int, indexed: int,
                          rate: float, total) -> None:
        """`total` is how many rows the artifact has, or None if unknown."""
        pass

    def hunt_exported(self, hunt_id: str, description: str) -> None:
        pass

    def hunt_failed(self, hunt_id: str, description: str, reason: str, final: bool) -> None:
        pass

    def hunt_pending(self, hunt_id: str, description: str, reason: str) -> None:
        pass

    def mapping_needed(self, missing: MissingMappings) -> None:
        """Only reported to callers that pass `ask_unmapped`."""
        pass


NULL_OBSERVER = ExportObserver()


class _Progress:
    """Logs a line for each batch fetched from Velociraptor and each chunk
    indexed into Elasticsearch, tells the observer, and stops the export
    after a chunk if it was cancelled."""

    def __init__(self, hunt_id: str, artifact: str, observer=NULL_OBSERVER, cancel=None, total=None):
        self.hunt_id, self.artifact, self.total = hunt_id, artifact, total
        self.label = f"{hunt_id}/{artifact}"
        self.observer, self.cancel = observer, cancel
        if total is not None:
            progress_log.info(f"{self.label}: {total} rows to export")
        self.start = time.monotonic()
        self.batches = self.fetched = self.chunks = self.indexed = 0

    def _rate(self) -> float:
        return self.indexed / max(time.monotonic() - self.start, 1e-9)

    def _so_far(self, rows: int) -> str:
        return f"{rows} rows so far" if self.total is None else f"{rows} of {self.total} rows so far"

    def batch_fetched(self, rows: int) -> None:
        self.batches += 1
        self.fetched += rows
        progress_log.info(f"{self.label}: fetched batch {self.batches} ({rows} rows), {self._so_far(self.fetched)}")
        self.observer.artifact_progress(self.hunt_id, self.artifact, self.fetched, self.indexed, self._rate(),
                                        self.total)

    def chunk_indexed(self, rows: int, new: int, present: int, failed: int) -> None:
        self.chunks += 1
        self.indexed += rows
        rate = self._rate()
        progress_log.info(f"{self.label}: indexed chunk {self.chunks} ({rows} rows: {new} new, "
                          f"{present} already present, {failed} failed), {self._so_far(self.indexed)} "
                          f"({rate:.0f} rows/s)")
        self.observer.artifact_progress(self.hunt_id, self.artifact, self.fetched, self.indexed, rate, self.total)
        check_cancel(self.cancel)


def mapped_names(artifact: str, mappings: dict) -> list:
    """The mappings that export `artifact`: its own, and one per mapped source
    (Artifact/Source) of a multi-source artifact, whose results Velociraptor
    keeps per source."""
    own = [artifact] if artifact in mappings else []
    return own + sorted(name for name in mappings if name.startswith(artifact + "/"))


def _is_skipped_name(name: str, skipped) -> bool:
    return name in skipped or name.split("/", 1)[0] in skipped


def mapped_artifacts(status: dict, mappings: dict, skipped=()) -> list:
    """The mappings a hunt's results are exported with, without the names the user skipped."""
    return [name for artifact in get_hunt_artifacts(status) for name in mapped_names(artifact, mappings)
            if not _is_skipped_name(name, skipped)]


def blocked_names(status: dict, mappings: dict, settings: ExportSettings, skipped=()) -> dict:
    """{name: what it holds} of the hunt's sensitive results that are left out
    because allow_sensitive is off."""
    if settings.allow_sensitive:
        return {}
    return sensitive_mappings(mapped_artifacts(status, mappings, skipped), SENSITIVE)


def undecided_names(status: dict, mappings: dict, skipped, stats) -> dict:
    """{name: rows} of the hunt's results that have rows but no mapping, and
    that the user hasn't skipped; rows is None if there is no count. Sources
    of a multi-source artifact are named one by one. `stats` is what
    velociraptor.hunt_row_stats() returned, or None if it couldn't be read:
    then every artifact without any mapping counts."""
    undecided = {}
    for artifact in get_hunt_artifacts(status):
        if stats is None:
            if not mapped_names(artifact, mappings) and not _is_skipped_name(artifact, skipped):
                undecided[artifact] = None
            continue
        counts, unsplit = stats
        sources = sorted(name for name in {*counts, *unsplit} if name.startswith(artifact + "/"))
        for name in sources or [artifact]:
            if name in mappings or _is_skipped_name(name, skipped):
                continue
            if name in unsplit:
                undecided[name] = None
            elif counts.get(name):
                undecided[name] = counts[name]
    return undecided


def _hold_for_mappings(status: dict, hunt_id: str, mappings: dict, skipped, ask_unmapped, observer,
                       exported: bool = False) -> dict:
    """With `ask_unmapped`, report the hunt's undecided results; return them."""
    if ask_unmapped is None:
        return {}
    undecided = undecided_names(status, mappings, skipped, ask_unmapped(hunt_id))
    if undecided:
        observer.mapping_needed(MissingMappings(hunt_id, get_hunt_description(status), undecided,
                                                bool(mapped_artifacts(status, mappings, skipped)), exported))
    return undecided


def check_fields(velo_config: dict, hunt_id: str, artifacts: list, mappings: dict, cancel=None) -> str:
    """Compare each mapping with a few result rows before anything is indexed.
    Some fields missing is only a warning, as artifacts differ between
    versions; none present raises, as nothing useful would be indexed.
    Columns the mapping doesn't list are fine, and a missing `optional` field
    is never reported. Returns what is missing, ""
    if nothing is."""
    mismatched, incomplete = [], []
    for artifact in artifacts:
        check_cancel(cancel)
        try:
            rows = sample_rows(velo_config, hunt_id, artifact, limit=FIELD_CHECK_ROWS)
        except Exception as exc:
            log.warning(f"could not check the fields of {hunt_id}/{artifact} ({exc}); exporting anyway")
            continue
        absent = missing_fields(mappings[artifact], rows) if rows else []
        missing = [source for source in absent if not mappings[artifact][source].get("optional")]
        if missing and len(absent) == len(mappings[artifact]):
            mismatched.append(f"{artifact} has none of its mapped fields (missing: {', '.join(missing)})")
        elif missing:
            incomplete.append(f"{artifact} is missing {', '.join(missing)}")
            log.warning(f"{FIELD_MISMATCH}: {hunt_id}/{artifact}: {len(missing)} of {len(mappings[artifact])} mapped "
                        f"fields are not in the first {len(rows)} result rows (missing: {', '.join(missing)}); "
                        f"exporting the others. Please {FIELD_ADVICE}")
    if mismatched:
        raise ExportVerificationError(f"field mismatch for {hunt_id}: {'; '.join(mismatched)}. "
                                      f"Please {FIELD_ADVICE}")
    return "; ".join(incomplete)


def verify_artifact(es, hunt_id: str, artifact: str, rows: int, expected: int, result) -> str:
    """Return why the import is incomplete, or None if it is verified.
    `rows` is how many rows were sent, `expected` how many distinct _ids they
    had (every row has its own, see es_index.ActionStream), `result` the
    BulkResult."""
    if result.failed:
        item = next(iter(result.samples[0].values()), {})
        error = item.get("error") or {}
        kind = error.get("type") if isinstance(error, dict) else error
        return f"{result.failed} rows rejected by Elasticsearch (first: status {item.get('status')}, {kind})"

    if not expected:
        return None
    found = count_hunt_docs(es, hunt_id, artifact)
    if found < expected:
        # A 409 proves the _id exists. Those not caused by duplicate rows in
        # this batch may be older documents that lack velociraptor.hunt_id.
        preexisting = max(0, result.conflicts - (rows - expected))
        if expected - found > preexisting:
            return f"expected {expected} documents, found {found}"
        log.warning(f"{hunt_id}/{artifact}: {expected - found} documents already existed "
                    "without velociraptor.hunt_id; counted as present")
    elif found > expected:
        log.warning(f"{hunt_id}/{artifact}: found {found} documents, expected {expected}; "
                    "possible duplicates (e.g. re-export after a rollover)")
    log.info(f"verified {expected} documents for {hunt_id}/{artifact}")
    return None


def export_hunt(velo_config: dict, es, hunt_id: str, mappings: dict,
                settings: ExportSettings = DEFAULT_SETTINGS, observer: ExportObserver = NULL_OBSERVER,
                cancel=None, skipped=()) -> dict:
    """Export one finished hunt; return its status row from Velociraptor plus
    "field_warning": the mapped fields its results didn't have ("" if none).
    Mapping names in `skipped` are left out.
    Raises ExportCancelled if `cancel` (a threading.Event) gets set. Every
    line logged meanwhile goes to the hunt's saved log."""
    with hunt_context(hunt_id):
        return _export_hunt(velo_config, es, hunt_id, mappings, settings, observer, cancel, skipped)


def _export_hunt(velo_config: dict, es, hunt_id: str, mappings: dict, settings: ExportSettings,
                 observer: ExportObserver, cancel, skipped) -> dict:
    """export_hunt() without the hunt context."""
    status = get_hunt_status(velo_config, hunt_id)
    if status is None:
        raise SystemExit(f"hunt not found: {hunt_id}")
    if not is_hunt_finished(status):
        raise SystemExit(f"hunt not finished: {hunt_id}")

    artifacts = get_hunt_artifacts(status)
    blocked = blocked_names(status, mappings, settings, skipped)
    to_export = [name for name in mapped_artifacts(status, mappings, skipped) if name not in blocked]
    if not to_export and blocked:
        raise SystemExit(f"nothing to export from {hunt_id}: {describe_sensitive(blocked)} is only exported "
                         "with allow_sensitive turned on")
    if not to_export and skipped:
        raise SystemExit(f"nothing to export from {hunt_id}: its other results were skipped "
                         "(GUI: right-click the hunt, Undo skip)")
    if not to_export:
        raise SystemExit(f"no mapping file for any artifact of {hunt_id}: {', '.join(artifacts) or '(none)'}")
    for name in sorted(skipped):
        log.info(f"skipping {hunt_id}/{name}: skipped by the user")
    for artifact in artifacts:
        if not mapped_names(artifact, mappings) and not _is_skipped_name(artifact, skipped):
            log.warning(f"skipping {hunt_id}/{artifact}: no mapping for {artifact}")
    if blocked:
        log.warning(f"not exporting sensitive data of {hunt_id}: {describe_sensitive(blocked)}. To export it, turn "
                    "on allow_sensitive and export the hunt again")
    warn_sensitive(hunt_id, sensitive_mappings(to_export, SENSITIVE), "exporting")
    observer.hunt_started(hunt_id, to_export)
    field_warning = check_fields(velo_config, hunt_id, to_export, mappings, cancel)
    try:
        totals = hunt_row_counts(velo_config, hunt_id)  # only for progress: an export never fails on it
    except Exception as exc:
        log.warning(f"could not count the rows of {hunt_id} ({exc}); progress is shown without a total")
        totals = {}
    try:
        hosts = host_details(velo_config)
    except Exception as exc:
        # Not exported without them: a later export wouldn't add them to
        # documents that are already present.
        raise SystemExit(f"could not read the clients' IP and OS for {hunt_id}: {exc}") from exc
    if not hosts:
        log.warning(f"Velociraptor listed no clients; exporting {hunt_id} without the hosts' IP and OS")

    problems = []
    permanent = True
    may_pass = False

    def artifact_failed(message: str, exc: Exception, retry: bool) -> None:
        """Note the error and go on with the next artifact, unless a server is down."""
        nonlocal permanent, may_pass
        if _server_down(exc):
            raise SystemExit(message) from exc
        log.error(message)
        problems.append(message)
        permanent = False
        may_pass = may_pass or retry

    for artifact in to_export:
        check_cancel(cancel)
        mapping = mappings[artifact]
        try:
            ensure_index_template(es, artifact, mapping)
            ensure_added_fields(es, artifact, mapping)
        except Exception as exc:
            artifact_failed(f"failed to prepare index template/mapping for {artifact}: {exc}", exc, _may_pass(exc))
            continue
        # Rows are fetched, normalized and indexed as a stream: nothing is
        # held for the whole artifact except the row hashes.
        progress = _Progress(hunt_id, artifact, observer, cancel, total=totals.get(artifact))
        rows = _cancellable(get_hunt_results(velo_config, hunt_id, artifact, timeout=settings.velo_timeout,
                                             on_batch=progress.batch_fetched), cancel)
        details = detail_fields(mapping)
        stream = ActionStream(
            hunt_id, artifact, rows,
            lambda row: normalize_row_full(row, artifact, mapping, hunt_id, hosts, details),
        )
        try:
            result = stream_index(es, stream, chunk_size=settings.chunk_size,
                                  on_chunk=progress.chunk_indexed, workers=settings.es_workers)
        except ExportCancelled:
            raise
        except Exception as exc:
            artifact_failed(f"failed to export {hunt_id}/{artifact} after {stream.rows} rows: {exc}", exc,
                            _may_pass(exc))
            continue
        finally:
            # Ends the Velociraptor query now, even when the export stopped
            # between rows (cancel after a chunk, an indexing error).
            rows.close()
        for error in result.samples:
            log.error(f"index error for {hunt_id}/{artifact}: {error}")
        if result.failed > len(result.samples):
            log.error(f"... and {result.failed - len(result.samples)} more index errors for "
                      f"{hunt_id}/{artifact}")
        log.info(f"exported {result.success} new rows, {result.conflicts} already present for {hunt_id}/{artifact}")
        try:
            problem = verify_artifact(es, hunt_id, artifact, stream.rows, stream.unique, result)
        except Exception as exc:
            # Says nothing about the import itself, so it never uses up an attempt.
            artifact_failed(f"could not verify {hunt_id}/{artifact}: {exc}", exc, True)
            continue
        if problem:
            problems.append(f"{artifact}: {problem}")
            permanent = permanent and 0 < result.failed == result.invalid

    if may_pass:
        raise SystemExit(f"export of {hunt_id} is incomplete: {'; '.join(problems)}")
    if problems:
        raise ExportVerificationError(f"verification failed for {hunt_id}: {'; '.join(problems)}", permanent)
    return {**status, "field_warning": field_warning}


def _auto_stop(velo_config: dict, status: dict, settings: ExportSettings):
    """Stop a running hunt once every online client it targets has answered,
    and return its new status; None if it has to go on. Offline clients don't
    hold it back. A problem is logged and leaves the hunt to the next poll
    (or to its own expiry)."""
    if not settings.auto_stop or not is_hunt_running(status):
        return None
    started, hunt_id = hunt_started(status), get_hunt_id(status)
    if not started or time.time() - started < AUTO_STOP_MIN_AGE:
        return None
    try:
        finished, pending, offline = hunt_progress(velo_config, status)
        if not finished or pending:
            return None
        stopped = stop_hunt(velo_config, hunt_id)
    except Exception as exc:
        log.warning(f"{hunt_id} could not be stopped, will retry next poll: {exc}")
        return None
    log.info(f"{hunt_id} stopped: {finished} clients answered, {offline} offline skipped")
    return stopped


def poll_once(velo_config: dict, es, state: dict, state_path: str, mappings: dict,
              hunt_prefix: str = DEFAULT_HUNT_PREFIX, reported_unmapped: set = None,
              max_attempts: int = DEFAULT_MAX_ATTEMPTS, settings: ExportSettings = DEFAULT_SETTINGS,
              observer: ExportObserver = NULL_OBSERVER, cancel=None, ask_unmapped=None) -> dict:
    """Export every finished, prefixed, mapped hunt not yet in `state`; with
    settings.auto_stop, first stop those whose online clients have all answered.
    One hunt's failure never stops the others; ExportCancelled does.
    `ask_unmapped` (hunt ID -> hunt_row_stats() or None) holds back a hunt
    with unmapped results and reports it to observer.mapping_needed();
    without it, only the mapped results are exported."""
    if reported_unmapped is None:
        reported_unmapped = set()
    hunts = get_all_hunts(velo_config)
    exported = failed = waiting = 0
    for status in hunts:
        check_cancel(cancel)
        hunt_id = get_hunt_id(status)
        if not hunt_id or is_exported(state, hunt_id) or is_failed(state, hunt_id) or is_skipped(state, hunt_id):
            continue
        if not matches_hunt_prefix(status, hunt_prefix):
            continue
        with hunt_context(hunt_id):
            description = get_hunt_description(status)
            if not is_hunt_finished(status):
                stopped = _auto_stop(velo_config, status, settings)
                if stopped is None:
                    observer.hunt_pending(hunt_id, description, "not finished")
                    waiting += 1
                    continue
                status = stopped
            skipped = skipped_names(state, hunt_id)
            undecided = _hold_for_mappings(status, hunt_id, mappings, skipped, ask_unmapped, observer)
            if undecided:
                observer.hunt_pending(hunt_id, description, "mapping needed")
                waiting += 1
                if hunt_id not in reported_unmapped:
                    log.warning(f"{hunt_id} waits for a decision: no mapping for {', '.join(undecided)} "
                                "(create one, or skip it)")
                    reported_unmapped.add(hunt_id)
                continue
            if not mapped_artifacts(status, mappings, skipped):
                # Not recorded in state, so it is picked up once a mapping is added.
                observer.hunt_pending(hunt_id, description, "no mapping")
                waiting += 1
                if hunt_id not in reported_unmapped:
                    log.warning(f"ignoring {hunt_id}: no mapping file for its artifacts "
                                f"({', '.join(get_hunt_artifacts(status)) or 'none'})")
                    reported_unmapped.add(hunt_id)
                continue
            blocked = blocked_names(status, mappings, settings, skipped)
            if len(blocked) == len(mapped_artifacts(status, mappings, skipped)):
                # Not recorded either: it is exported once allow_sensitive is on.
                observer.hunt_pending(hunt_id, description, "sensitive data not allowed")
                waiting += 1
                if hunt_id not in reported_unmapped:
                    log.warning(f"ignoring {hunt_id}: {describe_sensitive(blocked)} is only exported with "
                                "allow_sensitive turned on")
                    reported_unmapped.add(hunt_id)
                continue
            try:
                result = export_hunt(velo_config, es, hunt_id, mappings, settings=settings, observer=observer,
                                     cancel=cancel, skipped=skipped)
            except ExportCancelled:
                log.warning(f"export of {hunt_id} stopped")
                raise
            except ExportVerificationError as exc:
                failed += 1
                state = record_failure(state, hunt_id, str(exc), 1 if exc.permanent else max_attempts, description)
                save_state(state_path, state)
                final = is_failed(state, hunt_id)
                outcome = ("not retrying, the same rows would be rejected again" if exc.permanent
                           else "giving up" if final else "will retry next poll")
                log.error(f"{exc} (attempt {state['failed_hunts'][hunt_id]['attempts']}/{max_attempts}, {outcome})")
                observer.hunt_failed(hunt_id, description, str(exc), final)
                continue
            except (Exception, SystemExit) as exc:
                failed += 1
                log.error(f"failed to export {hunt_id}, will retry next poll: {exc}")
                observer.hunt_failed(hunt_id, description, str(exc), False)
                continue
            exported += 1
            state = mark_exported(state, hunt_id, description, (result or {}).get("field_warning", ""))
            save_state(state_path, state)
            observer.hunt_exported(hunt_id, description)
    log.info(f"poll: {len(hunts)} hunts on the server, {exported} exported, {failed} failed, {waiting} waiting")
    return state


def export_and_record(velo_config: dict, es, state_path: str, hunt_id: str, mappings: dict,
                      settings: ExportSettings = DEFAULT_SETTINGS, observer: ExportObserver = NULL_OBSERVER,
                      cancel=None, ask_unmapped=None, only_new: bool = False) -> None:
    """Export one hunt by ID, whatever its description (like --hunt), and
    record it in the state file so watch mode won't export it again. A
    failed export is not recorded. The state file is read and rewritten here,
    which is safe because only one thread (and one process) writes it.
    `ask_unmapped`: as in poll_once(). `only_new`: do nothing if the hunt has
    been exported meanwhile."""
    state = load_state(state_path)
    if only_new and is_exported(state, hunt_id):
        return
    skipped = skipped_names(state, hunt_id)
    if ask_unmapped is not None:
        status = get_hunt_status(velo_config, hunt_id)
        if status is not None and is_hunt_finished(status):  # otherwise export_hunt() says what is wrong
            undecided = _hold_for_mappings(status, hunt_id, mappings, skipped, ask_unmapped, observer,
                                           is_exported(state, hunt_id))
            if undecided:
                log.warning(f"{hunt_id} not exported yet: no mapping for {', '.join(undecided)} "
                            "(create one, or skip it)")
                return
    status = export_hunt(velo_config, es, hunt_id, mappings, settings=settings, observer=observer, cancel=cancel,
                         skipped=skipped)
    description = get_hunt_description(status)
    save_state(state_path, mark_exported(load_state(state_path), hunt_id, description,
                                         status.get("field_warning", "")))
    observer.hunt_exported(hunt_id, description)


def reload_mappings(mappings_dir: str, current: dict) -> dict:
    try:
        return load_mappings(mappings_dir)
    except MappingError as exc:
        log.warning(f"keeping previous mappings, reload failed: {exc}")
        return current

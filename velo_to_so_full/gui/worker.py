# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""The worker thread. Every Velociraptor/Elasticsearch job of the main
window runs here, one at a time (polls and exports never overlap, as in the
CLI), so the UI never waits on the network. The worker talks to the UI only
through Qt signals and never touches a widget."""
import threading

from PyQt6.QtCore import QObject, pyqtSignal, pyqtSlot

import product
from backend import ensure_index_template, es_info, make_es_client, rollover
from bulk_index import CHECK_TIMEOUT, LoginRejected, index_name_for_artifact, without_userinfo
from exporter import (ExportCancelled, ExportObserver, ExportSettings, check_cancel, export_and_record, poll_once,
                      reload_mappings)
from mappings import load_mappings
from schedule import run_schedule
from sensitive import sensitive_launch, warn_sensitive
from state import load_state, reset_failure, save_state, skip_mapping, undo_skip
from velastic_log import log
from velociraptor import check_artifacts, hunt_row_stats, launch_hunt, load_api_config, ping

# Jobs dropped when Stop is pressed; settings and state edits always run.
CANCELLABLE = {"poll", "export", "launch", "schedule", "rollover"}


class ServerUnreachable(ConnectionError):
    """A quick check failed; the status dot is already updated, no probe needed."""


class ServerLoginRejected(ServerUnreachable):
    def __init__(self, message: str, password):
        super().__init__(message)
        self.password = password  # the one rejected, so the UI doesn't forget a newer one


class Backend:
    """Settings and connections the jobs use. Lives in the worker thread;
    clients are created on first use and dropped when settings change."""

    def __init__(self, values: dict):
        self.values = dict(values)
        self._velo = self._es = self._mappings = None
        self._row_stats = {}
        self.reported_unmapped = set()

    def update(self, values: dict) -> None:
        self.values = dict(values)
        self._velo = self._es = self._mappings = None
        self._row_stats = {}
        self.reported_unmapped = set()

    def row_stats(self, hunt_id: str):
        """hunt_row_stats() of a finished hunt, read once per session (a hunt
        waiting for a mapping is looked at on every poll); None if it can't be."""
        if hunt_id not in self._row_stats:
            try:
                self._row_stats[hunt_id] = hunt_row_stats(self.velo_config(), hunt_id)
            except Exception as exc:
                log.warning(f"could not count the rows of {hunt_id} ({exc})")
                return None
        return self._row_stats[hunt_id]

    @property
    def state_path(self) -> str:
        return self.values["state_file"]

    def velo_config(self) -> dict:
        if self._velo is None:
            self._velo = load_api_config(self.values["config"])
        return self._velo

    def es(self):
        if self._es is None:
            v = self.values
            self._es = make_es_client(v["es_url"], v["es_user"], v["es_password"], v["es_verify_certs"],
                                      request_timeout=v["es_timeout"], ca_certs=v["es_ca_file"])
        return self._es

    def check_velo(self) -> str:
        """Quick check (CHECK_TIMEOUT s): raises ConnectionError if Velociraptor is unreachable."""
        try:
            ping(self.velo_config(), timeout=CHECK_TIMEOUT)
        except Exception as exc:
            raise ServerUnreachable(f"cannot connect to Velociraptor: {exc}") from exc
        return "connected"

    def check_es(self) -> str:
        """Quick check (no retries): raises ConnectionError if Elasticsearch is
        unreachable or rejects the login. Run before each job, since a poll with
        nothing to export never touches Elasticsearch otherwise."""
        try:
            return es_info(self.es(), timeout=min(self.values["es_timeout"], CHECK_TIMEOUT))
        except LoginRejected as exc:
            raise ServerLoginRejected(f"{product.current().server} at {without_userinfo(self.values['es_url'])}: {exc}",
                                      self.values["es_password"]) from exc
        except Exception as exc:
            raise ServerUnreachable(f"cannot connect to {product.current().server} at "
                                    f"{without_userinfo(self.values['es_url'])}: {exc}") from exc

    def mappings(self) -> dict:
        """Re-read on every call, keeping the previous set if the files are
        now invalid, like the CLI does before each poll."""
        if self._mappings is None:
            self._mappings = load_mappings(self.values["mappings_dir"])
        else:
            self._mappings = reload_mappings(self.values["mappings_dir"], self._mappings)
        return self._mappings

    def export_settings(self) -> ExportSettings:
        return ExportSettings(chunk_size=self.values["chunk_size"], velo_timeout=self.values["velo_timeout"],
                              es_workers=self.values["es_workers"], allow_sensitive=self.values["allow_sensitive"],
                              auto_stop=self.values["auto_stop"])


class _SignalObserver(ExportObserver):
    def __init__(self, worker: "Worker"):
        self.worker = worker
        self.pending = []
        self.exported_any = False

    def hunt_started(self, hunt_id, artifacts):
        self.worker.hunt_started.emit(hunt_id, list(artifacts))

    def artifact_progress(self, hunt_id, artifact, fetched, indexed, rate, total):
        self.worker.progress.emit(hunt_id, artifact, fetched, indexed, float(rate), total)

    def hunt_exported(self, hunt_id, description):
        self.exported_any = True
        self.worker.hunt_exported.emit(hunt_id, description)
        self.worker.state_changed.emit()  # saved already: show it now, not when the poll ends

    def hunt_failed(self, hunt_id, description, reason, final):
        self.worker.hunt_failed.emit(hunt_id, description, reason, final)
        self.worker.state_changed.emit()  # saved already: show it now, not when the poll ends

    def hunt_pending(self, hunt_id, description, reason):
        self.pending.append((hunt_id, description, reason))

    def mapping_needed(self, missing):
        self.worker.mapping_needed.emit(missing)


class Worker(QObject):
    job_started = pyqtSignal(str, str)           # kind, label
    # A dropped job (queued before Stop) reports job_finished(..., False) with no
    # job_started first. Stop drops every queued network job, not just one.
    job_finished = pyqtSignal(str, str, bool)    # kind, label, ok
    hunt_started = pyqtSignal(str, list)         # hunt_id, artifacts
    # hunt_id, artifact, fetched, indexed, rows/s, total or None
    progress = pyqtSignal(str, str, int, int, float, object)
    hunt_exported = pyqtSignal(str, str)         # hunt_id, description
    hunt_failed = pyqtSignal(str, str, str, bool)  # hunt_id, description, reason, final
    pending_hunts = pyqtSignal(list)             # [(hunt_id, description, reason)] from the last poll
    mapping_needed = pyqtSignal(object)          # exporter.MissingMappings: the hunt waits for a decision
    state_changed = pyqtSignal()                 # state.json was (possibly) rewritten
    connection_status = pyqtSignal(str, bool, str)  # "velo" | "es", ok, detail
    servers_ok = pyqtSignal()                   # both servers passed the check before a job
    launched = pyqtSignal(str)                   # new hunt id
    es_login_rejected = pyqtSignal(object)       # the password Elasticsearch rejected (None if unset)
    _submit = pyqtSignal(object)

    def __init__(self, backend: Backend):
        super().__init__()
        self.backend = backend
        self._generation = 0
        self._job_cancel = None
        # Queued once the worker lives in its own thread: jobs run there, in order.
        self._submit.connect(self._run)

    # ---- called on the UI thread ----------------------------------------

    def poll(self):
        self._enqueue("poll", "Poll", self._do_poll)

    def export_hunt(self, hunt_id: str, only_new: bool = False):
        """`only_new`: do nothing if a poll has exported the hunt by then."""
        self._enqueue("export", f"Export {hunt_id}", self._do_export, hunt_id, only_new)

    def launch(self, spec, check: bool = False):
        """`check`: first make sure the server has every artifact, as for a preset."""
        self._enqueue("launch", f"Launch {spec.description}", self._do_launch, spec, check)

    def run_schedule(self, schedule, scheduled, state_file: str):
        self._enqueue("schedule", f"Launch schedule {schedule.name}", self._do_run_schedule, schedule, scheduled,
                      state_file)

    def rollover(self, artifact: str):
        self._enqueue("rollover", f"Roll over {artifact}", self._do_rollover, artifact)

    def reset_failure(self, hunt_id: str):
        self._enqueue("state", f"Reset {hunt_id}", self._do_reset_failure, hunt_id)

    def skip_mapping(self, hunt_id: str, description: str, names: list, complete: bool):
        self._enqueue("state", f"Skip {hunt_id}", self._do_skip_mapping, hunt_id, description, names, complete)

    def undo_skip(self, hunt_id: str):
        self._enqueue("state", f"Undo skip {hunt_id}", self._do_undo_skip, hunt_id)

    def update_settings(self, values: dict):
        self._enqueue("settings", "Apply settings", self._do_update_settings, dict(values))

    def cancel(self):
        """Stop the running job at its next check and drop queued network jobs."""
        self._generation += 1
        job_cancel = self._job_cancel
        if job_cancel is not None:
            job_cancel.set()

    def _enqueue(self, kind, label, fn, *args):
        self._submit.emit((self._generation, kind, label, fn, args))

    # ---- runs in the worker thread --------------------------------------

    def _dropped(self, kind: str, generation: int) -> bool:
        return kind in CANCELLABLE and generation != self._generation

    @pyqtSlot(object)
    def _run(self, item):
        generation, kind, label, fn, args = item
        if self._dropped(kind, generation):
            self.job_finished.emit(kind, label, False)
            return
        cancel = threading.Event()
        self._job_cancel = cancel
        if self._dropped(kind, generation):  # cancel() raced with the line above
            self._job_cancel = None
            self.job_finished.emit(kind, label, False)
            return
        self.job_started.emit(kind, label)
        ok = False
        try:
            fn(cancel, *args)
            ok = True
        except ExportCancelled:
            log.warning(f"{label}: stopped")
        except (Exception, SystemExit) as exc:
            log.error(f"{label} failed: {exc}")
            if kind in ("poll", "export") and not cancel.is_set() and not isinstance(exc, ServerUnreachable):
                self._probe(es=True)  # skipped after Stop: a hung server would hang it too
        finally:
            self._job_cancel = None
            self.job_finished.emit(kind, label, ok)

    def _probe(self, es: bool) -> None:
        """Find out which side is down after a failure (or for Test)."""
        try:
            self.connection_status.emit("velo", True, self.backend.check_velo())
        except (Exception, SystemExit) as exc:
            self.connection_status.emit("velo", False, str(exc))
        if es:
            try:
                self.connection_status.emit("es", True, self.backend.check_es())
            except (Exception, SystemExit) as exc:
                self.connection_status.emit("es", False, str(exc))

    def _check_servers(self, cancel):
        """Fail fast (seconds, not the long query timeouts Stop would have to
        wait out) when a server is unreachable or rejects the login."""
        for side, check in (("velo", self.backend.check_velo), ("es", self.backend.check_es)):
            try:
                self.connection_status.emit(side, True, check())
            except ServerUnreachable as exc:
                self.connection_status.emit(side, False, str(exc))
                if isinstance(exc, ServerLoginRejected):
                    self.es_login_rejected.emit(exc.password)
                raise
            check_cancel(cancel)
        self.servers_ok.emit()

    def _do_poll(self, cancel):
        b = self.backend
        self._check_servers(cancel)
        observer = _SignalObserver(self)
        try:
            poll_once(b.velo_config(), b.es(), load_state(b.state_path), b.state_path, b.mappings(),
                      b.values["hunt_prefix"], b.reported_unmapped, b.values["max_attempts"],
                      b.export_settings(), observer=observer, cancel=cancel, ask_unmapped=b.row_stats)
        finally:
            self.state_changed.emit()
        # Only a complete poll replaces the list: a failed one keeps the last good list.
        self.pending_hunts.emit(observer.pending)
        self.connection_status.emit("velo", True, "connected")
        if observer.exported_any:
            self.connection_status.emit("es", True, "connected")

    def _do_export(self, cancel, hunt_id, only_new):
        b = self.backend
        self._check_servers(cancel)
        observer = _SignalObserver(self)
        try:
            export_and_record(b.velo_config(), b.es(), b.state_path, hunt_id, b.mappings(),
                              b.export_settings(), observer=observer, cancel=cancel,
                              ask_unmapped=b.row_stats, only_new=only_new)
        finally:
            self.state_changed.emit()
        self.connection_status.emit("velo", True, "connected")
        self.connection_status.emit("es", True, "connected")

    def _do_launch(self, cancel, spec, check):
        config = self.backend.velo_config()
        if check:
            check_artifacts(config, spec.artifacts)
        hunt_id = launch_hunt(config, spec)
        log.info(f"launched hunt {hunt_id} ({spec.description})")
        warn_sensitive(hunt_id, sensitive_launch(spec.artifacts), "launched",
                       self.backend.values["allow_sensitive"])
        self.connection_status.emit("velo", True, "connected")
        self.launched.emit(hunt_id)

    def _do_run_schedule(self, cancel, schedule, scheduled, state_file):
        hunt_id = run_schedule(self.backend.velo_config(), schedule, scheduled, self.backend.values["hunt_prefix"],
                               state_file, allow_sensitive=self.backend.values["allow_sensitive"])
        if hunt_id:
            self.launched.emit(hunt_id)

    def _do_rollover(self, cancel, artifact):
        # The template is otherwise updated only at the next export: without
        # this, the new backing index would still get the old field types.
        mapping = self.backend.mappings().get(artifact)
        if mapping is not None:
            ensure_index_template(self.backend.es(), artifact, mapping)
        new_index = rollover(self.backend.es(), artifact)
        log.info(f"rolled over {index_name_for_artifact(artifact)}; new backing index {new_index}")

    def _do_reset_failure(self, cancel, hunt_id):
        path = self.backend.state_path
        save_state(path, reset_failure(load_state(path), hunt_id))
        log.info(f"{hunt_id}: failure reset; it will be tried again at the next poll")
        self.state_changed.emit()

    def _do_skip_mapping(self, cancel, hunt_id, description, names, complete):
        path = self.backend.state_path
        save_state(path, skip_mapping(load_state(path), hunt_id, names, complete, description))
        log.info(f"{hunt_id}: {', '.join(names)} skipped, not exported (Undo skip in the hunts list reverses it)")
        self.state_changed.emit()

    def _do_undo_skip(self, cancel, hunt_id):
        path = self.backend.state_path
        save_state(path, undo_skip(load_state(path), hunt_id))
        log.info(f"{hunt_id}: skip undone")
        self.state_changed.emit()

    def _do_update_settings(self, cancel, values):
        self.backend.update(values)  # the main window logs what changed

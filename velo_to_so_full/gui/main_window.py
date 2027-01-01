# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""VElastic main window: the log takes most of the space, processed hunts
sit in a narrow side panel (newest first), the toolbar starts every mode by
button only, and the countdown to the next sync is always visible, next to
CPU and memory gauges for the machine and for VElastic. Every
Velociraptor/Elasticsearch job runs on the worker thread."""
import datetime

from PyQt6.QtCore import QRect, QSize, Qt, QThread, QTimer
from PyQt6.QtGui import QAction, QCursor, QGuiApplication, QKeySequence
from PyQt6.QtWidgets import (QApplication, QHBoxLayout, QLabel, QMainWindow, QMessageBox, QProgressBar, QSizePolicy,
                             QSplitter, QStyle, QToolBar, QToolButton, QVBoxLayout, QWidget)

import config
from account_baseline import DEFAULT_BASELINE_PATH
from ecs_hints import DEFAULT_HINTS_PATH
from bulk_index import LOGIN_REJECTED
from gui.accounts_dialog import AccountsDialog
from gui.ecs_hints_dialog import EcsHintsDialog
from gui.export_dialog import ExportDialog
from gui.hunt_log_dialog import HuntLogDialog
from gui.hunts_panel import HuntsPanel
from gui.launch_dialog import LaunchDialog
from gui.log_view import LogView, QtLogHandler
from gui.lookups import VeloLookups, es_check, velo_check
from gui.mappings_dialog import MappingsDialog
from gui.missing_mappings_dialog import MissingMappingsDialog
from gui.network_map_dialog import NetworkMapDialog
from gui.password_dialog import PasswordDialog
from gui.presets_dialog import PresetsDialog
from gui.resources import ResourceGauges
from gui.schedules_dialog import SchedulesDialog
from gui.settings_dialog import LABELS, SettingsDialog
from gui.style import COLORS, colored, dot_pixmap, magnifier_icon, muted, person_icon, preset_icon
from gui.tasks import run_in_background
from gui.watch import IDLE, STOPPING, WAITING, ScheduleController, WatchController, format_countdown
from gui.worker import Backend, Worker
from known_devices import DEFAULT_KNOWN_PATH
from map_layout import DEFAULT_LAYOUT_PATH
from mappings import artifacts_of, mapping_names
from schedule import ScheduleBook, Scheduler, state_path
from velastic_log import log, setup_file_logging

WINDOW_FRACTION = 0.75
SIDE_FRACTION = 0.22
CLOSE_TIMEOUT_MS = 15_000
HEALTH_INTERVAL_MS = 30_000  # how often the status-bar dots ping both servers


def initial_geometry(available: QRect, fraction: float = WINDOW_FRACTION) -> QRect:
    """`fraction` of the screen's free area in each direction, centred on it."""
    width = int(available.width() * fraction)
    height = int(available.height() * fraction)
    return QRect(available.x() + (available.width() - width) // 2,
                 available.y() + (available.height() - height) // 2, width, height)


def format_duration(seconds: float) -> str:
    """11 s, 3 min 20 s, 1 h 05 min."""
    seconds = max(int(round(seconds)), 1)
    if seconds < 60:
        return f"{seconds} s"
    minutes, seconds = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes} min {seconds:02d} s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes:02d} min"


class StatusDot(QWidget):
    def __init__(self, name: str, parent=None):
        super().__init__(parent)
        self.name = name
        self.icon = QLabel()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 0, 8, 0)
        layout.setSpacing(4)
        layout.addWidget(self.icon)
        self.label = QLabel(name)
        layout.addWidget(self.label)
        self.set_status(None, "not checked yet")

    def set_status(self, ok, detail: str) -> None:
        self.kind = {None: "unknown", True: "ok", False: "error"}[ok]
        self.icon.setPixmap(dot_pixmap(COLORS[self.kind], 10))
        self.setToolTip(f"{self.name}: {detail}")


class MainWindow(QMainWindow):
    def __init__(self, values: dict, settings_path: str):
        super().__init__()
        self.values = dict(values)
        self.settings_path = settings_path
        self._busy = False
        self._polls_outstanding = 0  # polls handed to the worker whose job_finished has not arrived yet
        self._closing = False
        self.worker_stuck = False  # set when the worker thread would not stop at close
        self._current_job = ""
        self.setWindowTitle(f"{config.TOOL.name} — Velociraptor to {config.TOOL.server}")

        self.log_view = LogView()
        self.hunts = HuntsPanel()
        self.progress_label = QLabel()
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 0)  # busy indicator until a total row count is known
        self.progress_bar.setFormat("%p%")
        self.progress_stats = muted(QLabel())
        self.progress_row = QWidget()
        progress_layout = QHBoxLayout(self.progress_row)
        progress_layout.setContentsMargins(0, 4, 0, 0)
        progress_layout.addWidget(self.progress_label)
        progress_layout.addWidget(self.progress_bar, 1)
        progress_layout.addWidget(self.progress_stats)
        self.progress_row.hide()

        center = QWidget()
        center_layout = QVBoxLayout(center)
        center_layout.setContentsMargins(0, 0, 0, 0)
        center_layout.addWidget(self.log_view, 1)
        center_layout.addWidget(self.progress_row)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.addWidget(self.hunts)
        self.splitter.addWidget(center)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setCollapsible(1, False)
        container = QWidget()
        container_layout = QVBoxLayout(container)
        container_layout.setContentsMargins(8, 8, 8, 4)
        container_layout.addWidget(self.splitter)
        self.setCentralWidget(container)

        self._build_toolbar()
        self._build_status_bar()

        self._log_handler = QtLogHandler()
        self._log_handler.bridge.record.connect(self.log_view.append)
        log.addHandler(self._log_handler)

        self.thread = QThread(self)
        self.worker = Worker(Backend(self.values))
        self.worker.moveToThread(self.thread)
        self.thread.finished.connect(self.worker.deleteLater)
        self.worker.job_started.connect(self._job_started)
        self.worker.job_finished.connect(self._job_finished)
        self.worker.hunt_started.connect(self._hunt_started)
        self.worker.progress.connect(self._progress)
        self.worker.state_changed.connect(lambda: self.hunts.load_state_file(self.values["state_file"]))
        self.worker.pending_hunts.connect(self.hunts.set_pending)
        self.worker.connection_status.connect(self._connection_status)
        self.worker.es_login_rejected.connect(self._es_login_rejected)
        self.worker.launched.connect(lambda hunt_id: self.statusBar().showMessage(f"Launched {hunt_id}", 10_000))
        self.thread.start()

        self.watch = WatchController(self._request_poll, self.values["poll_interval"], self)
        self.watch.changed.connect(self._watch_changed)
        self.schedules = ScheduleController(Scheduler(ScheduleBook(self.values["schedules_file"])),
                                            self._launch_scheduled, lambda: self._busy, self)
        self.schedules.changed.connect(self._update_schedule_labels)
        self.worker.servers_ok.connect(self.schedules.arm)

        self.hunts.reexport_requested.connect(self._reexport)
        # A lambda, not the worker's bound method: Qt would run a method of the
        # worker (a QObject in another thread) in that thread instead of this one.
        self.hunts.reset_requested.connect(lambda hunt_id: self.worker.reset_failure(hunt_id))
        self.hunts.undo_skip_requested.connect(self._undo_skip)
        self.missing = MissingMappingsDialog(self)
        self.worker.mapping_needed.connect(self._mapping_needed)
        self.worker.hunt_exported.connect(lambda hunt_id, _description: self.missing.remove_hunt(hunt_id))
        self.missing.create_requested.connect(lambda name, hunt_id: self._open_mappings(name, hunt_id))
        self.missing.skip_requested.connect(lambda *args: self.worker.skip_mapping(*args))
        self.missing.resolved.connect(self._export_resolved)
        self.missing.count_changed.connect(self.hunts.set_missing_count)
        self.hunts.show_missing.connect(self._show_missing)
        self.hunts.show_in_log.connect(self.log_view.set_filter)
        self._hunt_logs = {}  # hunt ID -> its open HuntLogDialog
        self.hunts.show_hunt_log.connect(self._show_hunt_log)
        self.network_map = None  # the open NetworkMapDialog
        self.accounts = None  # the open AccountsDialog
        self.rules = None  # the open RulesDialog

        # Status dots: a quick, read-only ping of both servers now and every 30 seconds,
        # on the thread pool so it never waits behind (or holds up) an export.
        self._health_running = set()
        self._health_failure = {}  # side -> last failure logged, so a failing check is logged once
        self.health_timer = QTimer(self)
        self.health_timer.setInterval(HEALTH_INTERVAL_MS)
        self.health_timer.timeout.connect(self._check_health)
        self.health_timer.timeout.connect(self._reload_schedules)  # so a broken file shows soon
        self.health_timer.start()
        self._check_health()

        self._place_on_screen()
        self.hunts.load_state_file(self.values["state_file"])
        self._reload_schedules()
        self._update_actions()
        log.info(f"{config.TOOL.name} ready. Nothing runs until you press Start watch, Poll now, "
                 "Export hunt or Launch hunt.")

    # ---- layout ------------------------------------------------------------

    def _build_toolbar(self) -> None:
        toolbar = QToolBar("Main")
        toolbar.setMovable(False)
        toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        toolbar.setIconSize(QSize(18, 18))
        self.addToolBar(toolbar)

        def action(picture, text: str, slot, tip: str, shortcut: str | None = None) -> QAction:
            if isinstance(picture, str):  # the name of one of Qt's own icons
                picture = self.style().standardIcon(getattr(QStyle.StandardPixmap, picture))
            act = QAction(picture, text, self)
            act.setToolTip(tip)
            if shortcut:
                act.setShortcut(QKeySequence(shortcut))
            act.triggered.connect(slot)
            return act

        self.start_action = action("SP_MediaPlay", "Start watch", self._start_watch,
                                   "Poll now, then again every poll interval until stopped")
        self.stop_action = action("SP_MediaStop", "Stop", self._stop, "Stop watching and the running job")
        self.poll_action = action("SP_BrowserReload", "Poll now", self._poll_now,
                                  "Look for finished hunts right away", "F5")
        self.export_action = action("SP_ArrowDown", "Export hunt…", self._open_export,
                                    "Export one finished hunt by ID")
        self.launch_action = action("SP_MediaSeekForward", "Launch hunt…", self._open_launch,
                                    "Start a new hunt that watch mode will export")
        self.schedules_action = action("SP_MediaSkipForward", "Schedules…", self._open_schedules,
                                       "Hunts that watch mode launches periodically")
        self.mappings_action = action("SP_FileDialogDetailedView", "Mappings…", lambda: self._open_mappings(),
                                      "View, add and edit artifact mappings")
        self.hints_action = action("SP_FileDialogContentsView", "ECS hints…", self._open_hints,
                                   "View and edit which ECS field is suggested for a Velociraptor field")
        self.presets_action = action(preset_icon(), "Presets…", self._open_presets,
                                     "Named sets of artifacts, launched as one hunt whenever you want")
        self.map_action = action("SP_DriveNetIcon", "Self-generated network map…", self._show_network_map,
                                 "Which endpoints are in which subnet, and which devices there have no agent "
                                 "(launches a small hunt)")
        self.accounts_action = action(person_icon(), "Accounts…", self._show_accounts,
                                      "Which accounts were used on which Windows computers in the last 7 days, and "
                                      "what is new (launches a hunt that reads the Security logs)")
        self.rules_action = None
        if config.TOOL.has_rules:
            self.rules_action = action(magnifier_icon(), "Detection rules…", self._show_rules,
                                       "Compare the detection rules in Kibana with the detection-rules folder, and "
                                       "copy them either way")
        self.settings_action = action("SP_FileDialogInfoView", "Settings…", self._open_settings,
                                      "Connections, watch and performance options", "Ctrl+,")
        for act in (self.start_action, self.stop_action, self.poll_action):
            toolbar.addAction(act)
        toolbar.addSeparator()
        toolbar.addAction(self.export_action)
        toolbar.addAction(self.launch_action)
        toolbar.addAction(self.schedules_action)
        toolbar.addSeparator()
        toolbar.addAction(self.mappings_action)
        toolbar.addAction(self.hints_action)
        toolbar.addAction(self.settings_action)

        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        toolbar.addWidget(spacer)
        self.gauges = ResourceGauges()
        toolbar.addWidget(self.gauges)
        toolbar.addSeparator()
        self.countdown_label = QLabel(format_countdown(IDLE, 0))
        font = self.countdown_label.font()
        font.setPointSizeF(font.pointSizeF() * 1.25)
        font.setBold(True)
        self.countdown_label.setFont(font)
        self.countdown_label.setContentsMargins(12, 0, 12, 0)
        self.countdown_label.setMinimumWidth(
            self.countdown_label.fontMetrics().horizontalAdvance("Next sync in 000:00") + 24)
        self.countdown_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        toolbar.addWidget(self.countdown_label)

    def _build_status_bar(self) -> None:
        self.velo_dot = StatusDot("Velociraptor")
        self.es_dot = StatusDot(config.TOOL.server)
        self.mode_label = QLabel("Idle")
        self.prefix_label = muted(QLabel())
        self.schedule_problem = colored(QLabel(), "error")
        self.schedule_dot = StatusDot("Schedules")
        self.schedule_problem.hide()
        self.schedule_dot.hide()
        bar = self.statusBar()
        bar.addWidget(self.velo_dot)
        bar.addWidget(self.es_dot)
        bar.addWidget(self.schedule_dot)
        bar.addWidget(self.schedule_problem)
        bar.addPermanentWidget(self.mode_label)
        bar.addPermanentWidget(self.prefix_label)
        # Not in the toolbar: one more button there would push out the countdown on a 1920-pixel screen.
        for act in (self.presets_action, self.rules_action, self.accounts_action, self.map_action):
            if act is None:
                continue
            button = QToolButton()
            button.setDefaultAction(act)
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            button.setAutoRaise(True)
            bar.addPermanentWidget(button)
        self._update_prefix_label()

    def _place_on_screen(self) -> None:
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        rect = initial_geometry(screen.availableGeometry())
        self.resize(rect.size())
        self.move(rect.topLeft())
        side = int(rect.width() * SIDE_FRACTION)
        self.splitter.setSizes([side, rect.width() - side])

    # ---- actions ------------------------------------------------------------

    def _ready_for_es(self) -> bool:
        """Make sure the settings are usable and a password is known; ask if not."""
        errors = config.validate(self.values)
        if errors:
            QMessageBox.warning(self, "Settings needed", "\n".join(errors))
            self._open_settings()
            if config.validate(self.values):
                return False
        if config.missing_credentials(self.values):
            dialog = PasswordDialog(self.values.get("es_user") or "", self.values.get("es_url") or "", self)
            accepted = dialog.exec()
            credentials = dialog.credentials() if accepted else None
            dialog.deleteLater()
            if not accepted:
                log.warning(f"no {config.TOOL.server} credentials given; nothing started")
                return False
            user, password = credentials
            self.values.update(es_user=user, es_password=password)
            self.worker.update_settings(self.values)
            self._check_health()
        return True

    def _start_watch(self) -> None:
        if not self._ready_for_es():
            return
        if self._polls_outstanding or self.watch.state != IDLE:  # changed while a dialog was open
            return
        log.info(f"watch started: every {self.values['poll_interval']} s after each poll, hunts whose "
                 f"description starts with {self.values['hunt_prefix']!r}")
        self.schedules.start()
        self.watch.start()

    def _request_poll(self) -> None:
        self._polls_outstanding += 1
        self.worker.poll()
        self._update_actions()

    def _poll_now(self) -> None:
        if not self._ready_for_es():
            return
        if self._polls_outstanding:  # a poll is already queued or running
            return
        if self.watch.state == WAITING:
            self.watch.poll_now()
        elif self.watch.state == IDLE:
            self._request_poll()

    def _stop(self) -> None:
        if self.watch.state != IDLE:
            log.info("watch stopped")
        self.watch.stop()
        self.schedules.stop()
        self.worker.cancel()
        self._update_actions()

    def _lookups(self) -> VeloLookups:
        return VeloLookups(self.values["config"])

    def _open_export(self) -> None:
        dialog = ExportDialog(self._lookups(), self)
        hunt_id = dialog.hunt_id() if dialog.exec() else None
        dialog.deleteLater()
        if hunt_id and self._ready_for_es():
            self.worker.export_hunt(hunt_id)

    def _open_launch(self) -> None:
        dialog = LaunchDialog(artifacts_of(mapping_names(self.values["mappings_dir"])), self.values["hunt_prefix"],
                              self._lookups(), self)
        spec = dialog.spec() if dialog.exec() else None
        dialog.deleteLater()
        if spec is not None:
            self.worker.launch(spec)

    def _open_presets(self) -> None:
        dialog = PresetsDialog(self.values["presets_file"], artifacts_of(mapping_names(self.values["mappings_dir"])),
                               self.values["hunt_prefix"], self._lookups(), self)
        dialog.exec()
        dialog.deleteLater()
        if dialog.spec is not None:
            self.worker.launch(dialog.spec, check=True)

    def _open_mappings(self, artifact: str | None = None, hunt_id: str | None = None) -> None:
        dialog = MappingsDialog(self.values["mappings_dir"], self._lookups(), self, artifact=artifact, hunt_id=hunt_id)
        dialog.rollover_requested.connect(self._rollover)
        dialog.exec()
        dialog.deleteLater()
        self.missing.recheck(mapping_names(self.values["mappings_dir"]))

    def _open_hints(self) -> None:
        dialog = EcsHintsDialog(DEFAULT_HINTS_PATH, self)
        dialog.exec()
        dialog.deleteLater()

    # ---- hunts with results that have no mapping ---------------------------

    def _mapping_needed(self, missing) -> None:
        new = self.missing.add(missing)
        # The job that found this may have started before a mapping was saved.
        self.missing.recheck(mapping_names(self.values["mappings_dir"]))
        if new and self.missing.count():
            self._show_missing_when_free()

    def _show_missing_when_free(self) -> None:
        if self._closing or not self.missing.count():
            return
        if QApplication.activeModalWidget() is not None:  # it would open blocked, behind that dialog
            QTimer.singleShot(1000, self._show_missing_when_free)
            return
        self._show_missing()

    def _show_missing(self) -> None:
        self.missing.show()
        self.missing.raise_()
        self.missing.activateWindow()

    def _export_resolved(self, hunt_id: str, only_new: bool) -> None:
        if self._ready_for_es():
            self.worker.export_hunt(hunt_id, only_new)

    def _undo_skip(self, hunt_id: str) -> None:
        self.missing.forget(hunt_id)
        self.worker.undo_skip(hunt_id)
        if self._ready_for_es():
            self.worker.export_hunt(hunt_id)  # asks again about what has no mapping

    def _rollover(self, artifact: str) -> None:
        if self._ready_for_es():
            self.worker.rollover(artifact)

    def _open_settings(self) -> None:
        dialog = SettingsDialog(self.values, self.settings_path, self)
        accepted = dialog.exec()
        values, persist = (dialog.values(), dialog.persist) if accepted else (None, False)
        dialog.deleteLater()
        if not accepted:
            return
        if any(values.get(k) != self.values.get(k) for k in ("config", "state_file")):
            self.missing.clear()  # another server's hunts, or another record of what was skipped
        log_dir_changed = values.get("log_dir") != self.values.get("log_dir")
        changed = [LABELS[name].lower() for name in LABELS if values.get(name) != self.values.get(name)]
        self.values = values
        # Every change takes effect now; nothing waits for a restart. The worker
        # runs jobs one at a time, so a running job finishes with the old values.
        self.worker.update_settings(self.values)
        if self.values["schedules_file"] != self.schedules.scheduler.book.path:
            self.schedules.scheduler.book = ScheduleBook(self.values["schedules_file"])
            self._reload_schedules()
        if log_dir_changed:
            setup_file_logging(self.values["log_dir"])
        if changed:
            note = f"; {self._current_job} keeps the previous values until it ends" if self._busy else ""
            log.info(f"settings applied now ({', '.join(changed)}){note}")
        self._check_health()
        self._update_prefix_label()
        self.hunts.load_state_file(self.values["state_file"])
        self.watch.set_interval(self.values["poll_interval"])  # may poll at once, after the settings job
        if persist:
            try:
                config.save_settings(self.settings_path, self.values)
                log.info(f"settings saved to {self.settings_path} (the password is not saved)")
            except OSError as exc:
                QMessageBox.warning(self, "Settings not saved", str(exc))

    def _show_hunt_log(self, hunt_id: str, description: str) -> None:
        dialog = self._hunt_logs.get(hunt_id)
        if dialog is None:
            dialog = HuntLogDialog(hunt_id, description, self.values["log_dir"], self)
            dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            dialog.destroyed.connect(lambda _obj=None, h=hunt_id: self._hunt_logs.pop(h, None))
            self._hunt_logs[hunt_id] = dialog
        else:
            dialog.refresh()
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _show_network_map(self) -> None:
        if self.network_map is None:
            dialog = NetworkMapDialog(self._lookups, DEFAULT_KNOWN_PATH, DEFAULT_LAYOUT_PATH, self)
            dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            dialog.destroyed.connect(lambda _obj=None: setattr(self, "network_map", None))
            self.network_map = dialog
            dialog.refresh()
        self.network_map.show()
        self.network_map.raise_()
        self.network_map.activateWindow()

    def _show_accounts(self) -> None:
        if self.accounts is None:
            dialog = AccountsDialog(self._lookups, DEFAULT_BASELINE_PATH, self)
            dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            dialog.destroyed.connect(lambda _obj=None: setattr(self, "accounts", None))
            self.accounts = dialog
            dialog.collect(reuse=True)
        self.accounts.show()
        self.accounts.raise_()
        self.accounts.activateWindow()

    def _show_rules(self) -> None:
        if self.rules is None:
            if not self._ready_for_es():
                return
            from gui.rules_dialog import RulesDialog  # not at the top: vopen never loads the Kibana code
            dialog = RulesDialog(lambda: self.values if self._ready_for_es() else None, self)
            dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            dialog.destroyed.connect(lambda _obj=None: setattr(self, "rules", None))
            self.rules = dialog
            dialog.refresh()
        self.rules.show()
        self.rules.raise_()
        self.rules.activateWindow()

    def _reexport(self, hunt_id: str) -> None:
        answer = QMessageBox.question(self, "Export again", f"Export {hunt_id} again now?\n\nRows already in "
                                      f"{config.TOOL.server} are skipped (they have the same document ID).")
        if answer == QMessageBox.StandardButton.Yes and self._ready_for_es():
            self.worker.export_hunt(hunt_id)

    # ---- scheduled hunts -----------------------------------------------------

    def _launch_scheduled(self, schedule, scheduled) -> None:
        self.worker.run_schedule(schedule, scheduled, state_path(self.values["schedules_file"]))

    def _reload_schedules(self) -> None:
        self.schedules.scheduler.reload()
        self._update_schedule_labels()

    def _update_schedule_labels(self) -> None:
        scheduler = self.schedules.scheduler
        book, upcoming = scheduler.book, scheduler.upcoming()
        self.schedule_problem.setText(book.problem)
        self.schedule_problem.setToolTip(book.details)
        self.schedule_problem.setVisible(bool(book.problem))
        text = f"Schedules: {scheduler.active}"
        if upcoming and self.schedules.running:
            name, when = upcoming
            day = "" if when.date() == datetime.date.today() else f"{when:%b %d} "
            text += f" active, next: {name} {day}{when:%H:%M}"
        elif upcoming:
            text += ", off until Start watch"
        ok = False if book.problem else True if self.schedules.running else None
        self.schedule_dot.label.setText(text)
        self.schedule_dot.set_status(ok, book.details or "no errors in the file")
        self.schedule_dot.setVisible(bool(book.schedules or book.problem))

    def _open_schedules(self) -> None:
        mapped = artifacts_of(mapping_names(self.values["mappings_dir"]))
        dialog = SchedulesDialog(self.values["schedules_file"], mapped, self.values["hunt_prefix"],
                                 self._lookups(), self)
        dialog.saved.connect(self._reload_schedules)
        dialog.exec()
        dialog.deleteLater()

    # ---- worker and watch signals ------------------------------------------

    def _job_started(self, kind: str, label: str) -> None:
        self._busy = True
        self._current_job = label
        self._update_mode()
        self._update_actions()

    def _job_finished(self, kind: str, label: str, ok: bool) -> None:
        self._busy = False
        self._current_job = ""
        self.progress_row.hide()
        if kind == "poll":
            self._reload_schedules()
            self._polls_outstanding = max(0, self._polls_outstanding - 1)
            if not self._polls_outstanding:
                self.watch.poll_finished()
        self._update_mode()
        self._update_actions()
        if self._closing:
            self.close()

    def _hunt_started(self, hunt_id: str, artifacts: list) -> None:
        self._current_job = f"Exporting {hunt_id}"
        self._update_mode()

    def _progress(self, hunt_id: str, artifact: str, fetched: int, indexed: int, rate: float, total) -> None:
        self.progress_label.setText(f"{hunt_id} / {artifact}")
        if total:
            self.progress_bar.setRange(0, total)
            self.progress_bar.setValue(min(indexed, total))
            self.progress_bar.setTextVisible(True)
            parts = [f"{indexed:,} of {total:,} indexed", f"{rate:,.0f} rows/s"]
            if rate > 0 and indexed < total:
                parts.append(f"about {format_duration((total - indexed) / rate)} left")
        else:  # unknown total: busy indicator and counts
            self.progress_bar.setRange(0, 0)
            self.progress_bar.setTextVisible(False)
            parts = [f"{fetched:,} fetched", f"{indexed:,} indexed", f"{rate:,.0f} rows/s"]
        self.progress_stats.setText(" · ".join(parts))
        self.progress_row.show()

    def _connection_status(self, side: str, ok: bool, detail: str) -> None:
        (self.velo_dot if side == "velo" else self.es_dot).set_status(ok, detail)

    def _check_health(self) -> None:
        v = self.values
        self._check_side("velo", velo_check, v["config"])
        if not v.get("es_url") or config.missing_credentials(v):
            self.es_dot.set_status(None, "not checked: no URL or password yet")
            return
        password = v["es_password"]
        self._check_side("es", es_check, v["es_url"], v["es_user"], password, v["es_verify_certs"], v["es_timeout"],
                         v["es_ca_file"], on_error=lambda message: message.startswith(LOGIN_REJECTED)
                         and self._es_login_rejected(password))

    def _log_health_change(self, side: str, ok: bool, detail: str) -> None:
        """Log a background check only when its outcome changes, not on every check,
        so a wrong password or a server going down shows up in the log."""
        name = "Velociraptor" if side == "velo" else config.TOOL.server
        previous = self._health_failure.get(side)
        if not ok and detail != previous:
            log.error(f"{name} check failed: {detail}")
            self._health_failure[side] = detail
        elif ok and previous is not None:
            log.info(f"{name} reachable again: {detail}")
            del self._health_failure[side]

    def _es_login_rejected(self, password) -> None:
        """Forget a password Elasticsearch rejected and stop the watch, so the
        next Start watch / Poll now / Export asks for the login again."""
        if password != self.values.get("es_password"):
            return  # the user has entered another one since
        self.values["es_password"] = None
        if self.watch.state != IDLE:
            self.watch.stop()
            self.schedules.stop()
        log.warning(f"{config.TOOL.server} rejected the login for {self.values.get('es_user')!r}; watch stopped. "
                    "Press Start watch or Poll now to enter the user and password again.")
        self._update_mode()
        self._update_actions()

    def _check_side(self, side: str, fn, *args, on_error=None) -> None:
        if side in self._health_running:  # the previous check is still waiting for its timeout
            return
        self._health_running.add(side)

        def report(ok, detail):
            self._health_running.discard(side)
            self._log_health_change(side, ok, detail)
            self._connection_status(side, ok, detail)
            if not ok and on_error:
                on_error(detail)

        run_in_background(fn, *args, on_done=lambda detail: report(True, detail),
                          on_error=lambda message: report(False, message))

    def _watch_changed(self, state: str, remaining: int) -> None:
        self.countdown_label.setText(format_countdown(state, remaining))
        self._update_mode()
        self._update_actions()

    def _update_mode(self) -> None:
        if self._closing:
            text = "Stopping before quitting…"
        elif self._current_job:
            text = f"{self._current_job}…"
        elif self.watch.state == WAITING:
            text = ""  # the countdown in the toolbar already says it
        elif self.watch.state == STOPPING:
            text = "Stopping…"
        else:
            text = "Idle"
        self.mode_label.setText(text)

    def _update_actions(self) -> None:
        state = self.watch.state
        polling = self._polls_outstanding > 0
        self.start_action.setEnabled(state == IDLE and not self._closing and not polling)
        self.stop_action.setEnabled(state != IDLE or self._busy)
        self.poll_action.setEnabled(state in (IDLE, WAITING) and not self._closing and not polling)
        for act in (self.export_action, self.launch_action, self.schedules_action, self.mappings_action,
                    self.hints_action, self.settings_action, self.presets_action):
            act.setEnabled(not self._closing)

    def _update_prefix_label(self) -> None:
        self.prefix_label.setText(f"Prefix {self.values['hunt_prefix']!r} · every {self.values['poll_interval']} s")
        self.hunts.set_hunt_prefix(self.values["hunt_prefix"])

    # ---- closing ------------------------------------------------------------

    def _force_close(self) -> None:
        """The cancelled job did not report back in time (a hung server): quit anyway."""
        if self._busy:
            log.warning("the running job did not stop in 15 s; quitting anyway")
            self._busy = False
            self.worker_stuck = True
            self.close()

    def closeEvent(self, event) -> None:
        if self._busy:
            if not self._closing:
                answer = QMessageBox.question(self, f"Quit {config.TOOL.name}",
                                              f"{self._current_job or 'A job'} is still running. Stop it and quit?")
                if answer != QMessageBox.StandardButton.Yes:
                    event.ignore()
                    return
                self._closing = True
                self.watch.stop()
                self.schedules.stop()
                self.worker.cancel()
                self._update_mode()
                self._update_actions()
                QTimer.singleShot(CLOSE_TIMEOUT_MS, self._force_close)
            event.ignore()  # closes for real once the cancelled job reports back
            return
        self.watch.stop()
        self.schedules.stop()
        self.health_timer.stop()
        log.removeHandler(self._log_handler)
        self.worker.cancel()
        self.thread.quit()
        if not self.thread.wait(200 if self.worker_stuck else 3000):
            self.worker_stuck = True
        event.accept()

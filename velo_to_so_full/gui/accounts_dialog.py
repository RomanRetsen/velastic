# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""The accounts window: collects the logons of the last 7 days from every
Windows computer, then shows accounts x computers as a heatmap, with what is
new compared with the baseline. What is where comes from accounts.py."""
import datetime
import time

from PyQt6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt, QTimer
from PyQt6.QtGui import QColor, QGuiApplication, QKeySequence, QPalette, QPen, QShortcut
from PyQt6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QHBoxLayout, QLabel, QMessageBox,
                             QPlainTextEdit, QProgressBar, QPushButton, QSplitter, QStackedWidget,
                             QStyledItemDelegate, QTableView, QVBoxLayout, QWidget)

import accounts
from account_baseline import BaselineError, add_to_baseline, clear_baseline, load_baseline
from gui.search import SearchBox, matches
from gui.style import COLORS, bold, colored, mono_font
from gui.tasks import run_in_background
from velastic_log import log
from velociraptor import ACCOUNTS_SECONDS

POLL_MS = 3000
FOLLOW_MS = 10_000  # between checks for late answers, once the table is shown
MIN_WAIT = 120  # seconds since the hunt's start: a computer that has just started needs time to connect
SEARCH_DELAY_MS = 250
HEAT_COLOR = "#4a90d9"
HEAT_RANGE = (0.08, 0.6)  # how much of it is mixed into the background; more would hide the numbers
LISTENING = " Computers that answer later are added by themselves."
STARTING, WAITING, LOADING = "starting", "waiting", "loading"


def heat_color(palette: QPalette, amount: float) -> QColor:
    """One hue over the table's own background, so it works on light and dark."""
    base, top = palette.color(QPalette.ColorRole.Base), QColor(HEAT_COLOR)
    share = HEAT_RANGE[0] + (HEAT_RANGE[1] - HEAT_RANGE[0]) * amount
    return QColor(*(round(t * share + b * (1 - share)) for t, b in zip(top.getRgb()[:3], base.getRgb()[:3])))


def _clock(seconds: float) -> str:
    return f"{int(seconds) // 60}:{int(seconds) % 60:02}"


class AccountsModel(QAbstractTableModel):
    def __init__(self, palette: QPalette):
        super().__init__()
        self._palette = palette
        self.table = accounts.Table([], [], {})
        self.snapshot, self.baseline, self._most = None, {}, 0

    def show(self, table, snapshot, baseline: dict) -> None:
        self.beginResetModel()
        self.table, self.snapshot, self.baseline = table, snapshot, baseline
        self._most = max((cell.count for cell in table.cells.values()), default=0)
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.table.accounts)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.table.computers)

    def key(self, index) -> tuple:
        return self.table.accounts[index.row()], self.table.computers[index.column()]

    def cell(self, index):
        return self.table.cells.get(self.key(index))

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return Qt.AlignmentFlag.AlignCenter
        cell = self.cell(index)
        if cell is None:
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            return cell.text
        if role == Qt.ItemDataRole.BackgroundRole:
            return heat_color(self._palette, accounts.heat(cell.count, self._most))
        if role == Qt.ItemDataRole.ToolTipRole:
            account, client_id = self.key(index)
            groups = {use.group for use in cell.uses}
            return "\n".join([f"{self.snapshot.labels[account]} on {self.snapshot.computers[client_id].name}"]
                             + [f"{title}: {sum(use.count for use in cell.uses if use.group == group):,}"
                                for group, title in accounts.GROUPS.items() if group in groups])
        return None

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        if orientation == Qt.Orientation.Vertical:
            return self.snapshot.labels[self.table.accounts[section]]
        client_id = self.table.computers[section]
        name = self.snapshot.computers[client_id].name
        return name if not self.baseline or client_id in self.baseline else f"{name}\n(not compared)"


class RoutesModel(QAbstractTableModel):
    """The list under the heatmap: who, how, from where, to where."""
    TITLES = ("Account", "Logon type", "Source (from)", "Target (logged on to)", "Logons", "Last", "New")
    SORT = Qt.ItemDataRole.UserRole

    def __init__(self):
        super().__init__()
        self.routes, self.snapshot = [], None

    def show(self, routes: list, snapshot) -> None:
        self.beginResetModel()
        self.routes, self.snapshot = routes, snapshot
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.routes)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.TITLES)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if role not in (Qt.ItemDataRole.DisplayRole, self.SORT):
            return None
        route, column = self.routes[index.row()], index.column()
        if role == self.SORT and column in (1, 4, 5):
            return (route.logon_type, route.count, route.last)[(1, 4, 5).index(column)]
        return (self.snapshot.labels[route.account], accounts.type_text(route.logon_type, route.outbound),
                route.source or "not recorded", self.snapshot.computers[route.client_id].name, f"{route.count:,}",
                accounts.when(route.last), "new" if route.new else "")[column]

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self.TITLES[section]
        return None


class NewFrame(QStyledItemDelegate):
    """A red frame around what is new; the cell also says "new"."""

    def paint(self, painter, option, index) -> None:
        super().paint(painter, option, index)
        cell = index.model().cell(index)
        if cell and cell.new:
            painter.save()
            painter.setPen(QPen(QColor(COLORS["error"]), 2))
            painter.drawRect(option.rect.adjusted(1, 1, -2, -2))
            painter.restore()


class AccountsDialog(QDialog):
    def __init__(self, lookups, baseline_path: str, parent=None):
        """`lookups` returns the current VeloLookups; its methods are called on
        background threads."""
        super().__init__(parent)
        self.setWindowTitle("Accounts (experimental): logons of the last 7 days")
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint)
        self.resize(1300, 750)
        self._lookups, self._baseline_path = lookups, baseline_path
        self._phase, self._hunt_id, self._started = "", None, 0.0
        self._progress_known = False
        self._loaded_ids = frozenset()  # the computers in the table
        self._note = ""
        self._selected = None
        self.snapshot, self.news, self.baseline = None, {}, {}
        self._poll_timer = QTimer(self)
        self._poll_timer.setSingleShot(True)  # started again by each answer, so checks never pile up
        self._poll_timer.setInterval(POLL_MS)
        self._poll_timer.timeout.connect(self._check)
        self._follow_timer = QTimer(self)
        self._follow_timer.setSingleShot(True)
        self._follow_timer.setInterval(FOLLOW_MS)
        self._follow_timer.timeout.connect(self._follow)

        self.pages = QStackedWidget()
        self.pages.addWidget(self._progress_page())
        self.pages.addWidget(self._message_page())
        self.pages.addWidget(self._result_page())
        box = QVBoxLayout(self)
        box.addWidget(self.pages)

    # ---- layout ----------------------------------------------------------------

    def _progress_page(self) -> QWidget:
        self.progress_label = QLabel()
        self.progress_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.progress_bar = QProgressBar()
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setToolTip("Stop the hunt and show what has arrived")
        self.cancel_button.setAutoDefault(False)
        self.cancel_button.clicked.connect(lambda: self._cancel())
        self.now_button = QPushButton("Show now")
        self.now_button.setToolTip("Show what has arrived; later answers are added by themselves")
        self.now_button.setAutoDefault(False)
        self.now_button.clicked.connect(lambda: self._load())
        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(self.now_button)
        buttons.addWidget(self.cancel_button)
        buttons.addStretch()
        page = QWidget()
        box = QVBoxLayout(page)
        box.addStretch()
        box.addWidget(self.progress_label)
        box.addWidget(self.progress_bar)
        box.addLayout(buttons)
        box.addStretch()
        box.setContentsMargins(120, 0, 120, 0)
        return page

    def _message_page(self) -> QWidget:
        self.message = QLabel()
        self.message.setWordWrap(True)
        self.message.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.retry_button = QPushButton("Try again")
        self.retry_button.setAutoDefault(False)
        self.retry_button.clicked.connect(lambda: self.collect(reuse=True))
        page = QWidget()
        box = QVBoxLayout(page)
        box.addStretch()
        box.addWidget(self.message)
        box.addWidget(self.retry_button, alignment=Qt.AlignmentFlag.AlignLeft)
        box.addStretch()
        box.setContentsMargins(120, 0, 120, 0)
        return page

    def _result_page(self) -> QWidget:
        self.search = SearchBox("Account, source or target computer")
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(SEARCH_DELAY_MS)
        self._search_timer.timeout.connect(self._draw)
        self.search.textChanged.connect(lambda _text: self._search_timer.start())
        self.group = QComboBox()
        self.group.addItem("All kinds", "")
        for group in (accounts.KEYBOARD, accounts.RDP, accounts.OTHER, accounts.NETWORK):
            self.group.addItem(accounts.GROUPS[group], group)
        self.group.currentIndexChanged.connect(lambda _index: self._draw())
        self.only_new = QCheckBox("Only changes")
        self.only_new.toggled.connect(lambda _on: self._draw())
        self.background = QCheckBox("Background logons")
        self.background.setToolTip("Service and batch logons, and network logons of a computer to itself")
        self.background.toggled.connect(lambda _on: self._draw())
        self.again_button = QPushButton("Collect again")
        self.again_button.setToolTip("Launch a new hunt that reads the Security log of every Windows computer")
        self.save_button = QPushButton("Save as baseline…")
        self.clear_button = QPushButton("Start over…")
        self.clear_button.setToolTip("Forget the baseline")
        self.expected_button = QPushButton("Mark as expected")
        self.expected_button.setToolTip("Add what is new in the selected cell to the baseline")
        self.again_button.clicked.connect(lambda: self.collect(reuse=False))
        self.save_button.clicked.connect(lambda: self._save())
        self.clear_button.clicked.connect(lambda: self._clear())
        self.expected_button.clicked.connect(lambda: self._mark_expected())
        top = QHBoxLayout()
        top.addWidget(self.search, 1)
        for widget in (self.group, self.only_new, self.background, self.again_button, self.save_button,
                       self.clear_button):
            top.addWidget(widget)
        for button in (self.again_button, self.save_button, self.clear_button, self.expected_button):
            button.setAutoDefault(False)

        self.model = AccountsModel(self.palette())
        self.view = QTableView()
        self.view.setModel(self.model)
        self.view.setItemDelegate(NewFrame(self.view))
        self.view.setSelectionMode(QAbstractItemView.SelectionMode.ContiguousSelection)
        self.view.horizontalHeader().setMinimumSectionSize(76)  # room for the frame around "12  new"
        self.view.selectionModel().currentChanged.connect(lambda index, _old: self._select(index))
        QShortcut(QKeySequence.StandardKey.Copy, self.view, self._copy_cells,
                  context=Qt.ShortcutContext.WidgetShortcut)
        self.routes = RoutesModel()
        self.sorted_routes = QSortFilterProxyModel()
        self.sorted_routes.setSourceModel(self.routes)
        self.sorted_routes.setSortRole(RoutesModel.SORT)
        self.list = QTableView()
        self.list.setModel(self.sorted_routes)
        self.list.setSortingEnabled(True)
        self.list.sortByColumn(-1, Qt.SortOrder.AscendingOrder)  # as delivered, until a title is clicked
        self.list.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.list.verticalHeader().hide()
        self.list.clicked.connect(lambda index: self._pick_route(index))
        QShortcut(QKeySequence.StandardKey.Copy, self.list, self._copy_routes,
                  context=Qt.ShortcutContext.WidgetShortcut)
        tables = QSplitter(Qt.Orientation.Vertical)
        for title, view in (("Number of logons. Rows: accounts. Columns: target, the computer that was logged on to.",
                             self.view), ("Where they came from:", self.list)):
            part = QWidget()
            part_box = QVBoxLayout(part)
            part_box.setContentsMargins(0, 0, 0, 0)
            part_box.addWidget(QLabel(title))
            part_box.addWidget(view)
            tables.addWidget(part)
        tables.setSizes([300, 300])
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setFont(mono_font())
        self.details.setPlaceholderText("Click a cell or a line to see its logon types, sources and days.")
        side = QWidget()
        side_box = QVBoxLayout(side)
        side_box.setContentsMargins(0, 0, 0, 0)
        side_box.addWidget(self.details)
        side_box.addWidget(self.expected_button)
        splitter = QSplitter()
        splitter.addWidget(tables)
        splitter.addWidget(side)
        splitter.setStretchFactor(0, 1)
        splitter.setSizes([940, 340])

        self.status = QLabel()
        self.status.setWordWrap(True)
        self.notes = QLabel()
        self.notes.setWordWrap(True)
        self.problem = bold(colored(QLabel(), "error"))
        self.problem.setWordWrap(True)
        page = QWidget()
        box = QVBoxLayout(page)
        box.setContentsMargins(0, 0, 0, 0)
        box.addLayout(top)
        box.addWidget(splitter, 1)
        for label in (self.status, self.notes, self.problem):
            box.addWidget(label)
        return page

    # ---- collecting --------------------------------------------------------------

    def collect(self, reuse: bool) -> None:
        """Start the hunt, or with `reuse` take a recent one; the table comes
        when the computers have answered, after 10 minutes, or on Cancel."""
        if self._phase:
            return
        self._phase, self._note, self._progress_known = STARTING, "", False
        self._follow_timer.stop()
        self._show_progress("Starting…")
        self.cancel_button.setEnabled(False)
        self.now_button.setEnabled(False)
        run_in_background(self._lookups().start_accounts, reuse, on_done=self._launched, on_error=self._failed)

    def _launched(self, hunt: tuple) -> None:
        self._hunt_id, age = hunt
        self._started = time.monotonic() - age
        self._phase = WAITING
        log.info(f"accounts: collecting logon events with hunt {self._hunt_id}")
        self.cancel_button.setEnabled(True)
        self._show_progress("Reading logon events…")
        self._check()

    def _check(self) -> None:
        if self._phase == WAITING:
            run_in_background(self._lookups().accounts_progress, self._hunt_id,
                              on_done=self._answered, on_error=self._check_failed)

    def _answered(self, progress) -> None:
        if self._phase != WAITING:  # cancelled meanwhile
            return
        answered, total = len(progress.answered), len(progress.answered) + len(progress.waiting)
        complete = answered and not progress.waiting
        if (complete and (not progress.offline or self._elapsed() >= MIN_WAIT)) or self._elapsed() >= ACCOUNTS_SECONDS:
            self._load()
            return
        self.now_button.setEnabled(answered > 0)
        self._progress_known = True
        self.progress_bar.setRange(0, total)
        self.progress_bar.setValue(answered)
        self._show_progress(
            f"{answered} of {total} online Windows computers have answered. Waiting until {_clock(MIN_WAIT)} for "
            "others that may still connect." if complete else
            f"Reading logon events… {answered} of {total} online Windows computers have answered.")
        self._poll_timer.start()

    def _check_failed(self, message: str) -> None:
        """One failed check doesn't end a wait of 10 minutes."""
        if self._phase != WAITING:
            return
        if self._elapsed() >= ACCOUNTS_SECONDS:
            self._failed(message)
            return
        self._show_progress(f"Could not check the progress, trying again: {message}")
        self._poll_timer.start()

    def _elapsed(self) -> float:
        return time.monotonic() - self._started

    def _cancel(self) -> None:
        if self._phase != WAITING:
            return
        self._poll_timer.stop()
        self._phase = LOADING
        self.cancel_button.setEnabled(False)
        self._show_progress("Stopping the hunt…")
        run_in_background(self._lookups().stop_hunt, self._hunt_id,
                          on_done=lambda _result: self._load(" Cancelled."), on_error=self._stop_failed)

    def _stop_failed(self, message: str) -> None:
        log.error(f"accounts: could not stop {self._hunt_id}: {message}")
        self._load(f" The hunt could not be stopped: {message}")

    def _load(self, note: str = "") -> None:
        self._phase, self._note = LOADING, note
        self._poll_timer.stop()
        self.cancel_button.setEnabled(False)
        self.now_button.setEnabled(False)
        self._show_progress("Counting the logons…")
        run_in_background(self._lookups().accounts, self._hunt_id, time.time() - self._elapsed(),
                          on_done=self._loaded, on_error=self._failed)

    def _follow(self) -> None:
        """After the table is shown: has another computer answered?"""
        hunt_id = self._hunt_id
        run_in_background(self._lookups().accounts_progress, hunt_id,
                          on_done=lambda progress: self._followed(hunt_id, progress),
                          on_error=lambda _message: self._followed(hunt_id, None))

    def _followed(self, hunt_id: str, progress) -> None:
        if self._phase or hunt_id != self._hunt_id:  # collecting again meanwhile
            return
        if progress and progress.answered - self._loaded_ids:
            log.info("accounts: another computer has answered, updating the table")
            run_in_background(self._lookups().accounts, hunt_id, self.snapshot.collected,
                              on_done=lambda snapshot: self._late(hunt_id, snapshot),
                              on_error=lambda _message: self._followed(hunt_id, None))
            return
        # New computers can join until the hunt expires; those that are reading by then have 10 minutes more.
        limit = ACCOUNTS_SECONDS * (2 if progress is None or progress.waiting else 1)
        if self._elapsed() < limit:
            self._follow_timer.start()
        elif self._note == LISTENING:
            self._note = ""
            self._show_status()

    def _late(self, hunt_id: str, snapshot) -> None:
        if not self._phase and hunt_id == self._hunt_id:
            self._show_result(snapshot)

    def _loaded(self, snapshot) -> None:
        self._phase, self._selected = "", None
        if not self._note and self._elapsed() < ACCOUNTS_SECONDS * (2 if snapshot.waiting else 1):
            self._note = LISTENING
        self._show_result(snapshot)

    def _show_result(self, snapshot) -> None:
        self.snapshot, self._loaded_ids = snapshot, frozenset(snapshot.computers)
        if self._note == LISTENING:
            self._follow_timer.start()
        problem = ""
        try:
            self.baseline = load_baseline(self._baseline_path)
        except BaselineError as exc:
            self.baseline, problem = {}, f"Baseline: {exc}"
        self._show_problem(problem)
        self.pages.setCurrentIndex(2)
        self._compare()

    def _failed(self, message: str) -> None:
        self._phase = ""
        log.error(f"accounts: {message}")
        if self.snapshot is None:
            self._show_message(f"Could not collect the logons: {message}")
        else:  # keep the last result
            self._show_problem(f"Could not collect again: {message}")
            self.pages.setCurrentIndex(2)

    def _show_progress(self, text: str) -> None:
        if self._phase == WAITING:
            text += f"\n{_clock(self._elapsed())} of at most {_clock(ACCOUNTS_SECONDS)}"
        self.progress_label.setText(text)
        if not self._progress_known:
            self.progress_bar.setRange(0, 0)  # busy
        self.pages.setCurrentIndex(0)

    def _show_message(self, text: str) -> None:
        self.message.setText(text)
        self.pages.setCurrentIndex(1)

    def _show_problem(self, text: str) -> None:
        self.problem.setText(text)
        self.problem.setVisible(bool(text))

    # ---- the table ---------------------------------------------------------------

    def _compare(self) -> None:
        self.news = accounts.compare(self.snapshot, self.baseline)
        hidden = accounts.count_new(self.snapshot, self.news)[1]
        self.background.setText("Background logons" + (f" ({hidden} new)" if hidden else ""))
        self.only_new.setEnabled(bool(self.baseline))
        if not self.baseline:
            self.only_new.setChecked(False)
        self.clear_button.setEnabled(bool(self.baseline))
        self._show_status()
        notes = accounts.notes(self.snapshot)
        self.notes.setText("\n".join(f"⚠ {note}" for note in notes))
        self.notes.setToolTip("\n".join(accounts.notes(self.snapshot, limit=10_000)))
        self.notes.setVisible(bool(notes))
        self._draw()

    def _show_status(self) -> None:
        self.status.setText(accounts.summary(self.snapshot, self.news, self.baseline) + self._note)

    def _draw(self) -> None:
        if self.snapshot is None:
            return
        query = self.search.text().strip()
        table = accounts.table(self.snapshot, self.news, self.group.currentData(), self.background.isChecked(),
                               self.only_new.isChecked(), lambda text: matches(query, text))
        selected = self._selected
        self.model.show(table, self.snapshot, self.baseline)
        self.view.resizeColumnsToContents()
        self.routes.show(accounts.routes(table, self.news), self.snapshot)
        self.list.resizeColumnsToContents()
        if selected in table.cells:
            self.view.setCurrentIndex(self.model.index(table.accounts.index(selected[0]),
                                                       table.computers.index(selected[1])))
        else:
            self._selected = None
        self._show_details()

    def _select(self, index) -> None:
        if index.isValid():
            self._selected = self.model.key(index) if self.model.cell(index) else None
            self._show_details()

    def _pick_route(self, index) -> None:
        """Show the cell a line of the list belongs to."""
        route = self.routes.routes[self.sorted_routes.mapToSource(index).row()]
        table = self.model.table
        self.view.setCurrentIndex(self.model.index(table.accounts.index(route.account),
                                                   table.computers.index(route.client_id)))

    def _show_details(self) -> None:
        text = (accounts.details(self.snapshot, self.news, self.baseline, *self._selected) if self._selected else "")
        self.details.setPlainText(text)
        self.expected_button.setVisible(bool(self._new_in_selection()))

    def _new_in_selection(self) -> set:
        """What the details call new, background included."""
        return {(use.client_id, use.combo) for use in self.snapshot.uses
                if (use.account, use.client_id) == self._selected and (use.client_id, use.combo) in self.news}

    def _copy_cells(self) -> None:
        """The selected cells with their headers, for a spreadsheet."""
        indexes = self.view.selectionModel().selectedIndexes()
        if not indexes:
            return
        rows, columns = sorted({i.row() for i in indexes}), sorted({i.column() for i in indexes})
        names = [self.snapshot.computers[self.model.table.computers[c]].name for c in columns]
        lines = ["\t".join(["", *names])]
        for row in rows:
            label = self.model.headerData(row, Qt.Orientation.Vertical)
            lines.append("\t".join([label, *(self.model.data(self.model.index(row, c)) or "" for c in columns)]))
        QGuiApplication.clipboard().setText("\n".join(lines))

    def _copy_routes(self) -> None:
        rows = sorted(index.row() for index in self.list.selectionModel().selectedRows())
        if rows:
            lines = [[self.sorted_routes.index(row, c).data() for c in range(len(RoutesModel.TITLES))] for row in rows]
            QGuiApplication.clipboard().setText("\n".join("\t".join(line) for line in [RoutesModel.TITLES, *lines]))

    # ---- the baseline --------------------------------------------------------------

    def _change_baseline(self, change, *args) -> None:
        try:
            self.baseline = change(self._baseline_path, *args)
        except (BaselineError, OSError) as exc:
            QMessageBox.warning(self, "Baseline not saved", str(exc))
            return
        self._show_problem("")
        self._compare()

    def _save(self) -> None:
        snapshot = self.snapshot  # a late answer may replace it while the question is open
        shown, background = accounts.count_new(self.snapshot, self.news)
        lines = ["Everything in this result becomes normal, background logons included.",
                 "If an attacker was active in these 7 days, that becomes normal too: review the list first."]
        if shown or background:
            lines.insert(0, f"This approves {shown} new and {background} new in the background.")
        lines += accounts.notes(snapshot)
        answer = QMessageBox.question(self, "Save as baseline", "\n\n".join(lines + ["Save it as baseline?"]))
        if answer == QMessageBox.StandardButton.Yes:
            self._change_baseline(add_to_baseline, snapshot, _today())

    def _mark_expected(self) -> None:
        self._change_baseline(add_to_baseline, self.snapshot, _today(), self._new_in_selection())

    def _clear(self) -> None:
        answer = QMessageBox.question(self, "Start over", "Forget the baseline of all computers? "
                                                          "This can't be undone.")
        if answer == QMessageBox.StandardButton.Yes:
            self._change_baseline(clear_baseline)


def _today() -> str:
    return datetime.date.today().isoformat()

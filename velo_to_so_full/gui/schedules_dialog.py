# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""Schedules…: the hunts watch mode launches periodically. Every change is
written to schedules.yaml at once; entries that are invalid are kept as they
are until they are edited or deleted."""
import datetime
import json

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (QAbstractItemView, QDialog, QDialogButtonBox, QFormLayout, QGridLayout, QHBoxLayout,
                             QHeaderView, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QTableWidget,
                             QTableWidgetItem, QVBoxLayout)

from gui.hunt_form import HuntForm
from gui.parameters_guide import EXAMPLE, guide_button
from gui.style import colored, mono_font, muted
from gui.tasks import run_in_background
from schedule import (ScheduleError, check_entries, expiry_warning, format_expires, load_schedule_state, next_run,
                      next_runs, parse_cron, parse_schedule, read_entries, spec_for, state_path, to_entry,
                      write_entries)
from velociraptor import describe_hunt_query

HINTS = [("0 * * * *", "every hour"), ("0 2 * * *", "daily at 02:00"),
         ("0 6,18 * * *", "twice a day, at 06:00 and 18:00"), ("0 2 * * 1-5", "weekdays at 02:00"),
         ("0 3 * * 0", "Sundays at 03:00")]


def parameters_from_json(text: str) -> tuple:
    """({artifact: {parameter: value}}, whether a whole request was given)
    from Velociraptor's "specs" list, or a request that contains one."""
    if not text.strip():
        return {}, False
    try:
        data = json.loads(text, strict=False)  # strict would reject a tab inside a value
        whole = isinstance(data, dict)
        if whole:
            data = data.get("start_request", data)["specs"]
        return {spec["artifact"]: {item["key"]: item.get("value", "") for item in spec["parameters"].get("env") or []}
                for spec in data}, whole
    except json.JSONDecodeError as exc:
        raise ValueError(f"mistake in the parameters: line {exc.lineno}: {exc.msg}. Check the quotes, commas and "
                         "brackets there and on the line above") from None
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError(f"the parameters are not Velociraptor's specs JSON: {type(exc).__name__}: {exc}") from None


def parameters_to_json(parameters: dict) -> str:
    """The same specs, one parameter per line."""
    specs = []
    for artifact, params in parameters.items():
        env = ",\n".join("    " + json.dumps({"key": str(k), "value": v}, default=str, ensure_ascii=False)
                         for k, v in params.items())
        specs.append(f'{{"artifact": {json.dumps(artifact)},\n  "parameters": {{"env": [\n{env}]}}}}')
    return f"[{', '.join(specs)}]" if specs else ""


class ScheduleDialog(QDialog):
    def __init__(self, entry, taken_names, mapped_artifacts, hunt_prefix: str, lookups, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Edit schedule" if entry else "Add schedule")
        self.setMinimumSize(1080, 760)
        self.taken = set(taken_names)
        self.hunt_prefix = hunt_prefix
        self.lookups = lookups
        self._known = {}  # artifact -> its parameter names, once read from the server
        entry = entry if isinstance(entry, dict) else {}
        self._enabled = entry.get("enabled") is not False

        self.name = QLineEdit(str(entry.get("name") or ""))
        self.name.setPlaceholderText("letters, digits, _ . -")
        self.cron = QLineEdit(str(entry.get("cron") or "0 2 * * *"))
        self.cron.setFont(mono_font())
        self.next_runs = muted(QLabel())
        self.next_runs.setWordWrap(True)
        self.hunt_form = HuntForm(mapped_artifacts, lookups, self)
        self.parameters = QPlainTextEdit()
        self.parameters.setFont(mono_font())
        self.parameters.setPlaceholderText("Example (not used until you type or paste):\n" + EXAMPLE)
        self.show_parameters = QPushButton("Show parameters")
        self.show_parameters.setToolTip("List the selected artifacts' parameters and defaults")
        self.show_parameters.clicked.connect(self._load_parameters)
        self.available = QPlainTextEdit()
        self.available.setReadOnly(True)
        self.available.hide()
        self._fill(entry)

        form = QFormLayout()
        form.addRow("Name", self.name)
        form.addRow("Times (cron)", self.cron)
        form.addRow("", self.next_runs)
        form.addRow("Artifacts", self.hunt_form.artifact_box)
        self.hunt_form.add_target_rows(form)
        right = QVBoxLayout()
        right.addWidget(QLabel("Parameters (Velociraptor's specs JSON; a whole pasted request works too)"))
        right.addWidget(self.parameters, 3)
        right.addWidget(muted(QLabel("{now} is the scheduled time in UTC; {now-12h} is 12 hours earlier "
                                     "(m, h, d, w).")))
        self.guide_button = guide_button(self)
        parameter_buttons = QHBoxLayout()
        parameter_buttons.addWidget(self.show_parameters, 1)
        parameter_buttons.addWidget(self.guide_button, 1)
        right.addLayout(parameter_buttons)
        right.addWidget(self.available, 2)
        columns = QHBoxLayout()
        columns.addLayout(form, 1)
        columns.addLayout(right, 1)

        self.warning = colored(QLabel(), "warning")
        self.warning.setWordWrap(True)
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setFont(mono_font())
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        self.save_button = buttons.button(QDialogButtonBox.StandardButton.Save)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        hints = QGridLayout()
        self.hint_buttons = []
        for row, (cron, meaning) in enumerate(HINTS):
            button = QPushButton(cron)
            button.setFont(mono_font())
            button.setAutoDefault(False)
            button.clicked.connect(lambda _checked, text=cron: self.cron.setText(text))
            self.hint_buttons.append(button)
            hints.addWidget(button, row, 0)
            hints.addWidget(muted(QLabel(meaning)), row, 1)
        hints.setColumnStretch(1, 1)

        layout = QVBoxLayout(self)
        layout.addLayout(columns, 3)
        layout.addWidget(self.warning)
        layout.addWidget(QLabel("VQL of the next run"))
        layout.addWidget(self.preview, 1)
        layout.addWidget(muted(QLabel("Popular times (minute hour day-of-month month day-of-week, local time); "
                                      "click to use:")))
        layout.addLayout(hints)
        layout.addWidget(buttons)
        for signal in (self.name.textChanged, self.cron.textChanged, self.parameters.textChanged,
                       self.hunt_form.changed):
            signal.connect(self._refresh)
        self._refresh()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        QTimer.singleShot(0, self.hunt_form.scroll_to_checked)  # once the list has its size

    def _fill(self, entry: dict) -> None:
        """As much of the entry as can be shown, so an invalid one can be repaired."""
        def names(key):
            value = entry.get(key)
            return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []

        self.hunt_form.set_target(names("artifacts"), entry.get("os") or "", names("include_labels"),
                                  names("exclude_labels"))
        params = entry.get("parameters")
        if isinstance(params, dict):
            self.parameters.setPlainText(parameters_to_json({a: p for a, p in params.items() if isinstance(p, dict)}))
        try:
            probe = parse_schedule({"name": "x", "cron": "0 0 * * *", "artifacts": ["x"],
                                    "expires": entry.get("expires", "1h")})
            self.hunt_form.set_expires(probe.expires_seconds)
        except ValueError:
            pass  # keep the default

    def entry(self) -> dict:
        """The entry for the file; raises ValueError while it is not valid."""
        parameters, _whole = parameters_from_json(self.parameters.toPlainText())
        include_labels, exclude_labels = self.hunt_form.labels()
        schedule = parse_schedule({
            "name": self.name.text().strip(), "enabled": self._enabled, "cron": " ".join(self.cron.text().split()),
            "artifacts": self.hunt_form.checked(), "parameters": parameters, "os": self.hunt_form.os(),
            "include_labels": include_labels, "exclude_labels": exclude_labels,
            "expires": format_expires(self.hunt_form.expires_seconds())})
        if schedule.name in self.taken:
            raise ValueError("another schedule has the same name")
        return to_entry(schedule)

    def _refresh(self, *_args) -> None:
        now = datetime.datetime.now()
        try:
            runs = next_runs(parse_cron(self.cron.text()), now, 5)
            self.next_runs.setText("Next: " + ", ".join(f"{when:%a %b %d %H:%M}" for when in runs))
        except ValueError as exc:
            self.next_runs.setText(str(exc))
        warnings = []
        try:
            schedule = parse_schedule(self.entry())
            when = next_run(parse_cron(schedule.cron), now)
            text, ok = describe_hunt_query(spec_for(schedule, when, self.hunt_prefix)), True
            warnings.append(expiry_warning(schedule))
            if parameters_from_json(self.parameters.toPlainText())[1]:
                warnings.append("Only the specs of the pasted request are used; set the rest in this form.")
            warnings += [f"{artifact} has no parameter {key}" for artifact, params in schedule.parameters.items()
                         if artifact in self._known for key in params if key not in self._known[artifact]]
        except ValueError as exc:
            text, ok = f"Not ready: {exc}", False
        self.warning.setText("\n".join(w for w in warnings if w))
        self.preview.setPlainText(text)
        self.save_button.setEnabled(ok)

    def _load_parameters(self) -> None:
        artifacts = self.hunt_form.checked()
        self.available.show()
        if not artifacts:
            self.available.setPlainText("Select an artifact first.")
            return
        self.available.setPlainText("Reading the parameters from the server…")
        run_in_background(self.lookups.parameters, artifacts, on_done=self._show_available,
                          on_error=lambda message: self.available.setPlainText(f"Could not read them: {message}"))

    def _show_available(self, found: dict) -> None:
        self._known = {artifact: {name for name, _d, _t in params} for artifact, params in found.items()}
        lines = []
        for artifact, params in found.items():
            lines.append(artifact)
            lines += [f"  {name} = {default!r}   {text}".rstrip() for name, default, text in params] or ["  (none)"]
        self.available.setPlainText("\n".join(lines))
        self._refresh()


class SchedulesDialog(QDialog):
    saved = pyqtSignal()
    ON, NAME, CRON, NEXT, LAST, PROBLEM = range(6)

    def __init__(self, path: str, mapped_artifacts, hunt_prefix: str, lookups, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Schedules")
        self.setMinimumSize(900, 420)
        self.path = path
        self._dialog_args = (mapped_artifacts, hunt_prefix, lookups)
        self.entries = []

        intro = muted(QLabel(f"Launched only while watch mode is on. Saved in {path}"))
        self.error = colored(QLabel(), "error")
        self.error.setWordWrap(True)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["On", "Name", "Times", "Next run", "Last hunt", "Problem"])
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.itemChanged.connect(self._toggled)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        self.table.itemDoubleClicked.connect(lambda item: item.column() != self.ON and self._edit())
        self.quotes_hint = colored(QLabel('Editing schedules.yaml by hand? Placeholders and dates need quotes in '
                                          'the YAML file, e.g. StartDate: "{now-12h}"'), "error")
        self.quotes_hint.setWordWrap(True)

        self.add_button, self.edit_button = QPushButton("Add…"), QPushButton("Edit…")
        self.delete_button, close_button = QPushButton("Delete"), QPushButton("Close")
        self.add_button.clicked.connect(self._add)
        self.edit_button.clicked.connect(self._edit)
        self.delete_button.clicked.connect(self._delete)
        close_button.clicked.connect(self.accept)
        row = QHBoxLayout()
        for button in (self.add_button, self.edit_button, self.delete_button):
            row.addWidget(button)
        self.guide_button = guide_button(self)
        row.addWidget(self.guide_button)
        row.addStretch(1)
        row.addWidget(close_button)

        layout = QVBoxLayout(self)
        for widget in (intro, self.error):
            layout.addWidget(widget)
        layout.addWidget(self.table, 1)
        layout.addWidget(self.quotes_hint)
        layout.addLayout(row)
        self._load()

    def _load(self) -> None:
        self.error.hide()
        self.readable = True
        try:
            self.entries = read_entries(self.path)
        except ScheduleError as exc:  # saving now would destroy what is in the file
            self.entries, self.readable = [], False
            self.error.setText(f"{exc}\nFix the file in a text editor, then open this window again.")
            self.error.show()
        now, state = datetime.datetime.now(), load_schedule_state(state_path(self.path))
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.entries))
        for row, (label, schedule, error) in enumerate(check_entries(self.entries)):
            on = QTableWidgetItem()
            if schedule:
                on.setFlags(on.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                on.setCheckState(Qt.CheckState.Checked if schedule.enabled else Qt.CheckState.Unchecked)
            self.table.setItem(row, self.ON, on)
            when = next_run(parse_cron(schedule.cron), now) if schedule and schedule.enabled else None
            texts = {self.NAME: label, self.CRON: schedule.cron if schedule else "",
                     self.NEXT: f"{when:%a %b %d %H:%M}" if when else "",
                     self.LAST: str(state.get(label, {}).get("hunt_id", "")),
                     self.PROBLEM: error or expiry_warning(schedule)}
            for column, text in texts.items():
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                self.table.setItem(row, column, item)
        self.table.blockSignals(False)
        self._update_buttons()

    def _update_buttons(self) -> None:
        self.add_button.setEnabled(self.readable)
        for button in (self.edit_button, self.delete_button):
            button.setEnabled(bool(self.table.selectedItems()))

    def _save(self, entries: list) -> None:
        try:
            write_entries(self.path, entries)
        except OSError as exc:
            QMessageBox.warning(self, "Schedules not saved", str(exc))
        self._load()
        self.saved.emit()

    def _toggled(self, item) -> None:
        if item.column() == self.ON:
            entries = list(self.entries)
            entries[item.row()] = {**entries[item.row()], "enabled": item.checkState() == Qt.CheckState.Checked}
            self._save(entries)

    def _open(self, row) -> None:
        others = [entry for i, entry in enumerate(self.entries) if i != row]
        taken = [entry["name"] for entry in others if isinstance(entry, dict) and isinstance(entry.get("name"), str)]
        dialog = ScheduleDialog(self.entries[row] if row is not None else None, taken, *self._dialog_args, self)
        entry = dialog.entry() if dialog.exec() else None
        dialog.deleteLater()
        if entry is None:
            return
        entries = list(self.entries)
        if row is None:
            entries.append(entry)
        else:
            entries[row] = entry
        self._save(entries)

    def _add(self) -> None:
        self._open(None)

    def _edit(self) -> None:
        if self.table.selectedItems():
            self._open(self.table.currentRow())

    def _delete(self) -> None:
        row = self.table.currentRow()
        name = self.table.item(row, self.NAME).text()
        if QMessageBox.question(self, "Delete schedule", f"Delete schedule {name}?") == QMessageBox.StandardButton.Yes:
            self._save(self.entries[:row] + self.entries[row + 1:])

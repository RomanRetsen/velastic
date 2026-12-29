# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""Mappings dialog: view, add, edit and delete per-artifact mapping files.
Fields can be picked from sample rows of a finished hunt: every field of the
sample (nested ones as dotted paths) is listed, with the ECS target and type
ecs_hints.yaml suggests. A field it doesn't know gets a blank, highlighted
target. Tick the ones to index; in a new mapping the suggested ones are. Saving validates exactly as the
exporter does when it loads the files."""
import json

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QBrush, QColor
from PyQt6.QtWidgets import (QAbstractItemView, QComboBox, QCompleter, QDialog, QDialogButtonBox, QHBoxLayout,
                             QHeaderView, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton,
                             QStyledItemDelegate, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

from ecs_hints import DEFAULT_HINTS_PATH, load_hints_or_none, suggest
from gui.search import PickDialog, SearchCombo
from gui.style import COLORS, colored, mono_font, muted
from gui.tasks import run_in_background
from mappings import (MAPPING_NAME_RE, VALID_TYPES, MappingError, delete_mapping, existing_header,
                      has_inner_comments, mapping_names, mapping_path, mapping_to_yaml, read_mapping, sample_fields,
                      save_mapping, suggest_type, targets_of, type_changes, validate_fields)
from velastic_log import log

COL_USE, COL_SOURCE, COL_TARGET, COL_TYPE, COL_LOWER, COL_OPTIONAL, COL_SAMPLE = range(7)
SAMPLE_CHARS = 80
_NO_SAMPLE = object()
COMMENTS_WARNING = "Comments inside the fields list are not kept when saving."


def sample_text(value) -> str:
    if value is _NO_SAMPLE:
        return ""
    text = value if isinstance(value, str) else json.dumps(value, default=str)
    return text if len(text) <= SAMPLE_CHARS else text[:SAMPLE_CHARS - 1] + "…"


def target_text(target) -> str:
    return ", ".join(target) if isinstance(target, list) else target


def parse_target(text: str):
    parts = [part.strip() for part in text.split(",") if part.strip()]
    return parts[0] if len(parts) == 1 else parts


class _TargetDelegate(QStyledItemDelegate):
    """Target cells offer the targets already used by other mappings."""

    def __init__(self, targets, parent):
        super().__init__(parent)
        self.targets = targets

    def createEditor(self, parent, option, index):
        editor = QLineEdit(parent)
        completer = QCompleter(self.targets, editor)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        editor.setCompleter(completer)
        return editor


class MappingsDialog(QDialog):
    rollover_requested = pyqtSignal(str)

    def __init__(self, mappings_dir: str, lookups, parent=None, artifact: str | None = None, hunt_id: str | None = None,
                 hints_path: str = DEFAULT_HINTS_PATH):
        """`artifact` and `hunt_id`: open on the mapping of that artifact, with
        sample rows of that hunt."""
        super().__init__(parent)
        self.setWindowTitle("Mappings")
        self.setMinimumSize(900, 600)
        self.mappings_dir = mappings_dir
        self.lookups = lookups
        self._hints = load_hints_or_none(hints_path)
        self._sample_hunt = hunt_id   # fetched once the hunts are listed
        self._hunts = None            # [(hunt_id, description, artifacts)] once loaded
        self._server_artifacts = []
        self._descriptions = {}       # artifact -> description, once read from the server
        self._saved = {}              # artifact -> mapping as on disk
        self._current = None
        self._dirty = False
        self._invalid = set()         # artifacts whose file could not be parsed when loaded
        self._inner_comments = set()  # artifacts whose file has comments that saving would drop

        self.artifact_combo = SearchCombo("Mapping for artifact", self._description)
        self.artifact_combo.setMinimumContentsLength(32)
        self.artifact_combo.currentTextChanged.connect(self._switch)
        new_button = QPushButton("New…")
        new_button.clicked.connect(self._new_dialog)
        self.delete_button = QPushButton("Delete")
        self.delete_button.clicked.connect(self._delete)
        top = QHBoxLayout()
        top.addWidget(QLabel("Mapping for artifact"))
        top.addWidget(self.artifact_combo, 1)
        top.addWidget(new_button)
        top.addWidget(self.delete_button)

        self.hunt_combo = SearchCombo("Sample from hunt")
        self.hunt_combo.setMinimumContentsLength(32)
        self.fetch_button = QPushButton("Fetch sample rows")
        self.fetch_button.setEnabled(False)
        self.fetch_button.clicked.connect(self._fetch)
        sample_row = QHBoxLayout()
        sample_row.addWidget(QLabel("Sample from hunt"))
        sample_row.addWidget(self.hunt_combo, 1)
        sample_row.addWidget(self.fetch_button)
        self.sample_status = muted(QLabel("Loading finished hunts…"))

        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["Use", "Source field", "Target field", "Type", "Lowercase",
                                              "Optional", "Sample value"])
        header = self.table.horizontalHeader()
        for column, mode in ((COL_USE, QHeaderView.ResizeMode.ResizeToContents),
                             (COL_SOURCE, QHeaderView.ResizeMode.ResizeToContents),
                             (COL_TARGET, QHeaderView.ResizeMode.Stretch),
                             (COL_TYPE, QHeaderView.ResizeMode.ResizeToContents),
                             (COL_LOWER, QHeaderView.ResizeMode.ResizeToContents),
                             (COL_OPTIONAL, QHeaderView.ResizeMode.ResizeToContents),
                             (COL_SAMPLE, QHeaderView.ResizeMode.Stretch)):
            header.setSectionResizeMode(column, mode)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setItemDelegateForColumn(COL_TARGET, _TargetDelegate(self._known_targets(), self.table))
        self.table.itemChanged.connect(self._changed)
        add_button = QPushButton("Add field")
        add_button.clicked.connect(lambda: self.add_field_row("", "", "keyword"))
        remove_button = QPushButton("Remove selected")
        remove_button.clicked.connect(self._remove_selected)
        hint = muted(QLabel("Tick the fields to index. A highlighted target has no ECS suggestion: enter one. "
                            "Several targets: separate with commas. Type object copies a whole dictionary. "
                            "Lowercase (keyword and text only) indexes the value in lower case. "
                            "Optional: don't warn when the results lack this field."))
        hint.setWordWrap(True)
        table_buttons = QHBoxLayout()
        table_buttons.addWidget(add_button)
        table_buttons.addWidget(remove_button)
        table_buttons.addWidget(hint, 1)
        fields_page = QWidget()
        fields_layout = QVBoxLayout(fields_page)
        fields_layout.addWidget(self.table, 1)
        fields_layout.addLayout(table_buttons)

        self.yaml_view = QPlainTextEdit()
        self.yaml_view.setReadOnly(True)
        self.yaml_view.setFont(mono_font())
        tabs = QTabWidget()
        tabs.addTab(fields_page, "Fields")
        tabs.addTab(self.yaml_view, "YAML preview")

        self.message = QLabel()
        self.message.setWordWrap(True)
        self.rollover_button = QPushButton("Roll over now")
        self.rollover_button.hide()
        self.rollover_button.clicked.connect(self._rollover)
        message_row = QHBoxLayout()
        message_row.addWidget(self.message, 1)
        message_row.addWidget(self.rollover_button)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Close)
        self.save_button = buttons.button(QDialogButtonBox.StandardButton.Save)
        self.save_button.clicked.connect(self._save)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addLayout(sample_row)
        layout.addWidget(self.sample_status)
        layout.addWidget(tabs, 1)
        layout.addLayout(message_row)
        layout.addWidget(buttons)

        self._reload_artifacts()
        if artifact:
            self.start_new_mapping(artifact)
        run_in_background(lookups.finished_hunts, on_done=self._hunts_loaded,
                          on_error=lambda message: self.sample_status.setText(f"Could not list hunts: {message}"))
        run_in_background(lookups.mappable_names, on_done=self._artifacts_loaded, on_error=lambda _message: None)
        run_in_background(lambda: self.lookups.descriptions(), on_done=self._descriptions_loaded,
                          on_error=lambda _message: None)

    # ---- public helpers (also used by tests) ------------------------------

    def start_new_mapping(self, name: str) -> bool:
        if not MAPPING_NAME_RE.fullmatch(name):
            self._say(f"{name!r} is not a valid artifact name.", "error")
            return False
        if not self._confirm_discard():
            return False
        if name not in mapping_names(self.mappings_dir) and self.artifact_combo.findText(name) == -1:
            self.artifact_combo.blockSignals(True)
            self.artifact_combo.addItem(name)
            self.artifact_combo.blockSignals(False)
        self.artifact_combo.blockSignals(True)
        self.artifact_combo.setCurrentText(name)
        self.artifact_combo.blockSignals(False)
        self._load(name)
        if not self._saved.get(name):
            self._say("New mapping: fetch sample rows or add fields, then Save.", None)
        return True

    def add_field_row(self, source: str, target: str, field_type: str, lowercase: bool = False,
                      optional: bool = False) -> None:
        self.table.blockSignals(True)
        self._insert_row(source, target, field_type, _NO_SAMPLE, True, lowercase, optional)
        self.table.blockSignals(False)
        self._changed()

    def row_values(self, row: int) -> tuple:
        return (self.table.item(row, COL_USE).checkState() == Qt.CheckState.Checked,
                self.table.item(row, COL_SOURCE).text(),
                self.table.item(row, COL_TARGET).text(),
                self.table.cellWidget(row, COL_TYPE).currentText(),
                self.table.item(row, COL_LOWER).checkState() == Qt.CheckState.Checked,
                self.table.item(row, COL_OPTIONAL).checkState() == Qt.CheckState.Checked,
                self.table.item(row, COL_SAMPLE).text())

    # ---- loading ------------------------------------------------------------

    def _known_targets(self) -> list:
        targets = set()
        for name in mapping_names(self.mappings_dir):
            try:
                for spec in read_mapping(self.mappings_dir, name).values():
                    targets.update(targets_of(spec))
            except MappingError:
                continue
        return sorted(targets)

    def _reload_artifacts(self, select: str | None = None) -> None:
        names = mapping_names(self.mappings_dir)
        target = select if select in names else (names[0] if names else None)
        self.artifact_combo.blockSignals(True)
        self.artifact_combo.clear()
        self.artifact_combo.addItems(names)
        if target:
            self.artifact_combo.setCurrentText(target)
        self.artifact_combo.blockSignals(False)
        self._load(target)

    def _switch(self, name: str) -> None:
        if name == self._current:
            return
        if not self._confirm_discard():
            self.artifact_combo.blockSignals(True)
            self.artifact_combo.setCurrentText(self._current or "")
            self.artifact_combo.blockSignals(False)
            return
        self._load(name)

    def _load(self, name) -> None:
        self._current = name or None
        self.rollover_button.hide()
        error = None
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        exists = bool(name) and mapping_path(self.mappings_dir, name).exists()
        self._invalid.discard(name)
        self._inner_comments.discard(name)
        if exists:
            try:
                mapping = read_mapping(self.mappings_dir, name)
            except MappingError as exc:
                mapping, error = {}, str(exc)
                self._invalid.add(name)
            if has_inner_comments(mapping_path(self.mappings_dir, name)):
                self._inner_comments.add(name)
            for source, spec in mapping.items():
                self._insert_row(source, target_text(spec["target"]), spec["type"], _NO_SAMPLE, True,
                                 spec.get("lowercase", False), spec.get("optional", False))
            self._saved[name] = mapping
        elif name:
            self._saved[name] = {}
        self.table.blockSignals(False)
        self._dirty = False
        self.delete_button.setEnabled(exists)
        self._fill_hunts()
        self._refresh()
        if error:
            self._say(f"This file is invalid and is not used by the exporter: {error}", "error")
        elif name in self._inner_comments:
            self._say(f"{name}.yaml has comments inside its fields list. {COMMENTS_WARNING}", "warning")

    @staticmethod
    def _check_item(checked: bool) -> QTableWidgetItem:
        item = QTableWidgetItem()
        item.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
        item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
        return item

    def _insert_row(self, source, target, field_type, sample, use: bool, lowercase: bool = False,
                    optional: bool = False) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        self.table.setItem(row, COL_USE, self._check_item(use))
        self.table.setItem(row, COL_SOURCE, QTableWidgetItem(source))
        self.table.setItem(row, COL_TARGET, QTableWidgetItem(target))
        self._mark_target(row)
        type_combo = QComboBox()
        type_combo.addItems(VALID_TYPES)
        type_combo.setCurrentText(field_type)
        type_combo.currentTextChanged.connect(self._changed)
        self.table.setCellWidget(row, COL_TYPE, type_combo)
        self.table.setItem(row, COL_LOWER, self._check_item(lowercase))
        self.table.setItem(row, COL_OPTIONAL, self._check_item(optional))
        sample_item = QTableWidgetItem(sample_text(sample))
        sample_item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
        if sample is not _NO_SAMPLE:
            sample_item.setToolTip(json.dumps(sample, default=str, indent=2)[:2000])
        self.table.setItem(row, COL_SAMPLE, sample_item)

    def _mark_target(self, row: int) -> None:
        """Highlight a blank target; call with the table's signals blocked."""
        item = self.table.item(row, COL_TARGET)
        if item.text().strip():
            item.setBackground(QBrush())
            item.setToolTip("")
        else:
            amber = QColor(COLORS["warning"])
            amber.setAlpha(90)
            item.setBackground(amber)
            item.setToolTip("No ECS suggestion: enter a target")

    def _remove_selected(self) -> None:
        rows = sorted({index.row() for index in self.table.selectedIndexes()}, reverse=True)
        for row in rows:
            self.table.removeRow(row)
        if rows:
            self._changed()

    # ---- hunts and samples ----------------------------------------------

    def _hunts_loaded(self, hunts) -> None:
        self._hunts = hunts
        self._fill_hunts()
        index = self.hunt_combo.findData(self._sample_hunt) if self._sample_hunt else -1
        self._sample_hunt = None
        if index >= 0:
            self.hunt_combo.setCurrentIndex(index)
            self._fetch()

    def _artifacts_loaded(self, names) -> None:
        self._server_artifacts = names

    def _descriptions_loaded(self, descriptions: dict) -> None:
        self._descriptions = descriptions

    def _description(self, name: str) -> str:
        return self._descriptions.get(name.split("/", 1)[0], "")

    def _fill_hunts(self) -> None:
        self.hunt_combo.clear()
        if self._hunts is None or not self._current:
            self.fetch_button.setEnabled(False)
            return
        # A source's mapping (Artifact/Source) samples the hunts that collected its artifact.
        artifact = self._current.split("/", 1)[0]
        matching = [(hunt_id, description) for hunt_id, description, artifacts in self._hunts
                    if artifact in artifacts]
        for hunt_id, description in matching:
            self.hunt_combo.addItem(f"{hunt_id}   {description}", hunt_id)
        self.fetch_button.setEnabled(bool(matching))
        self.sample_status.setText(f"{len(matching)} finished hunts collected {self._current}" if matching
                                   else f"No finished hunt has collected {self._current} yet")

    def _fetch(self) -> None:
        hunt_id, artifact = self.hunt_combo.currentData(), self._current
        self.fetch_button.setEnabled(False)
        self.sample_status.setText(f"Fetching sample rows of {artifact} from {hunt_id}…")
        run_in_background(self.lookups.sample_rows, hunt_id, artifact,
                          on_done=lambda rows: self._show_samples(artifact, rows), on_error=self._fetch_failed)

    def _fetch_failed(self, message: str) -> None:
        self.fetch_button.setEnabled(True)
        self.sample_status.setText(f"Could not fetch sample rows: {message}")

    def _show_samples(self, artifact: str, rows) -> None:
        self.fetch_button.setEnabled(self.hunt_combo.count() > 0)  # the combo lists the current artifact's hunts
        if artifact != self._current:
            return
        if not rows:
            self.sample_status.setText(f"That hunt has no rows for {artifact}.")
            return
        rows_by_source = {self.table.item(r, COL_SOURCE).text(): r for r in range(self.table.rowCount())}
        added = suggested = 0
        new_mapping = not self._saved.get(artifact)
        self.table.blockSignals(True)
        for path, value in sample_fields(rows).items():
            row = rows_by_source.get(path)
            if row is not None:
                self.table.item(row, COL_SAMPLE).setText(sample_text(value))
                continue
            target, field_type = suggest(self._hints, artifact, path, value) or ("", suggest_type(value))
            tick = bool(target) and new_mapping and not self._target_taken(target)
            self._insert_row(path, target, field_type, value, tick)
            added += 1
            suggested += bool(target)
            self._dirty = self._dirty or tick
        self.table.blockSignals(False)
        self.sample_status.setText(f"{len(rows)} sample rows: {added} more fields listed, {suggested} with an ECS "
                                   f"suggestion{' (ticked)' if new_mapping and suggested else ''}.")
        self._refresh()

    # ---- editing, validation, saving --------------------------------------

    def _fields(self) -> tuple:
        fields, errors = {}, []
        for row in range(self.table.rowCount()):
            if self.table.item(row, COL_USE).checkState() != Qt.CheckState.Checked:
                continue
            source = self.table.item(row, COL_SOURCE).text().strip()
            if not source:
                errors.append(f"Row {row + 1}: the source field is empty.")
                continue
            if source in fields:
                errors.append(f"{source} is listed twice.")
                continue
            if not self.table.item(row, COL_TARGET).text().strip():
                errors.append(f"{source}: enter a target field, or untick it.")
                continue
            fields[source] = {"target": parse_target(self.table.item(row, COL_TARGET).text()),
                              "type": self.table.cellWidget(row, COL_TYPE).currentText()}
            if self.table.item(row, COL_LOWER).checkState() == Qt.CheckState.Checked:
                fields[source]["lowercase"] = True
            if self.table.item(row, COL_OPTIONAL).checkState() == Qt.CheckState.Checked:
                fields[source]["optional"] = True
        return fields, errors

    def _changed(self, *args) -> None:
        self._dirty = True
        unticked = []
        item = args[0] if args and isinstance(args[0], QTableWidgetItem) else None
        if item is not None and item.column() == COL_TARGET:
            self.table.blockSignals(True)
            self._mark_target(item.row())
            self.table.blockSignals(False)
        if item is not None and item.column() == COL_USE and item.checkState() == Qt.CheckState.Checked:
            unticked = self._untick_overlapping(item.row())
        self._refresh()
        if unticked and self.save_button.isEnabled():
            source = self.table.item(item.row(), COL_SOURCE).text()
            self._say(f"Unticked {', '.join(unticked)}: {source} replaces {'them' if len(unticked) > 1 else 'it'}. "
                      "A dictionary is indexed either whole (type object, every subfield as keyword) or by its "
                      "subfields (each with its own type), not both.", "warning")

    def _row_targets(self, row: int) -> list:
        target = parse_target(self.table.item(row, COL_TARGET).text())
        return target if isinstance(target, list) else [target]

    def _target_taken(self, target: str) -> bool:
        """True if a ticked row writes to the target, inside it or around it."""
        return any(t == target or t.startswith(target + ".") or target.startswith(t + ".")
                   for row in range(self.table.rowCount())
                   if self.table.item(row, COL_USE).checkState() == Qt.CheckState.Checked
                   for t in self._row_targets(row) if t)

    def _untick_overlapping(self, row: int) -> list:
        """Untick the other ticked rows whose target lies inside this row's
        target or contains it (a dictionary and its own subfields); return
        their source names."""
        mine = [t for t in self._row_targets(row) if t]
        unticked = []
        self.table.blockSignals(True)
        for other in range(self.table.rowCount()):
            use = self.table.item(other, COL_USE)
            if other == row or use.checkState() != Qt.CheckState.Checked:
                continue
            if any(a.startswith(b + ".") or b.startswith(a + ".")
                   for a in mine for b in self._row_targets(other) if b):
                use.setCheckState(Qt.CheckState.Unchecked)
                unticked.append(self.table.item(other, COL_SOURCE).text())
        self.table.blockSignals(False)
        return unticked

    def _refresh(self) -> None:
        name = self._current
        if not name:
            self.yaml_view.setPlainText("")
            self.save_button.setEnabled(False)
            self._say("Pick a mapping, or create one with New….", None)
            return
        fields, errors = self._fields()
        if not errors and not fields:
            errors.append("Tick at least one field to index.")
        if not errors:
            try:
                validate_fields(name, fields)
            except MappingError as exc:
                errors.append(str(exc))
        if errors:
            self.yaml_view.setPlainText("# Not valid yet:\n" + "\n".join(f"# {e}" for e in errors))
            self._say("\n".join(errors), "error")
        else:
            header = existing_header(mapping_path(self.mappings_dir, name))
            self.yaml_view.setPlainText(mapping_to_yaml(name, fields, header))
            self._say("Unsaved changes." if self._dirty else "", "warning" if self._dirty else None)
        self.save_button.setEnabled(not errors and self._dirty)

    def _save(self) -> None:
        name = self._current
        fields, errors = self._fields()
        if errors or not name:
            return
        if name in self._invalid:
            answer = QMessageBox.question(self, "Replace invalid file", f"{name}.yaml could not be read and will "
                                          "be replaced by the fields shown here. Replace it?")
            if answer != QMessageBox.StandardButton.Yes:
                return
        elif name in self._inner_comments:
            answer = QMessageBox.question(self, "Save mapping", f"{COMMENTS_WARNING}\n\nSave {name}.yaml anyway?")
            if answer != QMessageBox.StandardButton.Yes:
                return
        old = self._saved.get(name, {})
        try:
            path = save_mapping(self.mappings_dir, name, fields,
                                header=existing_header(mapping_path(self.mappings_dir, name)))
        except (MappingError, OSError) as exc:
            self._say(f"Not saved: {exc}", "error")
            return
        new = validate_fields(name, fields)
        self._saved[name] = new
        self._invalid.discard(name)
        self._inner_comments.discard(name)
        self._dirty = False
        self.delete_button.setEnabled(True)
        log.info(f"saved mapping {path.name}; it is used from the next poll")
        self._refresh()
        changed = type_changes(old, new)
        if changed:
            self._say(f"Saved. The type of {', '.join(changed)} changed: documents already indexed keep the old "
                      "type until the data stream rolls over to a new backing index.", "warning")
            self.rollover_button.show()
        else:
            self._say("Saved. It is used from the next poll.", "success")

    def _rollover(self) -> None:
        self.rollover_requested.emit(self._current)
        self.rollover_button.hide()
        self._say("Rollover requested; the log shows the result.", "success")

    def _new_dialog(self) -> None:
        existing = set(mapping_names(self.mappings_dir))
        choices = [name for name in self._server_artifacts if name not in existing]
        dialog = PickDialog("New mapping: pick an artifact (or Artifact/Source), or type its name",
                            [(name, self._description(name)) for name in choices], self,
                            accept_typed=lambda text: MAPPING_NAME_RE.fullmatch(text) is not None)
        name = dialog.picked() if dialog.exec() else None
        dialog.deleteLater()
        if name:
            self.start_new_mapping(name)

    def _delete(self) -> None:
        name = self._current
        if not name:
            return
        answer = QMessageBox.question(self, "Delete mapping",
                                      f"Delete the mapping for {name}? Its hunts will no longer be exported.")
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            delete_mapping(self.mappings_dir, name)
        except MappingError as exc:
            self._say(f"Not deleted: {exc}", "error")
            return
        log.info(f"deleted mapping {name}")
        self._dirty = False
        self._reload_artifacts()

    def _confirm_discard(self) -> bool:
        if not self._dirty:
            return True
        answer = QMessageBox.question(self, "Unsaved changes",
                                      f"Discard the unsaved changes to the {self._current} mapping?")
        return answer == QMessageBox.StandardButton.Yes

    def _say(self, text: str, kind) -> None:
        self.message.setText(text)
        if kind:
            colored(self.message, kind)
        else:
            muted(self.message)

    def reject(self) -> None:
        # Also reached when the window is closed with its title-bar button.
        if self._confirm_discard():
            super().reject()

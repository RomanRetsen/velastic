# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""The artifact parameters of a schedule or a preset, as Velociraptor's
"specs" JSON, with the names each artifact accepts and a guide."""
import json

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

from gui.parameters_guide import EXAMPLE, guide_button
from gui.style import mono_font, muted
from gui.tasks import run_in_background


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


class ParametersBox(QWidget):
    changed = pyqtSignal()

    def __init__(self, hunt_form, lookups, now_means: str, dialog):
        """`now_means`: what {now} stands for; `dialog` gets the guide window."""
        super().__init__(dialog)
        self.hunt_form = hunt_form
        self.lookups = lookups
        self._known = {}  # artifact -> its parameter names, once read from the server

        self.text = QPlainTextEdit()
        self.text.setFont(mono_font())
        self.text.setPlaceholderText("Example (not used until you type or paste):\n" + EXAMPLE)
        self.text.textChanged.connect(self.changed)
        self.show_parameters = QPushButton("Show parameters")
        self.show_parameters.setToolTip("List the selected artifacts' parameters and defaults")
        self.show_parameters.clicked.connect(self._load)
        self.guide_button = guide_button(dialog)
        self.available = QPlainTextEdit()
        self.available.setReadOnly(True)
        self.available.hide()

        buttons = QHBoxLayout()
        buttons.addWidget(self.show_parameters, 1)
        buttons.addWidget(self.guide_button, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(QLabel("Parameters (Velociraptor's specs JSON; a whole pasted request works too)"))
        layout.addWidget(self.text, 3)
        layout.addWidget(muted(QLabel(f"{{now}} is {now_means} in UTC; {{now-12h}} is 12 hours earlier "
                                      "(m, h, d, w).")))
        layout.addLayout(buttons)
        layout.addWidget(self.available, 2)

    def fill(self, parameters) -> None:
        """As much of an entry's parameters as can be shown."""
        if isinstance(parameters, dict):
            self.text.setPlainText(parameters_to_json({a: p for a, p in parameters.items() if isinstance(p, dict)}))

    def values(self) -> dict:
        """{artifact: {parameter: value}}; raises ValueError for a mistake in the JSON."""
        return parameters_from_json(self.text.toPlainText())[0]

    def warnings(self) -> list:
        parameters, whole = parameters_from_json(self.text.toPlainText())
        lines = ["Only the specs of the pasted request are used; set the rest in this form."] if whole else []
        return lines + [f"{artifact} has no parameter {key}" for artifact, params in parameters.items()
                        if artifact in self._known for key in params if key not in self._known[artifact]]

    def _load(self) -> None:
        artifacts = self.hunt_form.checked()
        self.available.show()
        if not artifacts:
            self.available.setPlainText("Select an artifact first.")
            return
        self.available.setPlainText("Reading the parameters from the server…")
        run_in_background(self.lookups.parameters, artifacts, on_done=self._show,
                          on_error=lambda message: self.available.setPlainText(f"Could not read them: {message}"))

    def _show(self, found: dict) -> None:
        self._known = {artifact: {name for name, _d, _t in params} for artifact, params in found.items()}
        lines = []
        for artifact, params in found.items():
            lines.append(artifact)
            lines += [f"  {name} = {default!r}   {text}".rstrip() for name, default, text in params] or ["  (none)"]
        self.available.setPlainText("\n".join(lines))
        self.changed.emit()

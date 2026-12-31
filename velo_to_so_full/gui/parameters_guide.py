# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""A short guide to artifact parameters, opened from the schedule and preset
dialogs. It doesn't block them, so it can be read while typing."""
import html

from PyQt6.QtGui import QGuiApplication
from PyQt6.QtWidgets import QDialog, QHBoxLayout, QPushButton, QTextBrowser, QVBoxLayout

EXAMPLE = """[{"artifact": "Windows.EventLogs.Evtx",
  "parameters": {"env": [
    {"key": "StartDate", "value": "{now-12h}"},
    {"key": "EndDate", "value": "{now}"},
    {"key": "IDRegex", "value": "^(4624|4625)$"}]}}]"""

GUIDE = f"""
<h3>Copy parameters from a Velociraptor hunt</h3>
<ol>
<li>In Velociraptor, start a new hunt, choose the artifact and set its parameters.</li>
<li>In the <b>Review</b> step, copy the whole JSON. You don't need to launch that hunt.</li>
<li>Here, tick the same artifact and paste the JSON into the <b>Parameters</b> box.</li>
<li>Replace fixed dates with moving ones (see below), or every hunt collects the same dates.</li>
<li>Check the <code>HuntSpec</code> line in the VQL at the bottom, then press <b>Save</b>.</li>
</ol>
<p>Only the parameters (<code>specs</code>) are taken from the pasted text. Set everything else in the form.</p>

<h3>Or write them yourself</h3>
<p>Logons (events 4624 and 4625) of the last 12 hours, for a schedule that runs twice a day:</p>
<pre>{html.escape(EXAMPLE)}</pre>
<ul>
<li>Each parameter is one <code>{{"key": …, "value": …}}</code>; put a comma after each except the last.</li>
<li><b>Show parameters</b> lists the names an artifact accepts, and their defaults. Leave out any parameter
whose default is fine.</li>
<li>Grey text in the empty box is only an example; it is not used.</li>
<li>Write a backslash twice: <code>C:\\\\Windows</code></li>
</ul>

<h3>Moving dates</h3>
<table cellpadding="3">
<tr><td><code>{{now}}</code></td><td>the scheduled time; for a preset, the moment you launch it</td></tr>
<tr><td><code>{{now-30m}}</code></td><td>30 minutes earlier</td></tr>
<tr><td><code>{{now-12h}}</code></td><td>12 hours earlier</td></tr>
<tr><td><code>{{now-1d}}</code></td><td>one day earlier</td></tr>
<tr><td><code>{{now-1w}}</code></td><td>one week earlier</td></tr>
</table>
<p>In a schedule, match <code>StartDate</code> to the time between runs, or events are missed or collected twice:</p>
<table cellpadding="3">
<tr><td><code>0 * * * *</code></td><td>every hour</td><td><code>{{now-1h}}</code></td></tr>
<tr><td><code>0 6,18 * * *</code></td><td>twice a day</td><td><code>{{now-12h}}</code></td></tr>
<tr><td><code>0 2 * * *</code></td><td>daily</td><td><code>{{now-1d}}</code></td></tr>
<tr><td><code>0 3 * * 0</code></td><td>weekly</td><td><code>{{now-1w}}</code></td></tr>
</table>
<p>Set <code>EndDate</code> to <code>{{now}}</code> as well: otherwise computers that answer late also send newer
events, and the next hunt collects those again.</p>

<h3>If Save is grey</h3>
<p>The box at the bottom says why. Most often the name is empty (a schedule's name can't have
a space either), the artifact is not ticked,
or a quote, comma or bracket is missing in the parameters.</p>
"""


class ParametersGuide(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Parameter guide")
        self.resize(640, 720)
        self.text = QTextBrowser()
        self.text.setHtml(GUIDE)
        self.copy_button = QPushButton("Copy example")
        self.copy_button.clicked.connect(lambda: QGuiApplication.clipboard().setText(EXAMPLE))
        close_button = QPushButton("Close")
        close_button.clicked.connect(self.close)
        row = QHBoxLayout()
        row.addWidget(self.copy_button)
        row.addStretch(1)
        row.addWidget(close_button)
        layout = QVBoxLayout(self)
        layout.addWidget(self.text, 1)
        layout.addLayout(row)


def guide_button(dialog) -> QPushButton:
    """A button that opens the guide next to `dialog`, as dialog.guide."""
    dialog.guide = None

    def show():
        if dialog.guide is None:
            dialog.guide = ParametersGuide(dialog)
        dialog.guide.show()
        dialog.guide.raise_()
        dialog.guide.activateWindow()

    button = QPushButton("Parameter guide…")
    button.setAutoDefault(False)
    button.clicked.connect(show)
    return button

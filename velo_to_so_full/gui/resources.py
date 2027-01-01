# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""Toolbar gauges: CPU and memory of the whole machine and of VElastic itself.

Sampled every few seconds on the UI thread. That is safe because psutil
answers at once: a CPU percentage is measured over the time since the previous
sample, never by waiting. VElastic's CPU counts all its threads (UI, worker,
gRPC) and is shown as a share of the whole machine, like the system gauge, so
the two bars compare directly; the tooltip also gives it in cores."""
import os
from typing import NamedTuple

import psutil
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QProgressBar, QWidget

import product
from gui.style import COLORS, bold

SAMPLE_INTERVAL_MS = 2_000
WARN_PERCENT = 70  # bars turn gold from here
HIGH_PERCENT = 90  # and red from here


class Sample(NamedTuple):
    system_cpu: float      # percent of all CPUs, 0-100
    system_memory: float   # percent of physical memory in use
    process_cpu: float     # VElastic's share of all CPUs, 0-100
    process_memory: int    # VElastic's resident memory, bytes
    total_memory: int      # physical memory, bytes
    cpus: int


class ResourceSampler:
    def __init__(self):
        self._process = psutil.Process(os.getpid())
        self._cpus = psutil.cpu_count() or 1
        # The first call only starts the measurement (it returns 0).
        psutil.cpu_percent(None)
        self._process.cpu_percent(None)

    def sample(self) -> Sample:
        memory = psutil.virtual_memory()
        return Sample(system_cpu=psutil.cpu_percent(None),
                      system_memory=memory.percent,
                      process_cpu=min(self._process.cpu_percent(None) / self._cpus, 100.0),
                      process_memory=self._process.memory_info().rss,
                      total_memory=memory.total,
                      cpus=self._cpus)


def format_bytes(count: int) -> str:
    """1536 -> '2 KB', 190_000_000 -> '181 MB', 17_000_000_000 -> '15.8 GB'."""
    size = float(count)
    for unit in ("B", "KB", "MB"):
        if size < 1024:
            return f"{size:.0f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def level(percent: float) -> str:
    if percent >= HIGH_PERCENT:
        return "error"
    if percent >= WARN_PERCENT:
        return "warning"
    return "success"


class Gauge(QProgressBar):
    """A thin bar, green / gold / red by how full it is."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setRange(0, 100)
        self.setTextVisible(False)
        self.setFixedSize(56, 8)
        self.level = None
        self.set_percent(0)

    def set_percent(self, percent: float) -> None:
        self.setValue(round(max(0.0, min(percent, 100.0))))
        new_level = level(percent)
        if new_level != self.level:  # restyle only when the colour changes
            self.level = new_level
            self.setStyleSheet(
                "QProgressBar { border: 1px solid palette(mid); border-radius: 3px; background: palette(base); }"
                f"QProgressBar::chunk {{ background: {COLORS[new_level]}; border-radius: 2px; }}")


class _Group(QWidget):
    """'System' or 'VElastic': a CPU row and a RAM row, each a gauge and a value."""

    def __init__(self, title: str, parent=None):
        super().__init__(parent)
        grid = QGridLayout(self)
        grid.setContentsMargins(6, 0, 6, 0)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(1)
        self.title = bold(_small(QLabel(title)))
        grid.addWidget(self.title, 0, 0, 2, 1)
        self.cpu, self.cpu_value = Gauge(), _small(QLabel())
        self.ram, self.ram_value = Gauge(), _small(QLabel())
        for row, (name, gauge, value) in enumerate((("CPU", self.cpu, self.cpu_value),
                                                    ("RAM", self.ram, self.ram_value))):
            grid.addWidget(_small(QLabel(name)), row, 1)
            grid.addWidget(gauge, row, 2)
            value.setMinimumWidth(value.fontMetrics().horizontalAdvance("0000 MB"))
            grid.addWidget(value, row, 3)

    def show_values(self, cpu: float, ram: float, cpu_text: str, ram_text: str) -> None:
        self.cpu.set_percent(cpu)
        self.ram.set_percent(ram)
        self.cpu_value.setText(cpu_text)
        self.ram_value.setText(ram_text)


def _small(label: QLabel) -> QLabel:
    font = label.font()
    font.setPointSizeF(font.pointSizeF() * 0.85)
    label.setFont(font)
    return label


class ResourceGauges(QWidget):
    def __init__(self, sampler=None, interval_ms: int = SAMPLE_INTERVAL_MS, parent=None):
        super().__init__(parent)
        self.sampler = sampler or ResourceSampler()
        self.system = _Group("System")
        self.velastic = _Group(product.current().name)
        line = QFrame()
        line.setFrameShape(QFrame.Shape.VLine)
        line.setFrameShadow(QFrame.Shadow.Sunken)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.system)
        layout.addWidget(line)
        layout.addWidget(self.velastic)
        self.timer = QTimer(self)
        self.timer.setInterval(interval_ms)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()
        self.refresh()

    def refresh(self) -> None:
        s = self.sampler.sample()
        used = s.total_memory * s.system_memory / 100
        process_ram = 100 * s.process_memory / s.total_memory if s.total_memory else 0.0
        self.system.show_values(s.system_cpu, s.system_memory, f"{s.system_cpu:.0f}%", f"{s.system_memory:.0f}%")
        self.system.setToolTip(f"Whole machine: CPU {s.system_cpu:.0f}% of {s.cpus} cores; "
                               f"memory {format_bytes(used)} of {format_bytes(s.total_memory)} "
                               f"({s.system_memory:.0f}%)")
        self.velastic.show_values(s.process_cpu, process_ram, f"{s.process_cpu:.0f}%",
                                  format_bytes(s.process_memory))
        self.velastic.setToolTip(f"{product.current().name} (all its threads): CPU {s.process_cpu:.0f}% of the machine "
                                 f"({s.process_cpu * s.cpus / 100:.1f} cores); memory "
                                 f"{format_bytes(s.process_memory)} ({process_ram:.1f}% of "
                                 f"{format_bytes(s.total_memory)})")

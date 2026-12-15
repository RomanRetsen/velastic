# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
import pytest

from gui.resources import Gauge, ResourceGauges, ResourceSampler, Sample, format_bytes, level
from gui.style import COLORS

GB = 1024 ** 3


class FakeSampler:
    def __init__(self, *samples):
        self.samples = list(samples)

    def sample(self):
        return self.samples.pop(0) if len(self.samples) > 1 else self.samples[0]


def sample(**kw):
    values = dict(system_cpu=23.4, system_memory=61.0, process_cpu=4.2, process_memory=190 * 1024 ** 2,
                  total_memory=16 * GB, cpus=16)
    values.update(kw)
    return Sample(**values)


@pytest.mark.parametrize("count, text", [(0, "0 B"), (1536, "2 KB"), (190 * 1024 ** 2, "190 MB"),
                                         (int(15.8 * GB), "15.8 GB")])
def test_format_bytes(count, text):
    assert format_bytes(count) == text


def test_level_thresholds():
    assert [level(p) for p in (0, 69.9, 70, 89.9, 90, 100)] == \
        ["success", "success", "warning", "warning", "error", "error"]


def test_gauge_clamps_and_colours(qtbot):
    gauge = Gauge()
    qtbot.addWidget(gauge)
    gauge.set_percent(150)
    assert gauge.value() == 100 and gauge.level == "error" and COLORS["error"] in gauge.styleSheet()
    gauge.set_percent(-5)
    assert gauge.value() == 0 and gauge.level == "success"


def test_gauges_show_machine_and_velastic(qtbot):
    gauges = ResourceGauges(FakeSampler(sample()), interval_ms=60_000)
    qtbot.addWidget(gauges)
    assert gauges.system.cpu_value.text() == "23%" and gauges.system.ram_value.text() == "61%"
    assert gauges.system.cpu.value() == 23 and gauges.system.ram.value() == 61
    assert gauges.velastic.cpu_value.text() == "4%" and gauges.velastic.ram_value.text() == "190 MB"
    assert gauges.velastic.ram.value() == 1  # 190 MB of 16 GB
    assert "16 cores" in gauges.system.toolTip() and "9.8 GB of 16.0 GB" in gauges.system.toolTip()
    assert "0.7 cores" in gauges.velastic.toolTip()


def test_gauges_refresh_on_timer(qtbot):
    gauges = ResourceGauges(FakeSampler(sample(), sample(system_cpu=95.0)), interval_ms=20)
    qtbot.addWidget(gauges)
    qtbot.waitUntil(lambda: gauges.system.cpu_value.text() == "95%", timeout=2000)
    assert gauges.system.cpu.level == "error"


def test_real_sampler_returns_sane_values():
    s = ResourceSampler().sample()
    assert 0 <= s.system_cpu <= 100 and 0 < s.system_memory <= 100
    assert 0 <= s.process_cpu <= 100 and 0 < s.process_memory < s.total_memory and s.cpus >= 1

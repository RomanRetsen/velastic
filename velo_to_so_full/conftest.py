# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
# GUI tests run without a display; must be set before Qt is imported.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pytest  # noqa: E402


# The "velastic" logger doesn't propagate to the root logger, so pytest's
# caplog never sees its records: assert on capsys output instead. Tests that
# add their own handler to it must remove it again (try/finally).
@pytest.fixture(autouse=True)
def console_logging():
    from velastic_log import remove_file_logging, setup_console_logging
    setup_console_logging()
    yield
    remove_file_logging()

#!/usr/bin/env python3
# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""vopen GUI: export Velociraptor hunts into OpenSearch (the Wazuh indexer).
See gui/app.py."""
import sys

import product

product.select(product.VOPEN)  # before any other import
from gui.app import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())

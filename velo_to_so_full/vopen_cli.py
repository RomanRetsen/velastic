#!/usr/bin/env python3
# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""vopen CLI: export Velociraptor hunts into OpenSearch (the Wazuh indexer).
See cli.py."""
import product

product.select(product.VOPEN)  # before any other import
from cli import main  # noqa: E402

if __name__ == "__main__":
    main()

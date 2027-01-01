#!/usr/bin/env python3
# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""VElastic CLI: export Velociraptor hunts into Elasticsearch. See cli.py."""
import product

product.select(product.VELASTIC)  # before any other import
from cli import main  # noqa: E402

if __name__ == "__main__":
    main()

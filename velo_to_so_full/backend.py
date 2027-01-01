# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""The server calls of the selected tool: es_index (VElastic) or os_index
(vopen). Import them from here, never from either module directly."""
import importlib

import product

NAMES = ("make_es_client", "ensure_index_template", "ensure_added_fields", "count_hunt_docs", "stream_index",
         "rollover", "es_info", "server_down", "may_pass")

_module = importlib.import_module(product.current().backend)
make_es_client = _module.make_es_client
ensure_index_template = _module.ensure_index_template
ensure_added_fields = _module.ensure_added_fields
count_hunt_docs = _module.count_hunt_docs
stream_index = _module.stream_index
rollover = _module.rollover
es_info = _module.es_info
server_down = _module.server_down
may_pass = _module.may_pass

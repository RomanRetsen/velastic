#!/usr/bin/env python3
# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""Measure how fast Elasticsearch indexes one hunt's real rows with different
--chunk-size / --es-workers values, to choose them for your server.

Reads the first --rows rows of one artifact of a hunt into memory, then indexes
them into a temporary index (velastic-bench-<random>, which no logs-* rule
matches) once per setting and round. The index is deleted after every run.
Uses the same settings as velastic_cli.py: velastic.yaml, VELO_ES_USER,
VELO_ES_PASSWORD and flags. The user must be able to create and delete indices.

  python3 tools/bench_es.py --hunt H.C1234567 --artifact Windows.Forensics.Usn"""
import argparse
import os
import statistics
import sys
import time
import uuid
from itertools import islice

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "velo_to_so_full"))

import config  # noqa: E402
from es_index import ActionStream, make_es_client, stream_index  # noqa: E402
from mappings import read_mapping, template_dynamic_templates, template_properties  # noqa: E402
from normalize import normalize_row_full  # noqa: E402
from velastic_log import setup_console_logging  # noqa: E402
from velociraptor import get_hunt_results, load_api_config  # noqa: E402

VARIANTS = ((500, 1), (2000, 1), (500, 2), (2000, 2), (2000, 4))  # (chunk size, workers)


def run_once(es, rows, hunt_id, artifact, mapping, chunk_size, workers) -> float:
    """Rows per second for one import into a fresh index."""
    index = f"velastic-bench-{uuid.uuid4().hex[:12]}"
    es.indices.create(index=index, settings={"number_of_replicas": 0}, mappings={
        "properties": template_properties(mapping),
        "dynamic_templates": template_dynamic_templates(mapping),
    })
    try:
        stream = ActionStream(hunt_id, artifact, iter(rows),
                              lambda row: normalize_row_full(row, artifact, mapping, hunt_id))
        start = time.monotonic()
        result = stream_index(es, ({**action, "_index": index} for action in stream),
                              chunk_size=chunk_size, workers=workers)
        seconds = time.monotonic() - start
        if result.success != len(rows):
            raise SystemExit(f"only {result.success} of {len(rows)} rows were indexed: {result.samples[:1]}")
        return len(rows) / seconds
    finally:
        es.indices.delete(index=index)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--hunt", required=True)
    parser.add_argument("--artifact", required=True)
    parser.add_argument("--rows", type=int, default=20_000)
    parser.add_argument("--rounds", type=int, default=2)
    config.add_options(parser)
    args = parser.parse_args()
    values = config.load_settings(args)
    if config.missing_credentials(values) or not values["es_url"]:
        parser.error("set the Elasticsearch URL, VELO_ES_USER and VELO_ES_PASSWORD first")
    setup_console_logging()

    mapping = read_mapping(values["mappings_dir"], args.artifact)
    results = get_hunt_results(load_api_config(values["config"]), args.hunt, args.artifact)
    start = time.monotonic()
    rows = list(islice(results, args.rows))
    results.close()
    if not rows:
        raise SystemExit("the hunt has no rows for this artifact")
    print(f"fetched {len(rows)} rows from Velociraptor: {len(rows) / (time.monotonic() - start):.0f} rows/s")

    es = make_es_client(values["es_url"], values["es_user"], values["es_password"], values["es_verify_certs"],
                        request_timeout=values["es_timeout"])
    speeds = {variant: [] for variant in VARIANTS}
    run_once(es, rows[:5000], args.hunt, args.artifact, mapping, 500, 1)  # warm-up, not counted
    for round_number in range(args.rounds):
        # Every other round runs backwards, so a server slowing down or warming up favors no setting.
        for variant in VARIANTS if round_number % 2 == 0 else reversed(VARIANTS):
            speeds[variant].append(run_once(es, rows, args.hunt, args.artifact, mapping, *variant))
    base = statistics.median(speeds[VARIANTS[0]])
    for (chunk_size, workers), values_ in speeds.items():
        speed = statistics.median(values_)
        print(f"--chunk-size {chunk_size:<5} --es-workers {workers}: {speed:6.0f} rows/s ({speed / base:.2f}x; "
              f"lowest {min(values_):.0f}, highest {max(values_):.0f})", flush=True)


if __name__ == "__main__":
    main()

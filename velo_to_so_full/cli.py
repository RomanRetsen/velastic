# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""The command line of velastic_cli.py and vopen_cli.py, which only say which
tool this is (product.py) before importing it."""
import argparse
import contextlib
import datetime
import sys
import time

import config
from backend import es_info, make_es_client
from bulk_index import CHECK_TIMEOUT, without_userinfo
from exporter import ExportSettings, export_and_record, poll_once, reload_mappings
from instance_lock import InstanceLocked, acquire
from mappings import MappingError, load_mappings
from presets import find_preset, list_presets, spec_for
from schedule import ScheduleBook, Scheduler, list_schedules, run_schedule, state_path
from state import load_state
from sensitive import sensitive_launch, warn_sensitive
from velastic_log import hunt_context, log, remove_file_logging, setup_console_logging, setup_file_logging
from velociraptor import (HUNT_OS_CHOICES, HuntSpec, build_hunt_query, check_artifacts, launch_hunt, load_api_config,
                          parse_hunt_parameters, split_csv, validate_hunt_id)

SCHEDULE_CHECK = 5  # seconds between looks at the clock, so launches are at most this late


DESCRIPTION = (f"{config.TOOL.name}: export finished Velociraptor hunts into {config.TOOL.server}, one by ID (--hunt) "
               f"or continuously (--watch), or launch a new hunt (--launch, --launch-preset). Options can also come "
               f"from {config.TOOL.files['settings']} (shared with {config.TOOL.key}_gui.py); only one {config.TOOL.name} "
               "process may run at a time.")


def _add_rules_options(parser, modes) -> None:
    modes.add_argument("--rules-list", action="store_true",
                       help="Compare the detection rules in Kibana with the repository and print each one's state")
    modes.add_argument("--rules-export", action="store_true",
                       help="Save detection rules from Kibana to the repository, as each folder's rule.ndjson")
    modes.add_argument("--rules-import", action="store_true",
                       help="Send detection rules from the repository to Kibana; new ones arrive switched off")
    rules = parser.add_argument_group("detection rules (--rules-list, --rules-export, --rules-import)")
    rules.add_argument("--rule", action="append", default=[], metavar="NUMBER|NAME",
                       help="Only this rule, by its folder number or its name; repeatable. Without it: all rules "
                            "with the rules prefix")
    rules.add_argument("--rules-match", metavar="REGEX",
                       help="Only rules whose name matches this, instead of the rules prefix")
    rules.add_argument("--rules-overwrite", action="store_true",
                       help="With --rules-export or --rules-import: also replace rules that differ")
    rules.add_argument("--yes", action="store_true",
                       help="With --rules-export or --rules-import: don't ask before writing")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--hunt", help="Export one finished hunt by ID (e.g. H.C1234567), whatever its "
                                      "description, and record it in the state file")
    modes.add_argument("--watch", action="store_true",
                       help="Continuously poll for newly-finished prefixed hunts and export each")
    modes.add_argument("--launch", action="store_true", help="Launch a new hunt (see --launch-*) and print its ID")
    modes.add_argument("--launch-preset", metavar="NAME",
                       help="Launch the hunt preset with this name and print the hunt's ID")
    modes.add_argument("--list-presets", action="store_true", help="Check the presets file and print each preset")
    modes.add_argument("--list-schedules", action="store_true",
                       help="Check the schedules file and print each schedule's next runs")
    parser.add_argument("--no-schedule", action="store_true",
                        help="With --watch: don't launch the hunts in the schedules file")
    launch = parser.add_argument_group("launching a hunt (--launch)",
                                       "With --launch-preset only --launch-os and the two label options are "
                                       "allowed; together they replace the preset's whole target.")
    launch.add_argument("--launch-artifacts", help="Comma-separated artifact names to collect")
    launch.add_argument("--launch-description",
                        help="Hunt description (default <hunt prefix>cli_hunt); it must start with the "
                             "hunt prefix for --watch to export the hunt")
    launch.add_argument("--launch-os", choices=HUNT_OS_CHOICES, help="Only clients running this OS")
    launch.add_argument("--launch-include-labels", help="Comma-separated client labels to include")
    launch.add_argument("--launch-exclude-labels", help="Comma-separated client labels to exclude")
    launch.add_argument("--launch-expires", type=int,
                        help="Seconds until the hunt expires and stops (default 3600)")
    launch.add_argument("--launch-param", action="append", default=[], metavar="KEY=VALUE",
                        help="Artifact parameter, applied to every launched artifact; repeatable")
    if config.TOOL.has_rules:
        _add_rules_options(parser, modes)
    else:
        parser.set_defaults(rules_list=False, rules_export=False, rules_import=False, rule=[], rules_match=None,
                            rules_overwrite=False, yes=False)
    config.add_options(parser)
    return parser


def hunt_spec_from_args(args, hunt_prefix: str) -> HuntSpec:
    artifacts = split_csv(args.launch_artifacts)
    if not artifacts:
        raise ValueError("--launch needs --launch-artifacts")
    params = parse_hunt_parameters(args.launch_param)
    return HuntSpec(
        description=args.launch_description or f"{hunt_prefix}cli_hunt",
        artifacts=artifacts,
        parameters={artifact: dict(params) for artifact in artifacts} if params else {},
        os=args.launch_os or "",
        include_labels=split_csv(args.launch_include_labels),
        exclude_labels=split_csv(args.launch_exclude_labels),
        expires_seconds=3600 if args.launch_expires is None else args.launch_expires,
    )


def preset_spec_from_args(args, values: dict) -> HuntSpec:
    refused = [flag for flag, value in (
        ("--launch-artifacts", args.launch_artifacts), ("--launch-description", args.launch_description),
        ("--launch-expires", args.launch_expires), ("--launch-param", args.launch_param or None)) if value is not None]
    if refused:
        raise ValueError(f"not allowed with --launch-preset: {', '.join(refused)} (edit the preset instead)")
    target = None
    if (args.launch_os, args.launch_include_labels, args.launch_exclude_labels) != (None, None, None):
        target = (args.launch_os or "", split_csv(args.launch_include_labels), split_csv(args.launch_exclude_labels))
    return spec_for(find_preset(values["presets_file"], args.launch_preset), datetime.datetime.now(),
                    values["hunt_prefix"], target)


def launch_due(velo_config: dict, values: dict, scheduler: Scheduler) -> None:
    """Launch what is due; a failure is logged and waits for the next time."""
    scheduler.book.remind()
    for schedule, scheduled in scheduler.due():
        try:
            run_schedule(velo_config, schedule, scheduled, values["hunt_prefix"], state_path(scheduler.book.path),
                         allow_sensitive=values["allow_sensitive"])
        except Exception as exc:
            log.error(f"schedule {schedule.name}: launch failed: {type(exc).__name__}: {exc}")


def _sleep_until_next_poll(velo_config: dict, values: dict, scheduler) -> None:
    if scheduler is None:
        time.sleep(values["poll_interval"])
        return
    next_poll = time.monotonic() + values["poll_interval"]
    scheduler.reload()
    while True:
        launch_due(velo_config, values, scheduler)
        remaining = next_poll - time.monotonic()
        if remaining <= 0:
            return
        time.sleep(min(remaining, SCHEDULE_CHECK))


def watch(velo_config: dict, es, values: dict, mappings: dict, settings: ExportSettings, scheduler=None) -> None:
    """Poll, export, wait poll_interval while launching the scheduled hunts that
    come due, repeat; never returns."""
    state_file = values["state_file"]
    reported_unmapped = set()
    if scheduler is not None:
        scheduler.start()
    while True:
        try:
            poll_once(velo_config, es, load_state(state_file), state_file, mappings, values["hunt_prefix"],
                      reported_unmapped, values["max_attempts"], settings)
        except Exception as exc:  # e.g. Velociraptor briefly unreachable: keep watching, as the GUI does
            log.error(f"poll failed, will retry next poll: {type(exc).__name__}: {exc}")
        _sleep_until_next_poll(velo_config, values, scheduler)
        mappings = reload_mappings(values["mappings_dir"], mappings)


def run(args, values: dict, spec: HuntSpec) -> None:
    velo_config = load_api_config(values["config"])
    if spec is not None:
        if args.launch_preset is not None:
            check_artifacts(velo_config, spec.artifacts)
        hunt_id = launch_hunt(velo_config, spec)
        # The bare ID alone on stdout, so `$(velastic_cli.py --launch ...)` captures it.
        launched = f"launched hunt {hunt_id} ({spec.description})"
        print(launched, file=sys.stderr)
        log.info(launched, extra={"console": False})  # already printed: this copy is for the saved log
        warn_sensitive(hunt_id, sensitive_launch(spec.artifacts), "launched", values["allow_sensitive"])
        print(hunt_id, flush=True)
        return
    try:
        mappings = load_mappings(values["mappings_dir"])
    except MappingError as exc:
        raise SystemExit(f"invalid mappings: {exc}") from exc
    if not mappings:
        log.warning(f"no mapping files in {values['mappings_dir']}; nothing will be exported")
    es = make_es_client(values["es_url"], values["es_user"], values["es_password"], values["es_verify_certs"],
                        request_timeout=values["es_timeout"], ca_certs=values["es_ca_file"])
    # Check the connection and credentials now: otherwise a wrong password only
    # shows up when the first hunt is exported, which in --watch may be never.
    try:
        log.info(f"connected to {config.TOOL.server}: {es_info(es, timeout=min(values['es_timeout'], CHECK_TIMEOUT))}")
    except Exception as exc:
        raise ConnectionError(f"cannot connect to {config.TOOL.server} at {without_userinfo(values['es_url'])}: "
                              f"{exc}") from exc
    settings = ExportSettings(chunk_size=values["chunk_size"], velo_timeout=values["velo_timeout"],
                              es_workers=values["es_workers"], allow_sensitive=values["allow_sensitive"],
                              auto_stop=values["auto_stop"])
    if args.hunt:
        export_and_record(velo_config, es, values["state_file"], args.hunt, mappings, settings)
    else:
        scheduler = None if args.no_schedule else Scheduler(ScheduleBook(values["schedules_file"]))
        watch(velo_config, es, values, mappings, settings, scheduler)


def main(argv=None) -> None:
    setup_console_logging()
    parser = build_parser()
    args = parser.parse_args(argv)
    rules_mode = args.rules_list or args.rules_export or args.rules_import
    launch_mode = args.launch or args.launch_preset is not None
    if not (args.hunt or args.watch or launch_mode or args.list_schedules or args.list_presets or rules_mode):
        rules = ", --rules-list, --rules-export, --rules-import" if config.TOOL.has_rules else ""
        parser.error("must specify one of --hunt <ID>, --watch, --launch, --launch-preset <NAME>, --list-presets, "
                     f"--list-schedules{rules}")
    if args.rules_match is not None and not rules_mode:
        parser.error("--rules-match is only for --rules-list, --rules-export and --rules-import")
    if args.rule and not rules_mode:
        parser.error("--rule is only for --rules-list, --rules-export and --rules-import")
    if args.rule and args.rules_match is not None:
        parser.error("use either --rule or --rules-match")
    if (args.rules_overwrite or args.yes) and not (args.rules_export or args.rules_import):
        parser.error("--rules-overwrite and --yes are only for --rules-export and --rules-import")
    if args.no_schedule and not args.watch:
        parser.error("--no-schedule is only for --watch")
    try:
        values = config.load_settings(args)
    except config.SettingsError as exc:
        parser.error(str(exc))
    if args.list_schedules or args.list_presets:
        text, ok = (list_presets(values["presets_file"]) if args.list_presets
                    else list_schedules(values["schedules_file"], datetime.datetime.now()))
        print(text)
        sys.exit(0 if ok else 1)
    need_es = not launch_mode  # the rules use the same address and login
    errors = config.validate(values, need_es=need_es and not (rules_mode and values["kibana_url"]))
    if errors:
        parser.error("; ".join(errors))
    if need_es and config.missing_credentials(values):
        parser.error(f"{config.TOOL.server} credentials required (--{config.TOOL.flag}-user/"
                     f"--{config.TOOL.flag}-password or {config.TOOL.user_env}/{config.TOOL.password_env})")
    spec = wanted = None
    if rules_mode:  # only here: vopen has no rules, and never loads the Kibana code
        from rules_cli import name_filter, run_rules
    try:
        if rules_mode:
            wanted = name_filter(values["rules_prefix"], args.rules_match)
        if args.hunt:
            validate_hunt_id(args.hunt)
        if args.launch:
            spec = hunt_spec_from_args(args, values["hunt_prefix"])
        if args.launch_preset is not None:
            spec = preset_spec_from_args(args, values)
        if spec is not None:
            build_hunt_query(spec)  # reject a bad spec now, as a usage error
    except ValueError as exc:
        parser.error(str(exc))
    if spec is not None and not spec.description.startswith(values["hunt_prefix"]):
        log.warning(f"the description doesn't start with {values['hunt_prefix']!r}: --watch won't export this hunt")

    mode = ("cli-watch" if args.watch else "cli-launch" if launch_mode else "cli-rules" if rules_mode
            else "cli-hunt")
    try:
        lock = acquire(args.lock_file, mode)
    except InstanceLocked as exc:
        print(exc, file=sys.stderr)
        sys.exit(2)
    # In --hunt mode every line, even one that doesn't name the hunt, belongs to its saved log.
    with hunt_context(args.hunt) if args.hunt else contextlib.nullcontext():
        try:
            setup_file_logging(values["log_dir"])  # after the lock: only one process writes the files
            if rules_mode:
                run_rules(args, values, wanted)
            else:
                run(args, values, spec)
        except KeyboardInterrupt:
            sys.exit(130)
        except SystemExit as exc:
            if not isinstance(exc.code, str):
                raise  # argparse and exits with a number pass through unchanged
            log.error(exc.code)  # an export failure: save it before the handlers go, then exit 1
            sys.exit(1)
        except Exception as exc:  # server down, bad config...: one line, not a traceback
            log.error(f"{type(exc).__name__}: {exc}")
            sys.exit(1)
        finally:
            remove_file_logging()
            lock.release()

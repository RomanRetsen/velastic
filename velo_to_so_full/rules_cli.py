# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""velastic_cli.py's --rules-list and --rules-export."""
import re
import sys

from kibana import Kibana, kibana_url
from rule_sync import DIFFERENT, PROBLEM, RuleError, compare, load_folders, named, save_rule, use_index_patterns
from velastic_log import log


def name_filter(prefix: str, pattern: str | None = None):
    """A test for rule names. Raises ValueError for an invalid pattern."""
    if pattern is None:
        return lambda name: name.startswith(prefix)
    try:
        return re.compile(pattern).search
    except re.error as exc:
        raise ValueError(f"--rules-match: invalid regular expression: {exc}") from None


def read_entries(values: dict, wanted, rules=()) -> list:
    """The rules in `rules` (numbers or names), or without any, all the wanted ones."""
    folders = load_folders(values["rules_dir"])  # before the login: a wrong folder needs no server
    names = [named(rule, folders, values["rules_prefix"]) for rule in rules]
    if names:
        wanted = names.__contains__
    with Kibana(kibana_url(values), values["es_user"], values["es_password"], values["es_verify_certs"]) as kibana:
        found = kibana.find_rules()
        use_index_patterns(found, kibana.data_view)
    entries = compare(found, folders, wanted)
    for name in names:
        if not any(name in (entry.name, entry.rule and entry.rule["name"]) for entry in entries):
            raise RuleError(f"no rule named {name}, neither in Kibana nor in the repository")
    return entries


def show(entries: list) -> None:
    for entry in entries:
        where = f"{entry.folder.path.parent.name}/{entry.folder.path.name}" if entry.folder else "(no folder)"
        log.info(f"{entry.state:<23} {entry.name}  {where}")
        for line in ([entry.problem] if entry.problem else []) + entry.warnings + entry.changes:
            log.info(f"{'':<23}   {line}")
    if not entries:
        log.info("no rules match")


def confirm(question: str) -> bool:
    if not sys.stdin.isatty():
        raise SystemExit("nothing written: no terminal to ask on; add --yes")
    return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")


def run_rules(args, values: dict, wanted) -> None:
    entries = read_entries(values, wanted, args.rule)
    show(entries)
    if args.rules_export:
        _export(entries, args.rules_overwrite, args.yes)
    if any(entry.state == PROBLEM for entry in entries):
        raise SystemExit("some rules have a problem, see above")


def _export(entries: list, overwrite: bool, yes: bool) -> None:
    chosen = [entry for entry in entries if entry.can_save and (overwrite or entry.state != DIFFERENT)]
    skipped = sum(entry.can_save for entry in entries) - len(chosen)
    if skipped:
        log.info(f"{skipped} rule(s) differ and are skipped; --rules-overwrite replaces the repository's version")
    if not chosen:
        log.info("nothing to save")
        return
    if not yes and not confirm(f"Save {len(chosen)} rule(s) to the repository?"):
        log.info("nothing written")
        return
    for entry in chosen:
        log.info(f"saved {save_rule(entry)}")

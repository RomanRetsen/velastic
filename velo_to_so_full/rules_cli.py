# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""velastic_cli.py's --rules-list, --rules-export and --rules-import.
gui/rules_dialog.py reads and sends the rules with it too."""
import re
import sys

from kibana import Kibana, KibanaError, KibanaUnreachable, kibana_url
from rule_sync import (DIFFERENT, PROBLEM, REPOSITORY_ONLY, RuleError, changes, clean_rule, compare, load_folders,
                       named, save_rule, to_send, use_index_patterns)
from velastic_log import log


def name_filter(prefix: str, pattern: str | None = None):
    """A test for rule names. Raises ValueError for an invalid pattern."""
    if pattern is None:
        return lambda name: name.startswith(prefix)
    try:
        return re.compile(pattern).search
    except re.error as exc:
        raise ValueError(f"--rules-match: invalid regular expression: {exc}") from None


def _connect(values: dict) -> Kibana:
    return Kibana(kibana_url(values), values["es_user"], values["es_password"], values["es_verify_certs"])


def _find_rules(kibana: Kibana) -> list:
    found = kibana.find_rules()
    use_index_patterns(found, kibana.data_view)
    return found


def read_entries(values: dict, wanted, rules=()) -> list:
    """The rules in `rules` (numbers or names), or without any, all the wanted ones."""
    folders = load_folders(values["rules_dir"])  # before the login: a wrong folder needs no server
    names = [named(rule, folders, values["rules_prefix"]) for rule in rules]
    if names:
        wanted = names.__contains__
    with _connect(values) as kibana:
        found = _find_rules(kibana)
    entries = compare(found, folders, wanted)
    for name in names:
        if not any(name in (entry.name, entry.rule and entry.rule["name"]) for entry in entries):
            raise RuleError(f"no rule named {name}, neither in Kibana nor in the repository")
    return entries


def send_entries(values: dict, entries: list) -> list:
    """Create or change these rules in Kibana. Returns what went wrong, one text per rule."""
    problems = []
    with _connect(values) as kibana:
        found = _find_rules(kibana)
        for number, entry in enumerate(entries):
            try:
                body = to_send(entry, found)
                new = entry.state == REPOSITORY_ONLY
                answer = kibana.create_rule(body) if new else kibana.change_rule(body)
                log.info(f"{'created in Kibana, switched off' if new else 'changed in Kibana'}: {entry.name}")
                use_index_patterns([answer], kibana.data_view)
                left = changes(entry.folder.rule, clean_rule(answer)[0])
                if left:
                    problems.append(f"{entry.name}: sent, but Kibana's rule still differs:\n" + "\n".join(left))
            except KibanaUnreachable as exc:
                problems.append(f"{entry.name}: {exc}; it may or may not have been changed, read the list again")
                problems += [f"{later.name}: not sent" for later in entries[number + 1:]]
                break
            except (KibanaError, RuleError) as exc:
                problems.append(f"{entry.name}: {exc}")
    return problems


def show(entries: list) -> None:
    for entry in entries:
        log.info(f"{entry.state:<23} {entry.name}  {entry.where}")
        for line in entry.details:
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
    if args.rules_import:
        _import(entries, args.rules_overwrite, args.yes, values)
    if any(entry.state == PROBLEM for entry in entries):
        raise SystemExit("some rules have a problem, see above")


def _choose(candidates: list, overwrite: bool, replaced: str) -> list:
    chosen = [entry for entry in candidates if overwrite or entry.state != DIFFERENT]
    if len(chosen) < len(candidates):
        log.info(f"{len(candidates) - len(chosen)} rule(s) differ and are skipped; --rules-overwrite replaces "
                 f"{replaced} version")
    return chosen


def _export(entries: list, overwrite: bool, yes: bool) -> None:
    chosen = _choose([entry for entry in entries if entry.can_save], overwrite, "the repository's")
    if not chosen:
        log.info("nothing to save")
        return
    if not yes and not confirm(f"Save {len(chosen)} rule(s) to the repository?"):
        log.info("nothing written")
        return
    for entry in chosen:
        log.info(f"saved {save_rule(entry)}")


def _import(entries: list, overwrite: bool, yes: bool, values: dict) -> None:
    chosen = _choose([entry for entry in entries if entry.can_send], overwrite, "Kibana's")
    if not chosen:
        log.info("nothing to send")
        return
    if not yes and not confirm(send_question(chosen)):
        log.info("nothing sent")
        return
    problems = send_entries(values, chosen)
    for problem in problems:
        log.error(problem)
    if problems:
        raise SystemExit("not everything was sent, see above")


def send_question(entries: list) -> str:
    new = sum(entry.state == REPOSITORY_ONLY for entry in entries)
    parts = [f"create {new} rule(s), switched off"] if new else []
    if len(entries) > new:
        parts.append(f"change {len(entries) - new} existing rule(s)")
    return f"In Kibana: {' and '.join(parts)}?"

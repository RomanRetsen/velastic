# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""Compares the detection rules in Kibana with the folders in detection-rules/,
saves a rule as its folder's rule.ndjson, and prepares what is sent to Kibana.
Works on plain dicts; the connection is in kibana.py."""
import difflib
import json
import os
import re
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

SAME, DIFFERENT = "same", "different"
KIBANA_ONLY, REPOSITORY_ONLY = "only in Kibana", "only in the repository"
NOT_READY, PROBLEM = "not ready", "problem"

RULE_FILE = "rule.ndjson"
# What Kibana 8.0 accepts on import, without what belongs to one server. An
# older 8.x refuses fields it doesn't know, so anything newer is left out.
KEPT = ("rule_id", "name", "description", "type", "language", "query", "index", "filters", "severity", "risk_score",
        "severity_mapping", "risk_score_mapping", "interval", "from", "to", "max_signals", "tags", "threat",
        "references", "false_positives", "note", "author", "license", "building_block_type", "rule_name_override",
        "timestamp_override", "event_category_override", "threshold", "anomaly_threshold", "machine_learning_job_id",
        "threat_query", "threat_mapping", "threat_index", "threat_filters", "threat_language",
        "threat_indicator_path", "concurrent_searches", "items_per_search")
# These rule types are newer than 8.0: the type and its own fields, or nothing.
NEWER_TYPES = {"new_terms": ("8.4", ("new_terms_fields", "history_window_start")), "esql": ("8.11", ())}
# Left out without a word: who, when, and Kibana's own bookkeeping.
SILENT = {"id", "created_at", "created_by", "updated_at", "updated_by", "revision", "version", "execution_summary",
          "rule_source", "immutable", "output_index", "meta", "outcome", "alias_target_id", "alias_purpose",
          "namespace", "throttle", "enabled", "required_fields", "related_integrations", "data_view_id"}
PRIVATE = (("IP address", re.compile(r"(?<![\d.])(?!127\.|0\.0\.0\.0)(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")),
           ("e-mail address", re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")),
           ("computer name", re.compile(r"\b(?:DESKTOP|WIN)-[A-Z0-9]{5,}\b", re.I)))


class RuleError(Exception):
    pass


def _is_set(value) -> bool:
    return value is not None and value != "" and value != [] and value != {}


def use_index_patterns(rules: list, data_view) -> None:
    """Give each rule on a data view that view's index patterns: the view exists
    only in this Kibana. It wins over the rule's own patterns, as in Kibana.
    `data_view` is Kibana.data_view()."""
    views = {}
    for rule in rules:
        view_id = rule.get("data_view_id")
        if not view_id:
            continue
        if view_id not in views:
            views[view_id] = data_view(view_id)
        rule["index"], rule["data_view_runtime_fields"] = views[view_id]


def clean_rule(rule: dict) -> tuple:
    """(the rule as it is saved, warnings). Switched off, without anything that
    belongs to one server or that an older Kibana doesn't know."""
    since, own_fields = NEWER_TYPES.get(rule.get("type"), (None, ()))
    kept = {name: rule[name] for name in KEPT + own_fields if _is_set(rule.get(name))}
    kept["enabled"] = False
    left_out = sorted(name for name, value in rule.items()
                      if name not in kept and name not in SILENT and _is_set(value) and value is not False)
    warnings = [f"left out: {', '.join(left_out)}"] if left_out else []
    if _is_set(rule.get("data_view_id")) and "index" in kept:
        warnings.append(f"data view saved as its index patterns: {', '.join(kept['index'])}")
    if since:
        warnings.append(f"rule type {rule['type']} needs Elastic {since} or later")
    text = json.dumps(kept, ensure_ascii=False)
    for what, pattern in PRIVATE:
        found = sorted(set(pattern.findall(text)))
        if found:
            warnings.append(f"check before publishing, {what}: {', '.join(found)}")
    return kept, warnings


def cannot_save(rule: dict) -> str:
    """Why this rule would not work on another server, or ''."""
    if rule.get("type") == "saved_query":
        return "it uses a query saved in Kibana; put the query in the rule itself"
    if _is_set(rule.get("data_view_id")) and not _is_set(rule.get("index")):
        return "it uses a data view that can't be read; use index patterns instead"
    return ""


@dataclass
class Folder:
    path: Path
    name: str             # the README's "Kibana rule name"
    rule: dict = None     # rule.ndjson, cleaned; None if there is no file
    problem: str = ""


@dataclass
class Entry:
    name: str
    state: str
    folder: Folder = None
    rule: dict = None     # Kibana's rule, cleaned
    warnings: list = field(default_factory=list)
    changes: list = field(default_factory=list)
    problem: str = ""

    @property
    def can_save(self) -> bool:
        return self.folder is not None and self.state in (KIBANA_ONLY, DIFFERENT)

    @property
    def can_send(self) -> bool:
        return self.folder is not None and self.state in (REPOSITORY_ONLY, DIFFERENT)

    @property
    def where(self) -> str:
        return f"{self.folder.path.parent.name}/{self.folder.path.name}" if self.folder else "(no folder)"

    @property
    def details(self) -> list:
        return ([self.problem] if self.problem else []) + self.warnings + self.changes


def read_rule(path: Path) -> dict:
    """The one rule in an NDJSON file; Kibana's summary line is ignored."""
    try:
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    except (OSError, ValueError) as exc:
        raise RuleError(f"{path.name}: cannot read: {exc}") from None
    rules = [row for row in rows if isinstance(row, dict) and "rule_id" in row]
    if len(rules) != 1:
        raise RuleError(f"{path.name}: expected one rule, found {len(rules)}")
    return clean_rule(rules[0])[0]


def load_folders(rules_dir) -> list:
    root = Path(rules_dir)
    folders = []
    for readme in sorted(root.glob("confirmed/*/README.md")) + sorted(root.glob("proposed/*/README.md")):
        row = re.search(r"^\| Kibana rule name \| `([^`]+)` \|", readme.read_text(encoding="utf-8"), flags=re.M)
        folder = Folder(readme.parent, row.group(1) if row else readme.parent.name)
        if not row:
            folder.problem = "its README has no 'Kibana rule name' row"
        elif (folder.path / RULE_FILE).exists():
            try:
                folder.rule = read_rule(folder.path / RULE_FILE)
            except RuleError as exc:
                folder.problem = str(exc)
        folders.append(folder)
    if not folders:
        raise RuleError(f"no rule folders in {root}")
    ids = Counter(folder.rule["rule_id"] for folder in folders if folder.rule)
    for folder in folders:
        if folder.rule and ids[folder.rule["rule_id"]] > 1:
            folder.problem = "another folder has the same rule_id"
    return folders


def named(wanted: str, folders: list, prefix: str) -> str:
    """The full name of the rule meant by a folder number (5 or 05) or a name,
    which may leave out the prefix."""
    if wanted.isdecimal():
        for folder in folders:
            number = folder.path.name.split("-")[0]
            if number.isdecimal() and int(number) == int(wanted):
                return folder.name
        raise RuleError(f"no rule folder with number {wanted}")
    return wanted if wanted.startswith(prefix) else f"{prefix} {wanted}"


def _lines(value) -> list:
    """A list's items or a text's lines, for a comparison line by line."""
    if isinstance(value, list):
        return [json.dumps(item, ensure_ascii=False, sort_keys=True) for item in value]
    return (value or "").splitlines()


def _changed(old, new) -> list:
    """The lines of one field that differ: "- " repository, "+ " Kibana."""
    if any(isinstance(value, list) or "\n" in str(value or "") for value in (old, new)) and all(
            value is None or isinstance(value, (list, str)) for value in (old, new)):
        diff = list(difflib.unified_diff(_lines(old), _lines(new), n=0, lineterm=""))[2:]
        lines = [f"  {line[0]} {line[1:].strip()}" for line in diff if not line.startswith("@@")]
        if lines and not (isinstance(old, str) and isinstance(new, str) and old.split() == new.split()):
            return lines
        return ["  only spaces or line breaks differ"]
    return [f"  {sign} {json.dumps(value, ensure_ascii=False) if value is not None else '(not set)'}"
            for sign, value in (("-", old), ("+", new))]


def changes(saved: dict, kibana: dict) -> list:
    lines = []
    for name in sorted(saved.keys() | kibana.keys()):
        if saved.get(name) != kibana.get(name):
            lines += [f"{name}:"] + _changed(saved.get(name), kibana.get(name))
    return ["- repository, + Kibana"] + lines if lines else []


def compare(kibana_rules: list, folders: list, wanted=lambda name: True) -> list:
    """One Entry per rule and folder whose name in Kibana or in the README is wanted."""
    by_id = {rule["rule_id"]: rule for rule in kibana_rules}
    names = Counter(rule["name"] for rule in kibana_rules)
    by_name = {rule["name"]: rule for rule in kibana_rules}
    linked = {folder.rule["rule_id"] for folder in folders if folder.rule}
    entries, seen = [], set()
    for folder in folders:
        entry = Entry(folder.name, PROBLEM, folder, problem=folder.problem)
        rule = by_id.get(folder.rule["rule_id"]) if folder.rule else by_name.get(folder.name)
        if folder.rule is None and rule is not None and rule["rule_id"] in linked:
            rule = None  # it belongs to another folder
        if rule is not None:
            seen.add(rule["rule_id"])
        if not entry.problem and folder.rule is None and names[folder.name] > 1:
            entry.problem = "several rules in Kibana have this name"
            seen.update(r["rule_id"] for r in kibana_rules if r["name"] == folder.name)
        if not entry.problem:
            _fill(entry, folder, rule)
        if wanted(folder.name) or (rule is not None and wanted(rule["name"])):
            entries.append(entry)
    for rule in sorted(kibana_rules, key=lambda r: r["name"]):
        if rule["rule_id"] not in seen and wanted(rule["name"]):
            cleaned, warnings = clean_rule(rule)
            entries.append(Entry(rule["name"], KIBANA_ONLY, None, cleaned, warnings))
    return entries


def _fill(entry: Entry, folder: Folder, rule) -> None:
    if rule is None:
        entry.state = REPOSITORY_ONLY if folder.rule else NOT_READY
        return
    entry.rule, entry.warnings = clean_rule(rule)
    if rule["name"] != folder.name:
        entry.warnings.append(f"its name in Kibana is {rule['name']}")
    entry.problem = cannot_save(rule)
    if entry.problem:
        return
    if folder.rule is None:
        entry.state = KIBANA_ONLY
    else:
        entry.changes = changes(folder.rule, entry.rule)
        entry.state = DIFFERENT if entry.changes else SAME


def save_rule(entry: Entry) -> Path:
    """Write the Kibana rule to its folder, all or nothing. The entry is then "same"."""
    path = entry.folder.path / RULE_FILE
    text = json.dumps(entry.rule, ensure_ascii=False, sort_keys=True) + "\n"
    fd, tmp_path = tempfile.mkstemp(dir=str(path.parent), prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp_path, 0o644)  # mkstemp makes it private, but this file is meant for git
        os.replace(tmp_path, path)
    except BaseException:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise
    entry.folder.rule, entry.state, entry.changes = entry.rule, SAME, []
    return path


def to_send(entry: Entry, kibana_rules: list) -> dict:
    """What to send to Kibana for this entry. `kibana_rules` are read just
    before, so nobody's change since the list was made is overwritten."""
    saved = entry.folder.rule
    now = next((rule for rule in kibana_rules if rule["rule_id"] == saved["rule_id"]), None)
    if entry.state == REPOSITORY_ONLY:
        if now is not None:
            raise RuleError("it was created in Kibana meanwhile; read the list again")
        if any(rule["name"] == saved["name"] for rule in kibana_rules):
            raise RuleError("Kibana has another rule with this name")
        return dict(saved)  # switched off, see clean_rule()
    if now is None:
        raise RuleError("it was deleted in Kibana meanwhile; read the list again")
    if clean_rule(now)[0] != entry.rule:
        raise RuleError("it was changed in Kibana meanwhile; read the list again")
    if now["type"] != saved["type"]:
        raise RuleError(f"Kibana can't change a rule's type ({now['type']} to {saved['type']})")
    body = {name: value for name, value in saved.items() if name != "enabled"}
    if now.get("data_view_id"):
        if body.pop("index", None) != now.get("index"):
            raise RuleError("its index patterns differ, but in Kibana it uses a data view, which wins over them; "
                            "set the source to index patterns there first")
    return body

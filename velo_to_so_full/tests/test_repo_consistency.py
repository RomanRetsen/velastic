# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""Checks that the docs keep up with the mappings and detection rules.

Each test names the file to fix when it fails. CONTRIBUTING.md lists the
same steps as a checklist."""
import json
import re
import urllib.parse
from pathlib import Path

import pytest
import yaml

from rule_sync import RULE_FILE, clean_rule, load_folders

ROOT = Path(__file__).resolve().parents[2]
MAPPINGS = ROOT / "velo_to_so_full" / "mappings" / "elasticsearch"
RULES = ROOT / "detection-rules"
HUNTS = ROOT / "custom-velo-hunts"
STATUS = {"confirmed": "✅ Confirmed", "proposed": "🧪 Proposed"}
RULE_DIR_RE = re.compile(r"^(\d{2})-[a-z0-9]+(?:-[a-z0-9]+)*$")
SKIP_DIRS = {".git", ".venv", ".pytest_cache", "docs-gitignore", "__pycache__"}


def section(text: str, heading: str) -> str:
    """The text under a '## heading', up to the next '## '."""
    match = re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", text, flags=re.M | re.S)
    assert match, f"no '## {heading}' section"
    return match.group(1)


def mapping_files():
    return sorted(MAPPINGS.glob("*.yaml"))


def rule_dirs():
    return sorted(d for status in STATUS for d in (RULES / status).iterdir() if d.is_dir())


# --- mappings ---------------------------------------------------------------

@pytest.mark.parametrize("path", mapping_files(), ids=lambda p: p.stem)
def test_mapping_listed_in_readme(path):
    supported = section((ROOT / "README.md").read_text(), "Supported artifacts")
    artifact, _, source = path.stem.partition("@")
    assert f"`{artifact}`" in supported, f"add `{artifact}` to README.md, section Supported artifacts"
    if source:
        assert source in supported, f"add the source {source!r} next to `{artifact}` in README.md"


@pytest.mark.parametrize("path", [p for p in mapping_files() if p.stem.startswith("Custom.")],
                         ids=lambda p: p.stem)
def test_custom_mapping_has_its_artifact(path):
    artifact = path.stem.partition("@")[0]
    folder = HUNTS / artifact
    assert (folder / "README.md").is_file(), f"add custom-velo-hunts/{artifact}/README.md"
    definition = folder / f"{artifact}.yaml"
    assert definition.is_file(), f"add custom-velo-hunts/{artifact}/{artifact}.yaml"
    assert yaml.safe_load(definition.read_text())["name"] == artifact, f"name: in {definition.name} must be {artifact}"


@pytest.mark.parametrize("folder", sorted(d for d in HUNTS.iterdir() if d.is_dir()), ids=lambda d: d.name)
def test_custom_artifact_listed_in_index(folder):
    index = (HUNTS / "README.md").read_text()
    assert f"]({folder.name}/)" in index, f"add a row for {folder.name} to custom-velo-hunts/README.md"


def test_both_tools_map_the_same_artifacts():
    other = MAPPINGS.parent / "opensearch"
    ours, theirs = {p.name for p in mapping_files()}, {p.name for p in other.glob("*.yaml")}
    assert ours == theirs, f"in only one of mappings/elasticsearch/ and mappings/opensearch/: {sorted(ours ^ theirs)[:10]}"


# --- detection rules --------------------------------------------------------

def test_rule_numbers_are_unique():
    numbers = [RULE_DIR_RE.match(d.name).group(1) if RULE_DIR_RE.match(d.name) else d.name for d in rule_dirs()]
    bad = [d.name for d in rule_dirs() if not RULE_DIR_RE.match(d.name)]
    assert not bad, f"rule folders must be named NN-short-name (lower case, hyphens): {bad}"
    dupes = sorted({n for n in numbers if numbers.count(n) > 1})
    assert not dupes, f"rule numbers used twice: {dupes}"


@pytest.mark.parametrize("folder", rule_dirs(), ids=lambda d: f"{d.parent.name}/{d.name}")
def test_rule_readme_matches_its_folder(folder):
    readme = folder / "README.md"
    assert readme.is_file(), f"add {folder.relative_to(ROOT)}/README.md"
    text = readme.read_text()
    number = int(folder.name[:2])
    assert text.startswith(f"# {number}. "), f"{readme.relative_to(ROOT)} must start with '# {number}. <name>'"
    expected = STATUS[folder.parent.name]
    assert re.search(rf"^\| Status \| {expected}", text, flags=re.M), \
        f"{readme.relative_to(ROOT)}: the Status row must start with '{expected}' (the folder is {folder.parent.name}/)"


@pytest.mark.parametrize("folder", rule_dirs(), ids=lambda d: f"{d.parent.name}/{d.name}")
def test_rule_kibana_name_matches_title(folder):
    readme = folder / "README.md"
    text = readme.read_text()
    title = re.match(r"# \d+\. (.+)", text).group(1)
    row = re.search(r"^\| Kibana rule name \| `([^`]+)` \|", text, flags=re.M)
    assert row, f"{readme.relative_to(ROOT)}: add the row '| Kibana rule name | `[VElastic] {title}` |'"
    assert row.group(1) == f"[VElastic] {title}", \
        f"{readme.relative_to(ROOT)}: the Kibana rule name must be `[VElastic] {title}` (the title after '# NN. ')"
    index = (RULES / "README.md").read_text()
    assert f"[{title}]({folder.parent.name}/{folder.name}/)" in index, \
        f"detection-rules/README.md: the link text for {folder.name} must be the title, {title!r}"


@pytest.mark.parametrize("folder", rule_dirs(), ids=lambda d: f"{d.parent.name}/{d.name}")
def test_rule_listed_in_index_under_its_status(folder):
    index = (RULES / "README.md").read_text()
    link = f"]({folder.parent.name}/{folder.name}/)"
    assert index.count(link) == 1, f"detection-rules/README.md must link {folder.parent.name}/{folder.name}/ once"
    heading = "Confirmed rules" if folder.parent.name == "confirmed" else "Proposed rules"
    assert link in section(index, heading), f"move its row to '## {heading}' in detection-rules/README.md"


def test_index_links_only_existing_rules():
    index = (RULES / "README.md").read_text()
    for status, name in re.findall(r"\]\((confirmed|proposed)/([^/)]+)/\)", index):
        assert (RULES / status / name).is_dir(), (
            f"detection-rules/README.md links {status}/{name}/, which doesn't exist")


@pytest.mark.parametrize("path", sorted(RULES.glob("*/*/rule.ndjson")), ids=lambda p: p.parent.name)
def test_rule_export_is_clean(path):
    where = path.relative_to(ROOT)
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    assert len(rows) == 1, f"{where}: expected one line with one rule"
    assert clean_rule(rows[0])[0] == rows[0], f"{where}: save it with velastic_cli.py --rules-export"
    folder = next(f for f in load_folders(RULES) if f.path / RULE_FILE == path)
    assert not folder.problem, f"{where}: {folder.problem}"
    assert rows[0]["name"] == folder.name, f"{where}: the name must be {folder.name}, as in the README"


def test_confirmed_rules_have_their_export():
    missing = [d.name for d in sorted((RULES / "confirmed").iterdir()) if not (d / "rule.ndjson").is_file()]
    assert not missing, f"export these from Kibana as rule.ndjson: {missing}"


# --- links ------------------------------------------------------------------

def markdown_files():
    for path in sorted(ROOT.rglob("*.md")):
        if not SKIP_DIRS.intersection(path.relative_to(ROOT).parts):
            yield path


@pytest.mark.parametrize("path", list(markdown_files()), ids=lambda p: str(p.relative_to(ROOT)))
def test_relative_links_resolve(path):
    text = re.sub(r"```.*?```", "", path.read_text(), flags=re.S)
    broken = []
    for target in re.findall(r"\]\(([^)#\s]+)(?:#[^)]*)?\)", text):
        if target.startswith(("http://", "https://", "mailto:")) or target.endswith("rule.ndjson"):
            continue  # rule.ndjson: see test_confirmed_rules_have_their_export
        if not (path.parent / urllib.parse.unquote(target)).exists():
            broken.append(target)
    assert not broken, f"broken links in {path.relative_to(ROOT)}: {broken}"

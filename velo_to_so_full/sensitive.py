# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""Mappings whose rows hold secrets or personal data. They are exported like
any other only when the allow_sensitive option is on (off by default), because
the values become searchable in Elasticsearch by anyone who can read the data
stream. A launch or an export that includes one logs a warning either way.

Names are mapping names: an artifact, or Artifact/Source. Add a name here when
a new mapping holds such data."""
import product
from velastic_log import log

SENSITIVE = {
    "Exchange.Windows.MobaXterm.Passwords": "saved MobaXterm passwords",
    "Exchange.Windows.WinSCP.Passwords": "saved WinSCP passwords",
    "Exchange.Windows.Sys.BitLocker": "BitLocker recovery passwords",
    "Linux.Ssh.PrivateKeys": "SSH private keys",
    "Windows.Forensics.SAM/Parsed": "SAM account records with supplemental credentials",
    "Windows.Applications.Chrome.Cookies": "browser session cookies",
    "Generic.Collectors.SQLECmd/Chromium Browser Cookies": "browser session cookies",
    "Generic.Collectors.SQLECmd/Firefox Cookies": "browser session cookies",
    "Generic.Forensic.SQLiteHunter/Chromium Browser_Cookies": "browser session cookies",
    "Generic.Forensic.SQLiteHunter/Firefox Cookies": "browser session cookies",
    "Generic.Collectors.SQLECmd/API Keys": "API keys",
    "Generic.Collectors.SQLECmd/Chromium Browser Masked Credit Cards": "payment card details",
    "Generic.Forensic.SQLiteHunter/Chromium Browser Autofill_Masked Credit Cards": "payment card details",
    "Generic.Collectors.SQLECmd/Order payment type and amount, ordered": "customer payment records",
    "Generic.Collectors.SQLECmd/Chromium Browser Autofill Entries": "browser autofill entries (personal data)",
    "Generic.Collectors.SQLECmd/Chromium Browser Autofill Profiles": "browser autofill profiles (personal data)",
    "Generic.Forensic.SQLiteHunter/Chromium Browser Autofill_Profiles": "browser autofill profiles (personal data)",
    "Generic.Forensic.SQLiteHunter/Edge Browser Autofill_CombinedAutofill": "browser autofill entries (personal data)",
    "Exchange.Windows.Forensics.Clipboard": "clipboard contents",
    "Nester.Exchange.Windows.Forensics.Clipboard": "clipboard contents",
    "Generic.Forensic.SQLiteHunter/Windows Activities Cache_Clipboard": "clipboard contents",
    "Generic.Collectors.SQLECmd/Windows Your Phone Phone Database SMS Messages": "SMS message texts",
    "Generic.Collectors.SQLECmd/Windows EventTranscript.db Inking Typing and Speech Utterance":
        "typing, inking and speech telemetry",
}


def sensitive_mappings(names, table: dict | None = None) -> dict:
    """{name: what it holds} for the mapping names in `names` that are sensitive."""
    table = SENSITIVE if table is None else table
    return {name: table[name] for name in names if name in table}


def sensitive_launch(artifacts, table: dict | None = None) -> dict:
    """{mapping name: what it holds} for the sensitive mappings a hunt of
    `artifacts` produces (a hunt runs an artifact with all its sources)."""
    table = SENSITIVE if table is None else table
    return {name: what for name, what in table.items() if name.split("/", 1)[0] in artifacts}


def describe_sensitive(found: dict) -> str:
    return "; ".join(f"{name} ({what})" for name, what in found.items())


def warn_sensitive(hunt_id: str, found: dict, doing: str, allowed: bool = True) -> None:
    """One warning listing the sensitive data a hunt holds; nothing if none.
    `allowed`: whether the allow_sensitive option is on."""
    if not found:
        return
    effect = (f"In {product.current().server} it is searchable by anyone who can read logs-velociraptor.*" if allowed
              else "It won't be exported unless allow_sensitive is turned on")
    log.warning(f"{doing} {hunt_id}, which holds sensitive data: {describe_sensitive(found)}. {effect}")

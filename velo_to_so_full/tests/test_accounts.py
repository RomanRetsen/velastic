# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
import time

import pytest

import accounts as ac
from velociraptor import CollectionProgress

NOW = 1_798_600_000.0
ANNA, BOB, ADMIN1, ADMIN2 = "S-1-5-21-9-9-9-1001", "S-1-5-21-9-9-9-1002", "S-1-5-21-1-1-1-500", "S-1-5-21-2-2-2-500"


def row(client_id="C.1", sid=ANNA, user="anna", logon_type=2, count=1, domain="CORP", ip="-", outbound="",
        days_ago=0, computer="PC1.corp.local", workstation="-"):
    at = NOW - days_ago * ac.DAY
    return {"ClientId": client_id, "Kind": "logon", "Computer": computer, "Sid": sid, "User": user,
            "Domain": domain, "LogonType": logon_type, "Ip": ip, "Workstation": workstation, "Outbound": outbound,
            "Day": int(at // ac.DAY), "Count": count, "First": at - 60, "Last": at}


def other(client_id="C.1", days_ago=6.9):
    """The logons of services and computers, which are left out; the first was days_ago."""
    return {"ClientId": client_id, "Kind": "other logon", "Computer": "PC1.corp.local", "Sid": "", "User": "",
            "Domain": "", "LogonType": -1, "Ip": "", "Outbound": "", "Day": 0, "Count": 5,
            "First": NOW - days_ago * ac.DAY, "Last": NOW}


def progress(answered=("C.1", "C.2"), failed=(), waiting=(), unasked=(), offline=(), addresses=None):
    names = {f"C.{n}": f"PC{n}" for n in range(1, 10)}
    return CollectionProgress(names, *(frozenset(ids) for ids in (answered, failed, waiting, unasked, offline)),
                              addresses or {})


def snap(*rows, **kwargs):
    return ac.build([other("C.1"), other("C.2"), *rows], progress(**kwargs), NOW)


def baseline_of(snapshot):
    return {client_id: dict(combos) for client_id, combos in ac.totals(snapshot).items()}


def cells(snapshot, news=None, **kwargs):
    """{(account label, computer): text}"""
    table = ac.table(snapshot, news or {}, **kwargs)
    return {(snapshot.labels[a], snapshot.computers[c].name): cell.text for (a, c), cell in table.cells.items()}


def test_logons_are_counted_per_account_and_computer():
    snapshot = snap(row(count=3), row(logon_type=11, count=2, user="ANNA"), row("C.2", logon_type=10),
                    row(logon_type=4, count=500))
    assert cells(snapshot) == {("CORP\\anna", "PC1"): "5", ("CORP\\anna", "PC2"): "1"}
    assert cells(snapshot, background=True)["CORP\\anna", "PC1"] == "505"
    assert cells(snapshot, group=ac.RDP) == {("CORP\\anna", "PC2"): "1"}


@pytest.mark.parametrize("logon_type, group", [
    (2, ac.KEYBOARD), (11, ac.KEYBOARD), (10, ac.RDP), (12, ac.RDP), (9, ac.OTHER), (7, ac.UNLOCK), (13, ac.UNLOCK),
    (0, ac.BACKGROUND), (3, ac.NETWORK), (8, ac.NETWORK), (4, ac.BACKGROUND), (5, ac.BACKGROUND),
    (99, ac.BACKGROUND)])
def test_groups(logon_type, group):
    assert snap(row(logon_type=logon_type)).uses[0].group == group


def test_network_logons_from_another_computer_are_shown():
    snapshot = snap(row(logon_type=3, workstation="DESKTOP-7", count=5), row("C.2", logon_type=3, ip="::1"))
    assert [use.group for use in snapshot.uses] == [ac.NETWORK, ac.BACKGROUND]
    assert cells(snapshot) == {("CORP\\anna", "PC1"): "5"}
    known = baseline_of(snap(row()))
    assert ac.compare(snapshot, known)["C.1", (ANNA, ac.NETWORK, "")] == ac.NEW_WAY


def test_local_accounts_share_a_row_but_are_compared_separately():
    first = row("C.1", ADMIN1, "Admin", domain="PC1")
    snapshot = snap(first, row("C.2", ADMIN2, "admin", domain="pc2", computer="PC2"))
    assert list(cells(snapshot).values()) == ["1", "1"] and len(ac.table(snapshot, {}).accounts) == 1
    # The same name on PC2, but PC2's baseline knows another SID.
    news = ac.compare(snapshot, {"C.1": {(ADMIN1, ac.KEYBOARD, ""): 1}, "C.2": {(BOB, ac.KEYBOARD, ""): 1}})
    assert news == {("C.2", (ADMIN2, ac.KEYBOARD, "")): ac.NEW_ACCOUNT}


@pytest.mark.parametrize("kwargs, label", [
    ({"domain": "WORKSTATION-NAM", "computer": "workstation-name-long.lab"}, "anna (local)"),
    ({"domain": "MicrosoftAccount", "user": "a@example.com"}, "a@example.com (Microsoft account)"),
    ({"domain": "-", "user": "anna@corp.local"}, "anna@corp.local"),
    ({"domain": "", "user": None}, ANNA)])
def test_names(kwargs, label):
    assert list(snap(row(**kwargs)).labels.values()) == [label]


def test_a_name_with_its_domain_is_preferred():
    assert list(snap(row(days_ago=2), row(user="anna@corp.local", domain="-")).labels.values()) == ["CORP\\anna"]


def test_the_short_domain_name_is_preferred_on_every_computer():
    kerberos = {"domain": "CORP.LOCAL", "logon_type": 3}
    for rows in ([row(days_ago=2), row("C.2", **kerberos)], [row(**kerberos), row("C.2", days_ago=2)]):
        assert list(snap(*rows).labels.values()) == ["CORP\\anna"]


def test_what_counts_as_new():
    old = snap(row(), row("C.2", BOB, "bob"))
    known = baseline_of(old)
    now = snap(row(count=900), row(logon_type=10), row(sid="S-1-5-21-9-9-9-1", user="eve"), row("C.2"),
               row("C.2", BOB, "bob", logon_type=9, outbound="CORP\\da"))
    assert ac.compare(now, known) == {
        ("C.1", (ANNA, ac.RDP, "")): ac.NEW_WAY,
        ("C.1", ("S-1-5-21-9-9-9-1", ac.KEYBOARD, "")): ac.NEW_ACCOUNT,
        ("C.2", (ANNA, ac.KEYBOARD, "")): ac.NEW_COMPUTER,
        ("C.2", (BOB, ac.OTHER, "corp\\da")): ac.NEW_WAY}
    assert ac.compare(old, known) == {}


def test_borrowed_accounts_are_compared_one_by_one():
    known = baseline_of(snap(row(logon_type=9, outbound="CORP\\Admin")))
    now = snap(row(logon_type=9, outbound="corp\\admin"), row(logon_type=9, outbound="CORP\\da"),
               row(logon_type=9, outbound="-\\-"))
    assert set(ac.compare(now, known)) == {("C.1", (ANNA, ac.OTHER, "corp\\da")), ("C.1", (ANNA, ac.OTHER, ""))}


def test_an_unlock_is_new_only_with_its_account():
    known = baseline_of(snap(row()))
    assert ac.compare(snap(row(logon_type=7)), known) == {}
    assert list(ac.compare(snap(row(sid=BOB, logon_type=7)), known).values()) == [ac.NEW_ACCOUNT]
    assert cells(snap(row(logon_type=7, count=4))) == {("CORP\\anna", "PC1"): "unlock"}


def test_a_computer_outside_the_baseline_is_not_compared():
    known = baseline_of(ac.build([other("C.1"), row()], progress(answered=("C.1",)), NOW))
    snapshot = snap(row(), row("C.2", BOB, "bob"))
    news = ac.compare(snapshot, known)
    assert news == {}
    assert ac.summary(snapshot, news, known).endswith(" 0 new. 1 not compared: not in the baseline yet.")


def test_background_changes_are_counted_apart():
    known = baseline_of(snap(row()))
    snapshot = snap(row(), row("C.2", logon_type=4), row("C.2", logon_type=5), row("C.2", BOB, "bob"))
    known["C.2"] = {}
    news = ac.compare(snapshot, known)
    assert ac.count_new(snapshot, news) == (1, 1)
    assert cells(snapshot, news, only_new=True) == {("CORP\\bob", "PC2"): "1  new"}
    assert ("CORP\\anna", "PC2") in cells(snapshot, news, only_new=True, background=True)


def test_changes_come_first_then_the_busiest():
    snapshot = snap(row(count=9), row(sid="S-1-5-21-9-9-9-3", user="carl", count=50), row("C.2", BOB, "bob"))
    known = baseline_of(snapshot)
    del known["C.2"][BOB, ac.KEYBOARD, ""]
    table = ac.table(snapshot, ac.compare(snapshot, known))
    assert [snapshot.labels[a] for a in table.accounts] == ["CORP\\bob", "CORP\\carl", "CORP\\anna"]
    assert table.computers == ["C.2", "C.1"]


def test_searching_accounts_and_computers():
    snapshot = snap(row(), row("C.2"), row("C.2", BOB, "bob"))
    found = ac.table(snapshot, {}, matches=lambda text: "bob" in text or "PC1" in text)
    assert set(found.cells) == {(ANNA, "C.1"), (BOB, "C.2")}


def test_notes_say_what_is_missing():
    rows = [row(days_ago=1), other("C.1", days_ago=2), other("C.2")]
    snapshot = ac.build(rows, progress(answered=("C.1", "C.2", "C.3", "C.6"), failed=("C.3",), waiting=("C.4",),
                                       offline=("C.5",)), NOW)
    assert ac.notes(snapshot) == [
        "The first logon event is only this many days old, so the log may not go back further, or the computer was "
        "off: PC1 (2.0)",
        "No logon events at all, is auditing on, or was the log cleared? PC6",
        "Failed or ran out of time, may be incomplete: PC3",
        "No answer yet: PC4"]
    assert ac.summary(snapshot, {}, {}).startswith("4 of 5 online Windows computers answered, 1 offline.")
    assert "No baseline yet" in ac.summary(snapshot, {}, {})


def test_an_empty_table_is_explained():
    assert "Nobody logged on" in ac.summary(snap(), {}, {})
    assert "Nobody" not in ac.summary(snap(row(logon_type=4)), {}, {})  # hidden background logons


def test_a_computer_that_is_still_reading_is_left_out():
    snapshot = snap(row(), row("C.2"), answered=("C.2",), waiting=("C.1",))
    assert set(snapshot.computers) == {"C.2"} and snapshot.waiting == ["PC1"]
    assert cells(snapshot) == {("CORP\\anna", "PC2"): "1"}


def test_two_clients_with_one_name_are_told_apart():
    both = CollectionProgress({"C.1": "PC1", "C.2": "pc1"}, frozenset({"C.1", "C.2"}), *[frozenset()] * 4)
    snapshot = ac.build([other("C.1"), other("C.2")], both, NOW)
    assert [c.name for c in snapshot.computers.values()].count("PC1 (C.1)") == 1


def test_details():
    known = baseline_of(snap(row(count=4)))
    snapshot = snap(row(count=5, days_ago=1), row(logon_type=7, ip="10.0.0.9", count=2), row(logon_type=4, count=70),
                    row(logon_type=9, ip="::1", outbound="CORP\\da", count=1))
    text = ac.details(snapshot, ac.compare(snapshot, known), known, ANNA, "C.1")
    for line in ["CORP\\anna", "on PC1", "NEW: first use of CORP\\da's credentials here",
                 "NEW: first time here: background", "At the keyboard: 5 (baseline: 4)", "  type 2, interactive: 5",
                 "  as CORP\\da", "  from 10.0.0.9", "  (from another computer: a remote desktop reconnect)",
                 "  from same computer",
                 "Background: 70", ANNA]:
        assert line in text.splitlines()
    assert "::1" not in text
    days = [line for line in text.splitlines() if line.startswith("  1")]
    assert len(days) == 8 and days[-2].endswith("█" * 12 + " 5") and days[0].endswith("·")


def test_details_of_a_computer_that_is_not_compared():
    assert "This computer is not in the baseline yet." in ac.details(snap(row()), {}, {}, ANNA, "C.1")


@pytest.mark.parametrize("kwargs, source", [
    ({"logon_type": 2, "ip": "127.0.0.1", "workstation": "PC1"}, ac.SAME),
    ({"logon_type": 2}, ac.SAME),
    ({"logon_type": 7, "workstation": "PC1"}, ac.SAME),
    ({"logon_type": 3, "workstation": "DESKTOP-7"}, "DESKTOP-7"),              # NTLM, as seen on a real server
    ({"logon_type": 3, "workstation": "DESKTOP-7", "ip": "10.0.0.7"}, "DESKTOP-7 (10.0.0.7)"),
    ({"logon_type": 3, "ip": "10.0.0.8"}, "LAPTOP (10.0.0.8)"),                # Kerberos: the name of the client
    ({"logon_type": 3, "ip": "::ffff:10.0.0.9"}, "10.0.0.9"),
    ({"logon_type": 10, "workstation": "PC1", "ip": "10.0.0.9"}, "10.0.0.9"),  # its own name, but another's address
    ({"logon_type": 3}, ""), ({"logon_type": 10}, "")])
def test_sources(kwargs, source):
    assert snap(row(**kwargs), addresses={"10.0.0.8": "LAPTOP"}).uses[0].source == source


def test_routes_show_source_target_and_logon_type():
    snapshot = snap(row(count=2, days_ago=1), row(count=3), row("C.2", logon_type=9, outbound="CORP\\da", days_ago=2),
                    row("C.2", logon_type=3, workstation="PC1", computer="PC2", count=5),
                    row(logon_type=5, days_ago=3))
    news = {("C.2", (ANNA, ac.OTHER, "corp\\da")): ac.NEW_WAY}
    found = [(r.client_id, r.logon_type, r.source, r.count, r.new)
             for r in ac.routes(ac.table(snapshot, news, background=True), news)]
    assert found == [("C.2", 9, ac.SAME, 1, ac.NEW_WAY), ("C.1", 2, ac.SAME, 5, 0), ("C.2", 3, "PC1", 5, 0),
                     ("C.1", 5, ac.SAME, 1, 0)]
    assert len(ac.routes(ac.table(snapshot, news), news)) == 3  # the same filters as the table
    assert ac.type_text(9, "CORP\\da") == "9: new credentials, as CORP\\da" and ac.type_text(99) == "99: unknown"


def test_searching_by_source():
    snapshot = snap(row(), row("C.2", logon_type=10, ip="10.0.0.9"))
    assert list(ac.table(snapshot, {}, matches=lambda text: "10.0.0.9" in text).cells) == [(ANNA, "C.2")]


def test_heat_grows_with_the_logarithm():
    assert ac.heat(0, 0) == ac.heat(0, 100) == 0 and ac.heat(100, 100) == 1
    assert 0.4 < ac.heat(9, 100) < 0.6


def test_a_thousand_computers_are_fast():
    rows = [row(f"C.{c}", f"S-{a}", f"user{a}", count=a + 1) for c in range(1000) for a in range(30)]
    snapshot = ac.build(rows, progress(answered=[f"C.{c}" for c in range(1000)]), NOW)
    started = time.perf_counter()
    table = ac.table(snapshot, ac.compare(snapshot, baseline_of(snapshot)))
    assert len(table.cells) == 30_000 and time.perf_counter() - started < 5

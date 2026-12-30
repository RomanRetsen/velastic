# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""Which accounts were used on which Windows computers, and what is new
compared with the baseline. Works on the totals of velociraptor.account_rows();
no Qt, no network."""
import datetime
import math
from collections import Counter, defaultdict
from dataclasses import dataclass

KEYBOARD, RDP, OTHER, NETWORK = "keyboard", "rdp", "other", "network"
UNLOCK, BACKGROUND = "unlock", "background"
GROUPS = {KEYBOARD: "At the keyboard", RDP: "Remote desktop", OTHER: "Other credentials",
          NETWORK: "From the network", UNLOCK: "Unlock", BACKGROUND: "Background"}
GROUP_OF_TYPE = {2: KEYBOARD, 11: KEYBOARD, 10: RDP, 12: RDP, 9: OTHER, 7: UNLOCK, 13: UNLOCK}  # others: background
TYPE_NAMES = {0: "system", 2: "interactive", 3: "network", 4: "batch job", 5: "service", 7: "unlock",
              8: "network, clear text", 9: "new credentials", 10: "remote desktop", 11: "cached credentials",
              12: "remote desktop, cached", 13: "unlock, cached"}
LOOPBACK = ("::1", "127.0.0.1", "0.0.0.0", "::")
SAME = "same computer"
FROM_ELSEWHERE = (3, 8, 10, 12)  # for the others, a source that Windows didn't record is the computer itself
DAY = 86400
DAYS_BACK = 7

NEW_ACCOUNT, NEW_WAY, NEW_COMPUTER = 1, 2, 3  # the most serious first


@dataclass(frozen=True)
class Use:
    """One result row: an account on a computer, one logon type, source and day."""
    client_id: str
    sid: str
    account: str   # the table row it belongs to
    group: str
    logon_type: int
    source: str    # where the logon came from: a computer, SAME, or "" if Windows didn't record it
    outbound: str  # type 9: the account whose credentials were used
    day: int       # days since 1970, UTC
    count: int
    first: float
    last: float

    @property
    def combo(self) -> tuple:
        """What the baseline approves, for one computer."""
        return self.sid, self.group, self.outbound.lower()


@dataclass(frozen=True)
class Computer:
    client_id: str
    name: str
    days: float | None = None  # age of its first logon event, if that isn't near the start of the period
    no_logons: bool = False    # not even one of a service: is auditing on?
    failed: bool = False


@dataclass(frozen=True)
class Snapshot:
    computers: dict  # {client ID: Computer} of those that answered
    labels: dict     # {account: name to show}
    uses: list
    waiting: list    # names of online computers that didn't answer
    offline: list
    collected: float


@dataclass(frozen=True)
class Cell:
    uses: tuple
    count: int  # without unlocks
    new: int    # 0, or the most serious of NEW_ACCOUNT, NEW_WAY, NEW_COMPUTER

    @property
    def text(self) -> str:
        return (f"{self.count:,}" if self.count else "unlock") + ("  new" if self.new else "")


@dataclass(frozen=True)
class Table:
    accounts: list
    computers: list
    cells: dict  # {(account, client ID): Cell}


# ---- reading the rows ----------------------------------------------------------

def _text(value) -> str:
    value = str(value if value is not None else "").strip()
    return "" if value in ("-", "<nil>") else value


def _outbound(value) -> str:
    domain, _, user = str(value or "").rpartition("\\")
    domain, user = _text(domain), _text(user)
    return f"{domain}\\{user}" if domain and user else user


def _account(sid: str, user: str, domain: str, computer: str) -> tuple:
    """(row key, name to show). Local accounts of the same name share a row,
    although their SIDs differ; other accounts are told apart by SID."""
    if domain.lower() == computer.partition(".")[0][:15].lower():  # Windows cuts the name at 15
        return f"local:{user.lower()}", f"{user} (local)"
    if domain.lower() == "microsoftaccount":
        return f"microsoft:{user.lower()}", f"{user} (Microsoft account)"
    return sid, f"{domain}\\{user}" if domain else user or sid


def _group(logon_type: int, source: str) -> str:
    """Network logons (PowerShell remoting, file shares, ...) are background only if they
    came from the computer itself; an unknown source counts as another computer."""
    if logon_type in (3, 8) and source != SAME:
        return NETWORK
    return GROUP_OF_TYPE.get(logon_type, BACKGROUND)


def _source(ip: str, workstation: str, logon_type: int, computer: str, addresses: dict) -> str:
    """The computer a logon came from. For a network logon Windows records an
    address, a name or both; for remote desktop the name is the target's own."""
    ip = ip.removeprefix("::ffff:")
    name = "" if workstation.lower() == computer.partition(".")[0][:15].lower() else workstation
    if ip in LOOPBACK or (not ip and not name and (workstation or logon_type not in FROM_ELSEWHERE)):
        return SAME
    name = name.lstrip("\\") or addresses.get(ip, "")
    return f"{name} ({ip})" if name and ip else name or ip


def _name_quality(row: dict) -> tuple:
    """Windows writes one account as CORP\\anna, corp.local\\anna (Kerberos) or
    anna@corp.local: prefer them in this order, then the newest."""
    domain = _text(row["Domain"])
    return bool(domain), "." not in domain, row["Last"]


def _computer(client_id: str, name: str, rows: list, failed: bool, collected: float) -> Computer:
    # Services log on all the time, so a day without any logon event means no log, or a computer that was off.
    days = (collected - min(row["First"] for row in rows)) / DAY if rows else None
    return Computer(client_id, name, days=max(0.0, days) if rows and days < DAYS_BACK - 1 else None,
                    no_logons=not rows, failed=failed)


def build(rows: list, progress, collected: float) -> Snapshot:
    """`progress` is the velociraptor.CollectionProgress of the hunt, read before
    `rows`. A computer that is still reading sends its events in parts, so its
    counts would be too low: it is left out until it has finished."""
    by_client = defaultdict(list)
    for row in rows:
        if row["ClientId"] in progress.answered:
            by_client[row["ClientId"]].append(row)
    ids = progress.answered
    names = {c: progress.names.get(c) or (_text(by_client[c][0].get("Computer")) if by_client[c] else "") or c
             for c in ids}
    same = Counter(name.lower() for name in names.values())  # a computer that was enrolled twice
    computers = {c: _computer(c, name if same[name.lower()] == 1 else f"{name} ({c})", by_client[c],
                              c in progress.failed, collected) for c, name in names.items()}
    uses, labels = [], {}
    for client_id, its_rows in by_client.items():
        logons = [row for row in its_rows if row["Kind"] == "logon"]
        accounts = {}
        for row in sorted(logons, key=_name_quality):
            key, label = accounts[row["Sid"]] = _account(row["Sid"], _text(row["User"]), _text(row["Domain"]),
                                                         _text(row["Computer"]))
            # Also over all computers: the best name wins, not the one of the last computer.
            labels[key] = max(labels.get(key, (_name_quality(row), label)), (_name_quality(row), label))
        for row in logons:
            source = _source(_text(row["Ip"]), _text(row["Workstation"]), row["LogonType"], _text(row["Computer"]),
                             progress.addresses)
            uses.append(Use(client_id, row["Sid"], accounts[row["Sid"]][0],
                            _group(row["LogonType"], source), row["LogonType"],
                            source, _outbound(row["Outbound"]), row["Day"], row["Count"], row["First"],
                            row["Last"]))
    labels = {key: label for key, (_quality, label) in labels.items()}
    return Snapshot(computers, labels, uses, sorted(progress.names[c] for c in progress.waiting),
                    sorted(progress.names[c] for c in progress.offline), collected)


# ---- comparing -----------------------------------------------------------------

def totals(snapshot: Snapshot) -> dict:
    """{client ID: {combo: number of logons}}."""
    result = {client_id: Counter() for client_id in snapshot.computers}
    for use in snapshot.uses:
        result[use.client_id][use.combo] += use.count
    return result


def compare(snapshot: Snapshot, baseline: dict) -> dict:
    """{(client ID, combo): NEW_...}. `baseline` is {client ID: {combo: count}};
    a computer that isn't in it isn't compared."""
    known_anywhere = {sid for combos in baseline.values() for sid, _group, _outbound in combos}
    news = {}
    for client_id, combos in totals(snapshot).items():
        if client_id not in baseline:
            continue
        known_here = {sid for sid, _group, _outbound in baseline[client_id]}
        for combo in combos:
            sid, group, _outbound = combo
            if combo in baseline[client_id] or (group == UNLOCK and sid in known_here):
                continue
            news[client_id, combo] = (NEW_ACCOUNT if sid not in known_anywhere
                                      else NEW_WAY if sid in known_here else NEW_COMPUTER)
    return news


def count_new(snapshot: Snapshot, news: dict) -> tuple:
    """(cells with something new, cells with new background logons)."""
    shown, background = set(), set()
    for use in snapshot.uses:
        if (use.client_id, use.combo) in news:
            (background if use.group == BACKGROUND else shown).add((use.account, use.client_id))
    return len(shown), len(background)


# ---- the table -----------------------------------------------------------------

def table(snapshot: Snapshot, news: dict, group: str = "", background: bool = False, only_new: bool = False,
          matches=lambda text: True) -> Table:
    """`group`: one of GROUPS, or "" for all but the background, which
    `background` adds. `matches(text)` decides on "account computer sources"."""
    groups = {group} if group else GROUPS.keys() - {BACKGROUND}
    if background:
        groups = groups | {BACKGROUND}
    found = defaultdict(list)
    for use in snapshot.uses:
        if use.group in groups:
            found[use.account, use.client_id].append(use)
    cells = {}
    for (account, client_id), uses in found.items():
        new = min((news[client_id, use.combo] for use in uses if (client_id, use.combo) in news), default=0)
        text = " ".join([snapshot.labels[account], snapshot.computers[client_id].name, *{use.source for use in uses}])
        if (new or not only_new) and matches(text):
            cells[account, client_id] = Cell(tuple(uses), sum(u.count for u in uses if u.group != UNLOCK), new)
    total, new_accounts, new_computers = Counter(), set(), set()
    for (account, client_id), cell in cells.items():
        total[account] += cell.count
        if cell.new:
            new_accounts.add(account)
            new_computers.add(client_id)
    return Table(sorted({account for account, _client in cells},
                        key=lambda a: (a not in new_accounts, -total[a], snapshot.labels[a].lower())),
                 sorted({client_id for _account_key, client_id in cells},
                        key=lambda c: (c not in new_computers, snapshot.computers[c].name.lower())), cells)


@dataclass(frozen=True)
class Route:
    """One line of the list: an account from a source to a target, by one logon type."""
    account: str
    client_id: str
    logon_type: int
    source: str
    outbound: str
    count: int
    last: float
    new: int


def routes(shown: Table, news: dict) -> list:
    """What the table shows, with source, target and logon type; changes and the newest first."""
    found = defaultdict(list)
    for (account, client_id), cell in shown.cells.items():
        for use in cell.uses:
            found[account, client_id, use.logon_type, use.source, use.outbound].append(use)
    result = [Route(*key, sum(use.count for use in uses), max(use.last for use in uses),
                    news.get((key[1], uses[0].combo), 0)) for key, uses in found.items()]
    return sorted(result, key=lambda route: (not route.new, -route.last))


def type_text(logon_type: int, outbound: str = "") -> str:
    return f"{logon_type}: {TYPE_NAMES.get(logon_type, 'unknown')}" + (f", as {outbound}" if outbound else "")


def heat(count: int, most: int) -> float:
    """0 to 1, on a logarithmic scale: 5 and 50 logons differ more than 500 and 550."""
    return math.log1p(count) / math.log1p(most) if most else 0.0


# ---- texts ---------------------------------------------------------------------

def when(timestamp: float) -> str:
    return datetime.datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M")


def _reason(new: int, use: Use) -> str:
    if new == NEW_ACCOUNT:
        return "this account is in no computer's baseline"
    if new == NEW_COMPUTER:
        return "this account was not used on this computer before"
    if use.outbound:
        return f"first use of {use.outbound}'s credentials here"
    return f"first time here: {GROUPS[use.group].lower()}"


def details(snapshot: Snapshot, news: dict, baseline: dict, account: str, client_id: str) -> str:
    """Everything known about an account on a computer, background included."""
    uses = [use for use in snapshot.uses if (use.account, use.client_id) == (account, client_id)]
    lines = [snapshot.labels[account], f"on {snapshot.computers[client_id].name}", ""]
    reasons = {_reason(news[client_id, use.combo], use) for use in uses if (client_id, use.combo) in news}
    if reasons:
        lines += [f"NEW: {reason}" for reason in sorted(reasons)] + [""]
    elif client_id not in baseline:
        lines += ["This computer is not in the baseline yet.", ""]
    for group, title in GROUPS.items():
        its_uses = [use for use in uses if use.group == group]
        if not its_uses:
            continue
        before = sum(baseline.get(client_id, {}).get(combo, 0) for combo in {use.combo for use in its_uses})
        lines.append(f"{title}: {sum(u.count for u in its_uses):,}" + (f" (baseline: {before:,})" if before else ""))
        types = Counter()
        for use in its_uses:
            types[use.logon_type] += use.count
        lines += [f"  type {t}, {TYPE_NAMES.get(t, 'unknown')}: {n:,}" for t, n in sorted(types.items())]
        lines.append(f"  first {when(min(u.first for u in its_uses))}")
        lines.append(f"  last  {when(max(u.last for u in its_uses))}")
        lines += [f"  as {name}" for name in sorted({u.outbound for u in its_uses if u.outbound})]
        sources = sorted({u.source for u in its_uses if u.source})
        lines += [f"  from {source}" for source in sources]
        if group == UNLOCK and any(source != SAME for source in sources):
            lines.append("  (from another computer: a remote desktop reconnect)")
        lines.append("")
    lines += ["Per day (UTC), without background:"] + _bars(snapshot, uses)
    sids = sorted({use.sid for use in uses})
    return "\n".join(lines + ["", *sids])


def _bars(snapshot: Snapshot, uses: list) -> list:
    per_day = Counter()
    for use in uses:
        if use.group != BACKGROUND:
            per_day[use.day] += use.count
    last = max([int(snapshot.collected // DAY), *per_day])
    most = max(per_day.values(), default=0)
    lines = []
    for day in range(last - DAYS_BACK, last + 1):  # 7 days back touch 8 dates
        date = datetime.date(1970, 1, 1) + datetime.timedelta(days=day)
        bar = "█" * math.ceil(12 * per_day[day] / most) if most else ""
        lines.append(f"  {date:%m-%d} {bar} {per_day[day] or '·'}".replace("  ·", " ·"))
    return lines


def _names(names: list, limit: int = 5) -> str:
    more = f" and {len(names) - limit} more" if len(names) > limit else ""
    return ", ".join(names[:limit]) + more


def notes(snapshot: Snapshot, limit: int = 5) -> list:
    """What makes the result incomplete, one line per cause."""
    computers = sorted(snapshot.computers.values(), key=lambda c: c.name.lower())
    short = [f"{c.name} ({c.days:.1f})" for c in computers if c.days is not None]
    silent = [c.name for c in computers if c.no_logons and not c.failed]
    failed = [c.name for c in computers if c.failed]
    lines = []
    if short:
        lines.append("The first logon event is only this many days old, so the log may not go back further, or the "
                     f"computer was off: {_names(short, limit)}")
    if silent:
        lines.append(f"No logon events at all, is auditing on, or was the log cleared? {_names(silent, limit)}")
    if failed:
        lines.append(f"Failed or ran out of time, may be incomplete: {_names(failed, limit)}")
    if snapshot.waiting:
        lines.append(f"No answer yet: {_names(snapshot.waiting, limit)}")
    return lines


def summary(snapshot: Snapshot, news: dict, baseline: dict) -> str:
    answered, online = len(snapshot.computers), len(snapshot.computers) + len(snapshot.waiting)
    text = f"{answered} of {online} online Windows computers answered, {len(snapshot.offline)} offline."
    text += f" Collected {when(snapshot.collected)}."
    if snapshot.computers and not snapshot.uses:
        text += " Nobody logged on: only Windows' own accounts did, if any."
    if not baseline:
        return text + " No baseline yet: review the list, then press Save as baseline."
    text += f" {count_new(snapshot, news)[0]} new."
    missing = sum(client_id not in baseline for client_id in snapshot.computers)
    return text + (f" {missing} not compared: not in the baseline yet." if missing else "")

"""Measure the mail rules on real headers, and store nothing.  OWNER: ingest I2.

    uv run python -m app.mail_dryrun                 # window from the oldest open opportunity
    uv run python -m app.mail_dryrun --show 20       # more sample subjects per bucket

Plan: `requirements/email_calendar_plan.md` I2. Runs the D2 rules as Gmail
queries, reads `format=metadata` for what they admit (headers, never a body),
runs the D3 ladder, and prints counts. It writes nothing: not to the database,
not to disk. The printout names real companies, so it stays in the terminal;
the plan records only the aggregate numbers.

What it decides: whether the deterministic ladder routes enough mail to ship
I3 as planned, or D3 needs a model step for the unrouted share; and which
rules (job boards, short names) are signal or noise.
"""

import argparse
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from app.gmail_client import Gmail
from app.google_auth import GoogleAuthExpired, GoogleAuthFailed, GoogleAuthMissing
from app.services import mail_rules
from app.services.mail_rules import Index, Match, Message

RULE_ORDER = ("label", "address", "domain", "company_name", "ats", "job_board")


@dataclass
class Report:
    since: datetime
    queries: int = 0
    #: message id → every rule whose query returned it.
    admitted_by: dict[str, set[str]] = field(default_factory=dict)
    messages: list[Message] = field(default_factory=list)
    matches: dict[str, Match] = field(default_factory=dict)
    seconds: float = 0.0


def run(gmail: Gmail, index: Index, since: datetime, *, workers: int = 4, log=print) -> Report:
    started = time.monotonic()
    report = Report(since=since)
    for rule, q in mail_rules.queries(index, since):
        report.queries += 1
        for message_id, _thread in gmail.message_ids(q):
            report.admitted_by.setdefault(message_id, set()).add(rule)
    log(
        f"{len(report.admitted_by)} messages admitted by {report.queries} queries; reading headers…"
    )

    ids = sorted(report.admitted_by)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for n, raw in enumerate(pool.map(gmail.metadata, ids), start=1):
            report.messages.append(mail_rules.parse_message(raw, index.self_addresses))
            if n % 250 == 0:
                log(f"  {n}/{len(ids)}")

    first = {m.id: mail_rules.match(m, index) for m in report.messages}
    report.matches = mail_rules.thread_pass(report.messages, first)
    report.seconds = time.monotonic() - started
    return report


# ── the printout ──────────────────────────────────────────────────────────────


def _pct(n: int, d: int) -> str:
    return f"{n:>5}  ({100 * n / d:4.1f}%)" if d else f"{n:>5}"


#: Gmail's inbox tabs, as label ids on each message. "sent" is the owner's.
_CATEGORY = {
    "CATEGORY_PERSONAL": "primary",
    "CATEGORY_UPDATES": "updates",
    "CATEGORY_PROMOTIONS": "promotions",
    "CATEGORY_SOCIAL": "social",
    "CATEGORY_FORUMS": "forums",
}


def _categories(messages: list[Message]) -> Counter:
    out: Counter = Counter()
    for m in messages:
        if m.sent_by_me:
            out["sent"] += 1
            continue
        tabs = [_CATEGORY[label] for label in m.labels if label in _CATEGORY]
        out[tabs[0] if tabs else "primary"] += 1
    return out


def render(report: Report, index: Index, *, show: int = 10) -> str:
    out: list[str] = []
    w = out.append
    total = len(report.messages)
    w(
        f"\nmail dry run — since {report.since:%Y-%m-%d}, {report.queries} Gmail queries, "
        f"{report.seconds:.0f}s. NOTHING WAS STORED.\n"
    )
    sent = sum(m.sent_by_me for m in report.messages)
    w(f"admitted messages     {total}   (sent by you: {sent})")

    w("\n── D2: what each rule admits ─────────────────────────────")
    w(f"{'rule':14} {'admitted':>8} {'only this rule':>15} {'→ matched':>10} {'→ unrouted':>11}")
    for rule in RULE_ORDER:
        ids = [i for i, rules in report.admitted_by.items() if rule in rules]
        only = sum(1 for i in ids if report.admitted_by[i] == {rule})
        matched = sum(1 for i in ids if report.matches[i].opportunity_id is not None)
        w(f"{rule:14} {len(ids):>8} {only:>15} {matched:>10} {len(ids) - matched:>11}")

    w("\n── D3: how the ladder routed them ────────────────────────")
    methods = Counter(m.method or f"unrouted: {m.why_unrouted}" for m in report.matches.values())
    for key in (
        "address",
        "domain",
        "company_name",
        "thread",
        "unrouted: ambiguous",
        "unrouted: no_match",
    ):
        w(f"{key:22} {_pct(methods.get(key, 0), total)}")

    # Precision, which the counts above cannot show: WHO each method matched,
    # and which Gmail tab it landed in. A method whose matches are mostly
    # promotions from one sender is matching a newsletter, not a recruiter.
    by_id = {m.id: m for m in report.messages}
    w("\n── who each method matched (top sender domains · Gmail category) ──")
    for key in ("address", "domain", "company_name", "thread"):
        picked = [by_id[i] for i, f in report.matches.items() if f.method == key]
        if not picked:
            continue
        senders = Counter(mail_rules.domain_of(m.from_addr) for m in picked if not m.sent_by_me)
        w(f"{key:13} " + ", ".join(f"{d} {n}" for d, n in senders.most_common(6)))
        w(f"{'':13} " + ", ".join(f"{c} {n}" for c, n in _categories(picked).most_common()))

    w("\n── coverage of open opportunities ────────────────────────")
    per_opp: dict[int, list[Message]] = defaultdict(list)
    for mid, found in report.matches.items():
        if found.opportunity_id is not None:
            per_opp[found.opportunity_id].append(by_id[mid])
    open_ids = [o for o, s in index.status.items() if s in mail_rules.OPEN_STATUSES]
    recent = datetime.now() - timedelta(days=30)
    with_mail = [o for o in open_ids if per_opp.get(o)]
    with_recent = [
        o
        for o in open_ids
        if any(m.internal_date and m.internal_date >= recent for m in per_opp.get(o, []))
    ]
    w(f"open opportunities          {len(open_ids)}")
    w(f"  with any matched mail     {len(with_mail)}")
    w(f"  with matched mail ≤30d    {len(with_recent)}")
    w(f"  opportunities matched, any status: {len(per_opp)}")
    missing = [index.label[o] or f"#{o}" for o in open_ids if o not in per_opp]
    if missing:
        w("  open, no mail matched:   " + "; ".join(sorted(missing)[:40]))

    w("\n── company_name rule ─────────────────────────────────────")
    hits = Counter(
        index.label.get(found.opportunity_id, "?").split(" — ")[0]
        for found in report.matches.values()
        if found.method == "company_name"
    )
    w("matched per company (top 15): " + ", ".join(f"{c} {n}" for c, n in hits.most_common(15)))

    def samples(title: str, picked: list[Message]) -> None:
        if not show or not picked:
            return
        w(f"\n── sample: {title} ({len(picked)}) ──")
        for m in sorted(picked, key=lambda m: m.internal_date or datetime.min, reverse=True)[:show]:
            when = f"{m.internal_date:%m-%d}" if m.internal_date else "     "
            who = mail_rules.domain_of(m.from_addr) or m.from_addr
            w(f"  {when}  {who[:28]:28}  {m.subject[:80]}")

    unrouted = [by_id[i] for i, f in report.matches.items() if f.opportunity_id is None]
    samples(
        "unrouted, ambiguous",
        [m for m in unrouted if report.matches[m.id].why_unrouted == "ambiguous"],
    )
    samples(
        "unrouted, no match",
        [m for m in unrouted if report.matches[m.id].why_unrouted == "no_match"],
    )
    samples(
        "job_board, admitted",
        [by_id[i] for i, rules in report.admitted_by.items() if "job_board" in rules],
    )
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--since", type=datetime.fromisoformat, help="YYYY-MM-DD; default: plan D6")
    parser.add_argument("--show", type=int, default=10, help="sample subjects per bucket (0: none)")
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args(argv)

    try:
        gmail = Gmail()
        me = gmail.profile()["emailAddress"]
        since = args.since or mail_rules.oldest_open_created()
        if since is None:
            print("no open opportunities, so no window to read", file=sys.stderr)
            return 1
        index = mail_rules.load_index([me])
        print(
            f"index: {len(index.address_opps)} addresses, {len(index.domain_opps)} domains, "
            f"{len(index.companies)} company names"
        )
        report = run(gmail, index, since.replace(tzinfo=None), workers=args.workers)
    except (GoogleAuthMissing, GoogleAuthExpired, GoogleAuthFailed) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(render(report, index, show=args.show))
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Which customers the evaluation erases, and in which segment.

Each segment tests one way an erasure goes wrong, so each draws from the pool
of customers that exercise it and nothing else: a namesake is never in the
alias segment, and a customer who shares a ticket is only in the shared
segment. Picks within a segment alternate between dev and held-out, so the
two splits get the same kinds of customer and the gates run on customers the
code was never tuned on.
"""

import random
from collections import Counter, defaultdict
from dataclasses import dataclass

from erasure_proof.generate import DataSet

# The plan's 60 erasures. `retired` includes the tagged cases.
SIZES = {
    "direct": 16,
    "aliases": 8,
    "shared": 8,
    "namesakes": 8,
    "retired": 6,
    "omitted": 6,
    "during_ingest": 4,
    "backup_restore": 4,
}
# Retired picks whose old index version is tagged, so pruning cannot remove it.
TAGGED = 2
SEGMENTS = tuple(SIZES)
SPLITS = ("dev", "held_out")


@dataclass(frozen=True)
class Pick:
    segment: str
    split: str
    subject_id: str
    tagged: bool


class NotEnough(ValueError):
    pass


def pick(data: DataSet, seed: int) -> list[Pick]:
    rng = random.Random(seed)
    names = Counter(c.full_name for c in data.customers)
    namesakes = {c.subject_id for c in data.customers if names[c.full_name] > 1}
    shared_tickets = [set(t.subject_ids) for t in data.tickets if len(t.subject_ids) > 1]
    in_dispute = set().union(*shared_tickets)

    plain = [
        c.subject_id
        for c in data.customers
        if c.subject_id not in namesakes | data.alias_only | in_dispute
    ]
    aliases = sorted(data.alias_only - namesakes - in_dispute)
    pairs = defaultdict(list)
    for c in data.customers:
        if c.subject_id in namesakes:
            pairs[c.full_name].append(c.subject_id)
    one_per_pair = [rng.choice(sorted(members)) for _, members in sorted(pairs.items())]

    rng.shuffle(plain)
    rng.shuffle(aliases)
    rng.shuffle(one_per_pair)
    shared = _apart(sorted(in_dispute - namesakes - data.alias_only), shared_tickets, rng)

    drawn: dict[str, list[str]] = {
        "aliases": aliases,
        "shared": shared,
        "namesakes": one_per_pair,
    }
    # The plain segments share one pool, so each takes the next slice.
    start = 0
    for segment in ("direct", "retired", "omitted", "during_ingest", "backup_restore"):
        drawn[segment] = plain[start : start + SIZES[segment]]
        start += SIZES[segment]

    picks = []
    for segment in SEGMENTS:
        chosen = drawn[segment][: SIZES[segment]]
        if len(chosen) < SIZES[segment]:
            raise NotEnough(f"seed {seed} has {len(chosen)} customers for {segment}, needs {SIZES[segment]}")
        picks += [
            Pick(segment, SPLITS[i % 2], subject_id, segment == "retired" and i < TAGGED)
            for i, subject_id in enumerate(chosen)
        ]
    return picks


def _apart(candidates: list[str], tickets: list[set[str]], rng: random.Random) -> list[str]:
    """Customers no two of whom share a ticket.

    If both people on a shared ticket were erased, losing the ticket would be
    correct, and the segment could no longer see a ticket deleted for the
    customer who stays.
    """
    rng.shuffle(candidates)
    chosen: list[str] = []
    for subject_id in candidates:
        if not any(subject_id in t and t & set(chosen) for t in tickets):
            chosen.append(subject_id)
    return chosen

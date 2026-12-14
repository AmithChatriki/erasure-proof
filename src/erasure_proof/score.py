"""Score the verifier's findings against the oracle.

The verifier and the oracle walk the same data folder, but they name stores
differently: the verifier by what it discovered, the oracle by what the
service writes. ORACLE_STORE pairs them for the stores the service writes.
"""

from dataclasses import dataclass

from erasure_proof.verifier import Findings

ORACLE_STORE = {
    "sqlite:registry.sqlite/customers": "registry",
    "files:tickets": "tickets",
    "lancedb:index/chunks.lance": "chunks",
    "lancedb:index/ticket_summaries.lance": "ticket_summaries",
    "sqlite:cache.sqlite/responses": "cache",
    "files:logs": "logs",
    "files:eval": "eval_questions",
}


@dataclass(frozen=True)
class PossibleSplit:
    # Possible residuals the oracle says really were the person's.
    theirs: int
    # Possible residuals that belonged to the kept namesake: false alarms.
    not_theirs: int


def split_possible(findings: Findings, left: dict[str, int]) -> dict[str, PossibleSplit]:
    """How many possible residuals in each store really were the person's.

    `left` is the oracle's residuals for the person. Within a store, every
    record the oracle counts that the verifier did not confirm must be among
    the possible ones, so the difference is the number that were theirs. That
    holds while confirmed residuals are a subset of the oracle's, which the
    tests check store by store.
    """
    split = {}
    for store, possible in sorted(findings.possible.items()):
        unconfirmed = left.get(ORACLE_STORE.get(store, ""), 0) - findings.residuals[store]
        theirs = max(0, min(possible, unconfirmed))
        split[store] = PossibleSplit(theirs, possible - theirs)
    return split

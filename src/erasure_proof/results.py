"""What one erasure and one batch of erasures came to.

The runner fills these in and the report reads them, so they sit apart from both.
"""

from dataclasses import dataclass

from erasure_proof.eraser import REGISTERED

# Oracle stores the eraser answers for: the ones it registers, the registry
# whose row it closes, the earlier versions of the table it registers and the
# free pages of its SQLite files.
REGISTERED_STORES = {name for name, _ in REGISTERED} | {
    "registry",
    "chunks@earlier",
    "registry.sqlite bytes",
    "cache.sqlite bytes",
}
EARLIER_VERSIONS = "chunks@earlier"
# The registry row and its bytes. An erasure the verifier finds incomplete
# keeps the row on purpose, so it can be run again; that row is held for
# review, not left behind.
HELD_STORES = {"registry", "registry.sqlite bytes"}
# Stores that hold records, as opposed to derived copies the service rebuilds
# on the next question. Losing a kept customer's record here is collateral
# damage; losing a cached answer that quoted their ticket is not.
RECORD_STORES = {"registry", "tickets", "chunks", "eval_questions"}


@dataclass(frozen=True)
class Outcome:
    seed: int
    segment: str
    split: str
    subject_id: str
    tagged: bool
    # The oracle's records of the person left under data/, by store.
    left: dict[str, int]
    # Nightly archives that still hold the person.
    in_backups: int
    # What the verifier reported, in the stores the oracle can name.
    confirmed: int
    possible: int
    possible_theirs: int
    # Records the oracle counts in those stores that the verifier neither confirmed nor flagged.
    missed: int
    # Earlier versions of the chunks table in which the verifier found or flagged the person.
    versions_found: int
    verdict_complete: bool
    # The erasure closed incomplete, so the registry row was kept for review.
    held: bool
    omitted_flagged: bool
    # Erase and verify, the compaction inside the erase included.
    seconds: float
    cpu_seconds: float
    # The compaction and prune on its own: it grows with the table, not the person.
    compact_seconds: float
    # Tagged versions the eraser kept and reported.
    kept_by_tags: tuple[str, ...]
    # Whether verifying changed any file under data/.
    leaked: bool

    @property
    def left_registered(self) -> int:
        # A tagged version is kept on purpose (an audit snapshot), so what it
        # holds is reported and the erasure is not called complete, but it is
        # not gated: only the tag's owner can delete it.
        skip = ({EARLIER_VERSIONS} if self.tagged else set()) | self._held_stores
        return sum(n for store, n in self.left.items() if store in REGISTERED_STORES - skip)

    @property
    def current_records(self) -> int:
        """Records left in the registered stores' current state, earlier index versions aside."""
        return sum(
            n for store, n in self.left.items() if store in REGISTERED_STORES - {EARLIER_VERSIONS} - self._held_stores
        )

    @property
    def _held_stores(self) -> set[str]:
        return HELD_STORES if self.held else set()

    @property
    def versions_missed(self) -> int:
        """Earlier versions the oracle says hold the person that the verifier did not find."""
        return max(0, self.left.get(EARLIER_VERSIONS, 0) - self.versions_found)

    @property
    def left_unregistered(self) -> int:
        return sum(n for store, n in self.left.items() if store not in REGISTERED_STORES)

    @property
    def false_complete(self) -> bool:
        return self.verdict_complete and any(self.left.values())


@dataclass(frozen=True)
class Batch:
    seed: int
    segment: str
    split: str
    outcomes: list[Outcome]
    # Records of kept customers that went missing, by store.
    collateral: dict[str, int]
    # Control questions that found the expected document before the batch and not after.
    flips: dict[str, int]
    # How many control questions of each set were asked.
    controls: dict[str, int]

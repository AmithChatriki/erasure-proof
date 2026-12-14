"""Find which registered customers a piece of text names.

The matcher is deterministic and uses no model. A miss can always be traced to
an identifier written in a form the registry does not hold, and the eval
reports those misses as a segment of their own.
"""

import re

from erasure_proof.people import Customer

# Spaces and hyphens inside a phone number, so "+91 51234 56789",
# "+91-51234-56789" and "5123456789" all read the same.
DIGIT_SEPARATORS = re.compile(r"(?<=\d)[\s-]+(?=\d)")


def normalise(text: str) -> str:
    return " ".join(text.casefold().split())


def prepare(text: str) -> str:
    """The form every pattern here is matched against."""
    return DIGIT_SEPARATORS.sub("", normalise(text))


def words_pattern(words: list[str]) -> str:
    # Longest first, so an alternation never stops at a shorter form inside a longer one.
    alternatives = sorted({re.escape(normalise(w)) for w in words}, key=len, reverse=True)
    return rf"(?<!\w)(?:{'|'.join(alternatives)})(?!\w)"


def mobile_pattern(mobile: str) -> str:
    national = re.sub(r"\D", "", mobile)[-10:]
    return rf"(?<!\d)(?:\+?91)?{national}(?!\d)"


def _pattern(customer: Customer) -> re.Pattern[str]:
    words = [customer.full_name, *customer.aliases, customer.email]
    return re.compile(f"{words_pattern(words)}|{mobile_pattern(customer.mobile)}")


class SubjectMatcher:
    def __init__(self, customers: list[Customer]):
        self._patterns = {c.subject_id: _pattern(c) for c in customers}

    def find(self, text: str, candidates: tuple[str, ...] | None = None) -> tuple[str, ...]:
        """subject_ids named in `text`, sorted.

        `candidates` limits the search to people already known to be involved,
        such as a ticket's own customers. Namesakes share a name, so without it
        a name alone matches both of them.
        """
        prepared = prepare(text)
        subjects = self._patterns.keys() if candidates is None else candidates
        return tuple(sorted(s for s in subjects if self._patterns[s].search(prepared)))

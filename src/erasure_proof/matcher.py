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


# Redaction has to replace text where it stands, so its patterns match the
# original instead of the prepared form: any case, any run of whitespace
# between words, spaces or hyphens between digits. `redact` callers check the
# result with `find`, because the two forms can disagree on rare letters.
def _written_words_pattern(words: list[str]) -> str:
    forms = {normalise(w): w for w in words}
    alternatives = [
        r"\s+".join(re.escape(part) for part in forms[key].split())
        for key in sorted(forms, key=len, reverse=True)
    ]
    return rf"(?<!\w)(?:{'|'.join(alternatives)})(?!\w)"


def _written_mobile_pattern(mobile: str) -> str:
    national = re.sub(r"\D", "", mobile)[-10:]
    gap = r"[\s-]*"
    return rf"(?<!\d)(?:\+?9{gap}1{gap})?{gap.join(national)}(?!\d)"


def _written_pattern(customer: Customer) -> re.Pattern[str]:
    words = [customer.full_name, *customer.aliases, customer.email]
    return re.compile(
        f"{_written_words_pattern(words)}|{_written_mobile_pattern(customer.mobile)}", re.IGNORECASE
    )


class SubjectMatcher:
    def __init__(self, customers: list[Customer]):
        self._patterns = {c.subject_id: _pattern(c) for c in customers}
        self._written = {c.subject_id: _written_pattern(c) for c in customers}

    def find(self, text: str, candidates: tuple[str, ...] | None = None) -> tuple[str, ...]:
        """subject_ids named in `text`, sorted.

        `candidates` limits the search to people already known to be involved,
        such as a ticket's own customers. Namesakes share a name, so without it
        a name alone matches both of them.
        """
        prepared = prepare(text)
        subjects = self._patterns.keys() if candidates is None else candidates
        return tuple(sorted(s for s in subjects if self._patterns[s].search(prepared)))

    def redact(self, text: str, subject_id: str, replacement: str) -> str:
        """`text` with every identifier of one person replaced, the rest left as written."""
        return self._written[subject_id].sub(replacement, text)

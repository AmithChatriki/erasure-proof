"""Take one person out of a ticket that also names someone else.

The ticket keeps its doc_id and gets the next doc_version, so retrieval-ci's
own update path indexes it as a new version and retires the old one. The
other customer's record survives; the person's identifiers become
[removed] and their subject_id leaves the front matter.
"""

import yaml
from retrieval_ci.corpus import FRONT_MATTER

from erasure_proof.matcher import SubjectMatcher

REMOVED = "[removed]"


def redact_ticket(text: str, subject_id: str, matcher: SubjectMatcher) -> str | None:
    """The ticket's next version without the person, or None if it would still name them.

    None means the caller deletes the ticket instead: losing the other
    customer's copy is recoverable from them, leaving the erased person in it
    is not.
    """
    match = FRONT_MATTER.match(text)
    meta = yaml.safe_load(match.group(1))
    meta["subject_ids"] = [s for s in meta["subject_ids"] if s != subject_id]
    meta["doc_version"] = int(meta["doc_version"]) + 1
    body = matcher.redact(text[match.end():], subject_id, REMOVED)
    redacted = f"---\n{yaml.safe_dump(meta, sort_keys=False, allow_unicode=True)}---\n{body}"
    if subject_id in matcher.find(redacted, (subject_id,)):
        return None
    return redacted

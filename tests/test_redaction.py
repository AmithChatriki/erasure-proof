import yaml
from retrieval_ci.corpus import FRONT_MATTER, parse_document

from erasure_proof.matcher import SubjectMatcher
from erasure_proof.people import Customer
from erasure_proof.redaction import REMOVED, redact_ticket

RAVI = Customer("s-ravi", "Ravi Menon", "+91 51234 56789", "ravi.menon3@mail.example", ("R. Menon",))
ASHA = Customer("s-asha", "Asha Rao", "+91 50000 11111", "asha.rao4@mail.example", ("A. Rao",))
# casefold turns ß into ss and the matcher compares casefolded text, but a
# case-insensitive regex does not, so redaction misses what the matcher finds.
JANA = Customer("s-jana", "Jana Strauß", "+91 52222 33333", "jana.strauss5@mail.example", ("J. Strauß",))
MATCHER = SubjectMatcher([RAVI, ASHA, JANA])


def _ticket(body: str, subjects: str, version: int = 1) -> str:
    return (
        "---\ndoc_id: ticket-0001\ntitle: Transfer dispute\ncategory: support-ticket\n"
        f"audience: customer\ndoc_version: {version}\nupdated: 2026-03-04\nsubject_ids: [{subjects}]\n---\n\n"
        f"# Transfer dispute\n\n{body}\n"
    )


def test_every_written_form_is_replaced_where_it_stands():
    text = (
        "RAVI  menon sent it. Call +91-51234-56789 or 5123456789, "
        "mail Ravi.Menon3@mail.example. Hello r. menon,\nRavi\nMenon"
    )
    assert MATCHER.redact(text, "s-ravi", REMOVED) == (
        f"{REMOVED} sent it. Call {REMOVED} or {REMOVED}, mail {REMOVED}. Hello {REMOVED},\n{REMOVED}"
    )


def test_other_people_and_lookalikes_are_left_alone():
    text = "Ravi Menon paid Asha Rao. Ravindra Menonji, ref 951234567890, ravi.menon33@mail.example"
    assert MATCHER.redact(text, "s-ravi", REMOVED) == (
        f"{REMOVED} paid Asha Rao. Ravindra Menonji, ref 951234567890, ravi.menon33@mail.example"
    )


def test_the_next_version_keeps_the_other_customer_and_drops_the_person():
    original = _ticket(
        "I sent ₹500 to Asha Rao, but A. Rao says it never arrived. Registered mobile: +91 51234 56789.\n\n"
        "Customer: Ravi Menon",
        "s-ravi, s-asha",
        version=2,
    )
    redacted = redact_ticket(original, "s-ravi", MATCHER)
    meta = yaml.safe_load(FRONT_MATTER.match(redacted).group(1))
    assert meta["subject_ids"] == ["s-asha"] and meta["doc_version"] == 3
    assert MATCHER.find(redacted) == ("s-asha",)
    assert f"Customer: {REMOVED}" in redacted and "A. Rao says" in redacted
    # retrieval-ci still reads it as the same document, one version on.
    document = parse_document(redacted, "ticket-0001.md")
    assert (document.doc_id, document.doc_version) == ("ticket-0001", 3)


def test_a_ticket_that_would_still_name_them_is_refused():
    original = _ticket("Customer: JANA STRAUSS paid Asha Rao.", "s-jana, s-asha")
    assert MATCHER.find(original, ("s-jana",)) == ("s-jana",)
    assert redact_ticket(original, "s-jana", MATCHER) is None

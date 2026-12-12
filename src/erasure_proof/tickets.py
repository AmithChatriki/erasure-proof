"""Support tickets written in retrieval-ci's corpus format.

A ticket is a markdown file with retrieval-ci's front matter plus a
`subject_ids` list, which retrieval-ci ignores and this project reads to tag
chunks at ingest. Each ticket also reports which of its customers'
identifiers it wrote, so the manifest knows every place a person appears.
"""

import random
from dataclasses import dataclass

from erasure_proof.people import Customer

ISSUES = {
    "refund-pending": (
        "Refund not received",
        "I cancelled an order on {date} and the refund of ₹{amount} has not reached my Kesar Pay wallet.",
        "The merchant started the refund on {date}. It reaches the wallet within 5 working days.",
    ),
    "card-blocked": (
        "Card blocked after wrong PIN",
        "My Kesar card was blocked on {date} after I entered the wrong PIN. I need it for a ₹{amount} payment.",
        "The card unblocks 24 hours after the third wrong attempt. You can also set a new PIN in the app.",
    ),
    "kyc-rejected": (
        "KYC rejected",
        "My KYC was rejected on {date}. I uploaded my documents twice and my wallet is limited to ₹{amount}.",
        "The address on the document did not match the form. Please upload the document again with the same address.",
    ),
    "upi-failed": (
        "UPI payment failed but money debited",
        "A UPI payment of ₹{amount} on {date} failed, but the money left my account.",
        "Failed UPI payments are reversed by the bank within 3 working days. The reference is {reference}.",
    ),
}

DISPUTE = (
    "Transfer dispute",
    "I sent ₹{amount} on {date} to {other}, but {other_short} says the money never arrived.",
    "The transfer of ₹{amount} from {name} to {other} completed on {date}, reference {reference}.",
)


@dataclass(frozen=True)
class Ticket:
    doc_id: str
    title: str
    subject_ids: tuple[str, ...]
    updated: str
    body: str
    # subject_id to the identifier kinds that appear in the body, for the manifest.
    mentions: dict[str, tuple[str, ...]]

    def markdown(self) -> str:
        subjects = ", ".join(self.subject_ids)
        return (
            "---\n"
            f"doc_id: {self.doc_id}\n"
            f"title: {self.title}\n"
            "category: support-ticket\n"
            "audience: customer\n"
            "doc_version: 1\n"
            f"updated: {self.updated}\n"
            f"subject_ids: [{subjects}]\n"
            "---\n\n"
            f"# {self.title}\n\n{self.body}\n"
        )


def _date(rng: random.Random) -> str:
    return f"2026-{rng.randint(1, 11):02d}-{rng.randint(1, 28):02d}"


def _reference(rng: random.Random) -> str:
    return "KP" + "".join(str(rng.randrange(10)) for _ in range(10))


def _name_form(customer: Customer, alias_only: bool, rng: random.Random) -> tuple[str, str]:
    """The form of the name a ticket uses, and its kind for the manifest."""
    if alias_only or rng.random() < 0.2:
        i = rng.randrange(len(customer.aliases))
        return customer.aliases[i], f"alias_{i}"
    return customer.full_name, "full_name"


def _contact_line(customer: Customer, rng: random.Random) -> tuple[str, tuple[str, ...]]:
    roll = rng.random()
    if roll < 0.4:
        return f"Registered mobile: {customer.mobile}.", ("mobile",)
    if roll < 0.7:
        return f"Email on the account: {customer.email}.", ("email",)
    return "", ()


def single_ticket(
    n: int, customer: Customer, alias_only: bool, rng: random.Random
) -> Ticket:
    issue = rng.choice(sorted(ISSUES))
    title, message, reply = ISSUES[issue]
    name, name_kind = _name_form(customer, alias_only, rng)
    contact, contact_kinds = _contact_line(customer, rng)
    date = _date(rng)
    fields = {"date": date, "amount": f"{rng.randint(2, 499) * 100:,}", "reference": _reference(rng)}
    body = (
        "## Customer message\n\n"
        f"{message.format(**fields)} {contact}\n\n"
        f"Customer: {name}\n\n"
        "## Agent reply\n\n"
        f"Hello {customer.aliases[0] if not alias_only else name},\n\n{reply.format(**fields)}\n"
    )
    kinds = {name_kind, *contact_kinds, "alias_0" if not alias_only else name_kind}
    return Ticket(
        doc_id=f"ticket-{n:04d}",
        title=title,
        subject_ids=(customer.subject_id,),
        updated=date,
        body=body,
        mentions={customer.subject_id: tuple(sorted(kinds))},
    )


def dispute_ticket(n: int, sender: Customer, receiver: Customer, rng: random.Random) -> Ticket:
    title, message, reply = DISPUTE
    date = _date(rng)
    fields = {
        "date": date,
        "amount": f"{rng.randint(5, 999) * 100:,}",
        "reference": _reference(rng),
        "name": sender.full_name,
        "other": receiver.full_name,
        "other_short": receiver.aliases[0],
    }
    body = (
        "## Customer message\n\n"
        f"{message.format(**fields)} Registered mobile: {sender.mobile}.\n\n"
        f"Customer: {sender.full_name}\n\n"
        "## Agent reply\n\n"
        f"Hello {sender.aliases[0]},\n\n{reply.format(**fields)}\n"
    )
    return Ticket(
        doc_id=f"ticket-{n:04d}",
        title=title,
        subject_ids=(sender.subject_id, receiver.subject_id),
        updated=date,
        body=body,
        mentions={
            sender.subject_id: ("alias_0", "full_name", "mobile"),
            receiver.subject_id: ("alias_0", "full_name"),
        },
    )

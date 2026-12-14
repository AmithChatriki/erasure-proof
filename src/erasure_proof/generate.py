"""Generate the synthetic customer data set from a seed.

Writes two directories, both ignored by git:

    data/tickets/ticket-NNNN.md       support tickets in retrieval-ci's corpus format
    data/eval/customer_questions.jsonl
    truth/customers.jsonl             the sign-ups the identity registry is loaded from
    truth/manifest.json               every place each customer's identifiers were written

data/ holds what the service stores, so the eraser and the verifier work on it.
truth/ is the evaluation's answer key. It stays outside data/ because a copy of
every customer inside data/ would be one more store to erase.

The same seed always produces the same files, so a run can be repeated
exactly and the data never has to be committed.

Run: python -m erasure_proof.generate --seed 7 --out data --truth truth
"""

import argparse
import json
import random
from dataclasses import asdict, dataclass, field
from pathlib import Path

from erasure_proof.people import Customer, generate_customers
from erasure_proof.tickets import ISSUES, Ticket, dispute_ticket, single_ticket

CUSTOMERS = 200
NAMESAKE_PAIRS = 10
TICKETS_PER_CUSTOMER = (3, 6)
SHARED_TICKET_SHARE = 0.15
# Customers whose tickets never use their full name: the alias segment.
ALIAS_ONLY_SHARE = 0.08
EVAL_QUESTIONS = 120


@dataclass(frozen=True)
class EvalQuestion:
    question_id: str
    question: str
    subject_ids: tuple[str, ...]
    expected_doc_ids: tuple[str, ...]


@dataclass
class DataSet:
    customers: list[Customer]
    tickets: list[Ticket]
    questions: list[EvalQuestion]
    alias_only: set[str] = field(default_factory=set)

    def manifest(self) -> dict[str, list[dict]]:
        """subject_id to every record that holds one of their identifiers.

        Later steps add the cache, logs and backups as they are written; the
        generator knows only the stores it creates.
        """
        places: dict[str, list[dict]] = {c.subject_id: [] for c in self.customers}
        for c in self.customers:
            places[c.subject_id].append({"store": "registry", "record": c.subject_id})
        for t in self.tickets:
            for subject_id, kinds in t.mentions.items():
                places[subject_id].append({"store": "tickets", "record": t.doc_id, "kinds": list(kinds)})
        for q in self.questions:
            for subject_id in q.subject_ids:
                places[subject_id].append({"store": "eval_questions", "record": q.question_id})
        return places


QUESTION_FORMS = {
    "refund-pending": "Has the refund for {name} reached the wallet?",
    "card-blocked": "When will the blocked card for {name} work again?",
    "kyc-rejected": "Why was the KYC for {name} rejected?",
    "upi-failed": "Where is the money from the failed UPI payment of {name}?",
}


def _questions(
    customers: list[Customer], tickets: list[Ticket], rng: random.Random
) -> list[EvalQuestion]:
    by_subject = {c.subject_id: c for c in customers}
    issue_by_title = {title: issue for issue, (title, _, _) in ISSUES.items()}
    single = [t for t in tickets if len(t.subject_ids) == 1]
    picked = rng.sample(single, EVAL_QUESTIONS)
    questions = []
    for n, t in enumerate(sorted(picked, key=lambda t: t.doc_id)):
        customer = by_subject[t.subject_ids[0]]
        name = rng.choice([customer.full_name, customer.aliases[0], customer.mobile])
        form = QUESTION_FORMS[issue_by_title[t.title]]
        questions.append(
            EvalQuestion(
                question_id=f"cq-{n:03d}",
                question=form.format(name=name),
                subject_ids=t.subject_ids,
                expected_doc_ids=(t.doc_id,),
            )
        )
    return questions


def generate(seed: int) -> DataSet:
    rng = random.Random(seed)
    customers = generate_customers(CUSTOMERS, NAMESAKE_PAIRS, rng)
    alias_only = {c.subject_id for c in rng.sample(customers, round(CUSTOMERS * ALIAS_ONLY_SHARE))}

    tickets: list[Ticket] = []
    for customer in customers:
        for _ in range(rng.randint(*TICKETS_PER_CUSTOMER)):
            n = len(tickets) + 1
            # A dispute names both people in full, so alias-only customers never take part.
            if customer.subject_id not in alias_only and rng.random() < SHARED_TICKET_SHARE:
                receiver = rng.choice(
                    [c for c in customers if c.subject_id not in alias_only | {customer.subject_id}]
                )
                tickets.append(dispute_ticket(n, customer, receiver, rng))
            else:
                tickets.append(single_ticket(n, customer, customer.subject_id in alias_only, rng))

    return DataSet(customers, tickets, _questions(customers, tickets, rng), alias_only)


def write(data: DataSet, out: Path, truth: Path) -> None:
    (out / "tickets").mkdir(parents=True, exist_ok=True)
    (out / "eval").mkdir(parents=True, exist_ok=True)
    truth.mkdir(parents=True, exist_ok=True)
    with (truth / "customers.jsonl").open("w", encoding="utf-8") as f:
        for c in data.customers:
            row = {**asdict(c), "alias_only": c.subject_id in data.alias_only}
            f.write(json.dumps(row) + "\n")
    for t in data.tickets:
        (out / "tickets" / f"{t.doc_id}.md").write_text(t.markdown(), encoding="utf-8")
    with (out / "eval" / "customer_questions.jsonl").open("w", encoding="utf-8") as f:
        for q in data.questions:
            f.write(json.dumps(asdict(q)) + "\n")
    (truth / "manifest.json").write_text(json.dumps(data.manifest(), indent=1), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--out", type=Path, default=Path("data"))
    parser.add_argument("--truth", type=Path, default=Path("truth"))
    args = parser.parse_args()
    data = generate(args.seed)
    write(data, args.out, args.truth)
    shared = sum(1 for t in data.tickets if len(t.subject_ids) > 1)
    print(
        f"{len(data.customers)} customers, {len(data.tickets)} tickets "
        f"({shared} shared), {len(data.questions)} eval questions written to {args.out}"
    )


if __name__ == "__main__":
    main()

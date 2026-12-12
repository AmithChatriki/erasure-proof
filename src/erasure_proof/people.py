"""Synthetic Kesar Pay customers and the ways their tickets refer to them."""

import random
import uuid
from dataclasses import dataclass

from faker import Faker


@dataclass(frozen=True)
class Customer:
    subject_id: str
    full_name: str
    mobile: str
    email: str
    # Forms a ticket may use instead of the full name. The matcher knows these;
    # the eval's alias segment checks that erasure still finds them.
    aliases: tuple[str, ...]

    def identifiers(self) -> tuple[str, ...]:
        return (self.full_name, self.mobile, self.email, *self.aliases)


def initial_form(full_name: str) -> str:
    """'Ravi Kumar Menon' becomes 'R. K. Menon', the way agents often write it."""
    *given, surname = full_name.split()
    return " ".join(f"{g[0]}." for g in given) + f" {surname}"


def misspelling(full_name: str, rng: random.Random) -> str:
    """Swap two adjacent letters inside the surname, a common typing slip.

    Returns the name unchanged when no swap would change it ("Toor").
    """
    *given, surname = full_name.split()
    # Positions after the first letter where the two letters differ.
    spots = [i for i in range(1, len(surname) - 1) if surname[i] != surname[i + 1]]
    if not spots:
        return full_name
    i = rng.choice(spots)
    swapped = surname[:i] + surname[i + 1] + surname[i] + surname[i + 2:]
    return " ".join([*given, swapped])


def _mobile(rng: random.Random) -> str:
    # Indian mobile numbers start with 6 to 9, so a number starting with 5 has
    # the right shape and cannot belong to a real person.
    return "+91 5" + "".join(str(rng.randrange(10)) for _ in range(4)) + " " + "".join(
        str(rng.randrange(10)) for _ in range(5)
    )


def _email(full_name: str, n: int) -> str:
    # The reserved .example top-level domain never delivers mail.
    local = ".".join(part.lower() for part in full_name.split())
    return f"{local}{n}@mail.example"


def generate_customers(count: int, namesake_pairs: int, rng: random.Random) -> list[Customer]:
    """Customers in a fixed order for a given seed.

    The last `namesake_pairs * 2` customers come in pairs that share a full
    name, so erasing one must leave the other untouched.
    """
    fake = Faker("en_IN")
    fake.seed_instance(rng.randrange(2**32))

    names: list[str] = []
    seen: set[str] = set()
    while len(names) < count - namesake_pairs:
        name = f"{fake.first_name()} {fake.last_name()}"
        if name not in seen and len(name.split()[-1]) >= 4:
            seen.add(name)
            names.append(name)
    names += names[-namesake_pairs:]

    customers = []
    for n, name in enumerate(names):
        aliases = (initial_form(name), misspelling(name, rng))
        customers.append(
            Customer(
                subject_id=str(uuid.UUID(int=rng.getrandbits(128), version=4)),
                full_name=name,
                mobile=_mobile(rng),
                email=_email(name, n),
                aliases=tuple(a for a in aliases if a != name),
            )
        )
    return customers

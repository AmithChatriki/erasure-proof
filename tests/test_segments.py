from collections import Counter

import pytest

from erasure_proof.generate import generate
from erasure_proof.segments import SIZES, TAGGED, pick


@pytest.fixture(scope="module", params=[7, 8, 9])
def seeded(request):
    data = generate(request.param)
    return data, pick(data, request.param)


def test_sixty_different_people_in_the_planned_segments(seeded):
    _, picks = seeded
    assert Counter(p.segment for p in picks) == SIZES
    assert len({p.subject_id for p in picks}) == 60


def test_each_segment_splits_evenly_between_dev_and_held_out(seeded):
    _, picks = seeded
    for segment, size in SIZES.items():
        splits = Counter(p.split for p in picks if p.segment == segment)
        assert splits == {"dev": size // 2, "held_out": size // 2}


def test_only_retired_picks_are_tagged_one_in_each_split(seeded):
    _, picks = seeded
    tagged = [p for p in picks if p.tagged]
    assert len(tagged) == TAGGED
    assert {p.segment for p in tagged} == {"retired"}
    assert {p.split for p in tagged} == {"dev", "held_out"}


def test_namesake_picks_come_from_different_pairs(seeded):
    data, picks = seeded
    names = Counter(c.full_name for c in data.customers)
    by_id = {c.subject_id: c for c in data.customers}
    chosen = [by_id[p.subject_id].full_name for p in picks if p.segment == "namesakes"]
    assert all(names[n] == 2 for n in chosen)
    assert len(set(chosen)) == len(chosen)


def test_each_pool_tests_one_thing(seeded):
    data, picks = seeded
    names = Counter(c.full_name for c in data.customers)
    namesakes = {c.subject_id for c in data.customers if names[c.full_name] > 1}
    shared = [set(t.subject_ids) for t in data.tickets if len(t.subject_ids) > 1]
    in_dispute = set().union(*shared)
    for p in picks:
        assert (p.subject_id in namesakes) == (p.segment == "namesakes")
        if p.segment != "namesakes":
            assert (p.subject_id in in_dispute) == (p.segment == "shared")
        if p.segment == "aliases":
            assert p.subject_id in data.alias_only


def test_no_two_shared_picks_are_on_one_ticket(seeded):
    data, picks = seeded
    chosen = {p.subject_id for p in picks if p.segment == "shared"}
    assert all(len(set(t.subject_ids) & chosen) <= 1 for t in data.tickets)


def test_the_same_seed_picks_the_same_people():
    data = generate(7)
    assert pick(data, 7) == pick(data, 7)
    assert pick(data, 7) != pick(data, 8)

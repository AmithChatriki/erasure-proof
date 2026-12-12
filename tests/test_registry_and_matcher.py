from erasure_proof.matcher import SubjectMatcher
from erasure_proof.people import Customer
from erasure_proof.registry import load_customers

RAVI = Customer("s-ravi", "Ravi Menon", "+91 51234 56789", "ravi.menon3@mail.example", ("R. Menon", "Ravi Mneon"))
RAVI_NAMESAKE = Customer("s-ravi-2", "Ravi Menon", "+91 59999 00000", "ravi.menon9@mail.example", ("R. Menon",))
ASHA = Customer("s-asha", "Asha Rao", "+91 50000 11111", "asha.rao4@mail.example", ("A. Rao",))
MATCHER = SubjectMatcher([RAVI, RAVI_NAMESAKE, ASHA])


def test_the_registry_holds_every_generated_customer(built, dataset):
    assert load_customers(built.registry) == dataset.customers


def test_each_identifier_form_is_found():
    for text in [
        "Customer: Ravi Mneon",
        "hello r.  menon, your refund",
        "Registered mobile: 5123456789.",
        "call +91-51234-56789 today",
        "Email on the account: RAVI.MENON3@mail.example.",
    ]:
        assert MATCHER.find(text, ("s-ravi",)) == ("s-ravi",), text


def test_a_name_inside_a_longer_word_or_number_is_not_a_mention():
    assert MATCHER.find("Asha Raoji wrote in", ("s-asha",)) == ()
    assert MATCHER.find("reference 951234567890", ("s-ravi",)) == ()
    assert MATCHER.find("ravi.menon33@mail.example", ("s-ravi",)) == ()


def test_namesakes_need_candidates_to_tell_them_apart():
    assert MATCHER.find("Customer: Ravi Menon") == ("s-ravi", "s-ravi-2")
    assert MATCHER.find("Customer: Ravi Menon", ("s-ravi-2",)) == ("s-ravi-2",)
    # A phone number is enough on its own.
    assert MATCHER.find("mobile 59999 00000") == ("s-ravi-2",)

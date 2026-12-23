"""Reading, validating and signing. No AWS involved."""

from decimal import Decimal

import pytest

from invoice_sync.demo import INVOICE_NUMBERS, build_invoice
from invoice_sync.extract import extract
from invoice_sync.security import is_authentic, sign
from invoice_sync.validate import validate

DOCUMENT = """INVOICE INV-1
Customer: Acme
Email: acme@example.com
Issue date: 2026-12-01
Due date: 2026-12-31
Currency: USD

  2 x Site visit @ 1,000.00 = 2,000.00

Subtotal: 2,000.00
Tax (8%): 160.00
Total: 2,160.00"""


def test_reads_an_invoice():
    invoice = extract(DOCUMENT)
    assert invoice["invoice_number"] == "INV-1"
    assert invoice["total"] == Decimal("2160.00")
    assert invoice["lines"] == [
        {"quantity": 2, "description": "Site visit", "price": Decimal("1000.00"), "amount": Decimal("2000.00")}
    ]
    assert validate(invoice) == []


@pytest.mark.parametrize("before, after, problem", [
    ("Total: 2,160.00", "Total: 2,210.00", "Subtotal plus tax is 2,160.00"),
    ("= 2,000.00", "= 1,900.00", "quantity times price"),
    ("Subtotal: 2,000.00", "Subtotal: 1,000.00", "Items add up to 2,000.00"),
    ("acme@example.com", "acme", "not an email"),
    ("2026-12-31", "2026-11-01", "before the issue date"),
    ("2026-12-31", "31/12/2026", "Dates must look like"),
    ("USD", "XYZ", "not supported"),
    ("Email: acme@example.com\n", "", "Missing: email"),
    ("  2 x Site visit @ 1,000.00 = 2,000.00\n", "", "no items"),
])
def test_finds_problems(before, after, problem):
    assert before in DOCUMENT
    assert problem in " ".join(validate(extract(DOCUMENT.replace(before, after))))


def test_text_that_is_not_an_invoice():
    assert "Missing" in validate(extract("hello"))[0]


def test_every_demo_invoice_is_valid():
    for number in INVOICE_NUMBERS:
        assert validate(extract(build_invoice(number))) == []
        assert len(validate(extract(build_invoice(number, wrong_total=True)))) == 1


def test_signatures():
    signature = sign("secret", "1000", "body")
    assert is_authentic("secret", "1000", "body", signature, now=1000)
    assert is_authentic("secret", "1000", "body", signature, now=1300)
    assert not is_authentic("secret", "1000", "body", signature, now=1301)
    assert not is_authentic("secret", "1000", "changed", signature, now=1000)
    assert not is_authentic("other", "1000", "body", signature, now=1000)
    assert not is_authentic("secret", "", "body", "", now=1000)
    assert not is_authentic("secret", "²", "body", signature, now=1000)

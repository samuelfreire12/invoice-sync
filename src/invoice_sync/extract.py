"""Turns the text of an invoice into structured data.

This version reads the text with rules. An LLM can replace `extract` later without
changing anything else: validation does not trust the result either way.
"""

import re
from decimal import Decimal

FIELDS = {
    "invoice_number": r"^INVOICE\s+(\S+)\s*$",
    "customer": r"^Customer:\s*(.+?)\s*$",
    "email": r"^Email:\s*(\S+)\s*$",
    "issue_date": r"^Issue date:\s*(\S+)\s*$",
    "due_date": r"^Due date:\s*(\S+)\s*$",
    "currency": r"^Currency:\s*(\S+)\s*$",
}
AMOUNTS = {
    "subtotal": r"^Subtotal:\s*([\d,]+\.\d{2})\s*$",
    "tax": r"^Tax(?:\s*\([^)]*\))?:\s*([\d,]+\.\d{2})\s*$",
    "total": r"^Total:\s*([\d,]+\.\d{2})\s*$",
}
LINE = re.compile(r"^\s*(\d+) x (.+?) @ ([\d,]+\.\d{2}) = ([\d,]+\.\d{2})\s*$", re.MULTILINE)


def money(text: str) -> Decimal:
    return Decimal(text.replace(",", ""))


def find(pattern: str, document: str) -> str | None:
    match = re.search(pattern, document, re.MULTILINE)
    return match.group(1) if match else None


def extract(document: str) -> dict:
    """Return the invoice fields. A field that is not found is None."""
    invoice = {name: find(pattern, document) for name, pattern in FIELDS.items()}
    for name, pattern in AMOUNTS.items():
        value = find(pattern, document)
        invoice[name] = money(value) if value else None
    invoice["lines"] = [
        {"quantity": int(quantity), "description": description, "price": money(price), "amount": money(amount)}
        for quantity, description, price, amount in LINE.findall(document)
    ]
    return invoice

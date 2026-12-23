"""Business checks. They run on every invoice, no matter how its data was extracted."""

import re
from datetime import date

REQUIRED = ["invoice_number", "customer", "email", "issue_date", "due_date", "currency", "subtotal", "tax", "total"]
CURRENCIES = {"USD", "EUR", "COP", "MXN"}


def parse_date(text: str) -> date | None:
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def validate(invoice: dict) -> list[str]:
    """Return the problems found, in plain words. An empty list means the invoice is valid."""
    missing = [name.replace("_", " ") for name in REQUIRED if invoice[name] is None]
    if missing:
        return [f"Missing: {', '.join(missing)}."]

    problems = []
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", invoice["email"]):
        problems.append(f"{invoice['email']} is not an email address.")
    if invoice["currency"] not in CURRENCIES:
        problems.append(f"Currency {invoice['currency']} is not supported.")

    issued, due = parse_date(invoice["issue_date"]), parse_date(invoice["due_date"])
    if issued is None or due is None:
        problems.append("Dates must look like 2026-12-31.")
    elif due < issued:
        problems.append("The due date is before the issue date.")

    if not invoice["lines"]:
        problems.append("The invoice has no items.")
    for line in invoice["lines"]:
        if line["quantity"] * line["price"] != line["amount"]:
            problems.append(f"{line['description']}: quantity times price is not {line['amount']:,.2f}.")

    items = sum(line["amount"] for line in invoice["lines"])
    if invoice["lines"] and items != invoice["subtotal"]:
        problems.append(f"Items add up to {items:,.2f}, but the subtotal says {invoice['subtotal']:,.2f}.")
    expected = invoice["subtotal"] + invoice["tax"]
    if expected != invoice["total"]:
        problems.append(f"Subtotal plus tax is {expected:,.2f}, but the total says {invoice['total']:,.2f}.")
    return problems

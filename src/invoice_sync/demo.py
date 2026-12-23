"""Synthetic invoices for the demo page. Customers and amounts are invented."""

import random
from datetime import date, timedelta
from decimal import Decimal

CUSTOMERS = [
    ("Northwind Supplies", "northwind@example.com"),
    ("Blue Harbor Cafe", "blueharbor@example.com"),
    ("Cedar Lane Clinic", "cedarlane@example.com"),
    ("Summit Bike Repair", "summitbikes@example.com"),
    ("Orchard Street Books", "orchardbooks@example.com"),
]
SERVICES = [
    ("Site visit", Decimal("180.00")),
    ("Monthly support", Decimal("350.00")),
    ("Data migration", Decimal("1200.00")),
    ("Staff training", Decimal("275.00")),
    ("Report setup", Decimal("420.00")),
]
TAX_RATE = Decimal("0.08")
# The demo reuses 40 invoice numbers, so it can never fill the CRM.
INVOICE_NUMBERS = range(1001, 1041)


def build_invoice(number: int, wrong_total: bool = False) -> str:
    """Return the text of an invoice. The same number always gives the same invoice."""
    rng = random.Random(number)
    customer, email = rng.choice(CUSTOMERS)
    issued = date(2026, 11, 1) + timedelta(days=rng.randrange(45))
    lines, subtotal = [], Decimal("0.00")
    for name, price in rng.sample(SERVICES, rng.randint(1, 3)):
        quantity = rng.randint(1, 4)
        amount = quantity * price
        subtotal += amount
        lines.append(f"  {quantity} x {name} @ {price:,.2f} = {amount:,.2f}")
    tax = (subtotal * TAX_RATE).quantize(Decimal("0.01"))
    total = subtotal + tax + (Decimal("50.00") if wrong_total else 0)
    return "\n".join([
        f"INVOICE INV-{number}",
        f"Customer: {customer}",
        f"Email: {email}",
        f"Issue date: {issued}",
        f"Due date: {issued + timedelta(days=30)}",
        "Currency: USD",
        "",
        *lines,
        "",
        f"Subtotal: {subtotal:,.2f}",
        f"Tax (8%): {tax:,.2f}",
        f"Total: {total:,.2f}",
    ])

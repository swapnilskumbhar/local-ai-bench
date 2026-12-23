"""Invoices. Amounts are integers in cents."""


def price(minutes, cents_per_hour):
    return round(minutes * cents_per_hour / 60)


def split(total_cents, people):
    """Split a total between people and return one share each."""
    if people < 1:
        raise ValueError("need at least one person")
    return [round(total_cents / people)] * people

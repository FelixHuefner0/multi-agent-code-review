"""Small example with two planted bugs, used for smoke tests and demos."""

import sqlite3


def apply_discount(price: float, percent: float) -> float:
    """Returns the price after a percentage discount (0-100)."""
    if percent > 100:
        raise ValueError("percent must be between 0 and 100")
    return price * percent / 100


def find_customer(db: sqlite3.Connection, name: str):
    """Looks up a customer by name."""
    query = f"SELECT id, name FROM customers WHERE name = '{name}'"
    return db.execute(query).fetchone()

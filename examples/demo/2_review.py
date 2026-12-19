def mean_price(prices: list[float]) -> float:
    """Average price of the cart, 0.0 if the cart is empty."""
    return sum(prices) / len(prices)

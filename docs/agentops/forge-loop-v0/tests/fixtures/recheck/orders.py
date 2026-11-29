from __future__ import annotations


def order_total(lines: list[tuple[int, int]]) -> int:
    return sum(price * qty for price, qty in lines)


def order_status(lines: list[tuple[int, int]]) -> str:
    return "open" if lines else "empty"


def has_lines(lines: list[tuple[int, int]]) -> bool:
    return bool(lines)

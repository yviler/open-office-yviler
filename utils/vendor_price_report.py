from __future__ import annotations

from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP

_ZERO = Decimal("0")
_MONEY_STEP = Decimal("0.01")


def _to_decimal(value) -> Decimal:
    if isinstance(value, Decimal):
        return value
    if value is None:
        return _ZERO
    return Decimal(str(value))


def _quantize_money(value: Decimal) -> Decimal:
    return value.quantize(_MONEY_STEP, rounding=ROUND_HALF_UP)


def _median_decimal(values: list[Decimal]) -> Decimal:
    ordered = sorted(values)
    size = len(ordered)
    if size == 0:
        return _ZERO
    middle = size // 2
    if size % 2 == 1:
        return _quantize_money(ordered[middle])
    return _quantize_money((ordered[middle - 1] + ordered[middle]) / Decimal("2"))


def _usual_label(current_price: Decimal, mean_price: Decimal, median_price: Decimal) -> str:
    lower = min(mean_price, median_price)
    upper = max(mean_price, median_price)
    if current_price < lower:
        return "lebih rendah"
    if current_price > upper:
        return "lebih tinggi"
    return "sekitar biasa"


def _latest_change_label(prices: list[Decimal]) -> str:
    if len(prices) < 2:
        return "data kurang"
    if prices[0] > prices[1]:
        return "naik"
    if prices[0] < prices[1]:
        return "turun"
    return "tetap"


def build_vendor_price_report(
    order_rows: list[dict],
    vendor_items: list[dict] | None = None,
    recent_history_limit: int = 5,
) -> list[dict]:
    if recent_history_limit <= 0:
        raise ValueError("recent_history_limit_must_be_positive")

    default_price_by_key: dict[tuple[str, str], Decimal] = {}
    for item in vendor_items or []:
        item_name = (item.get("name") or "").strip()
        if not item_name:
            continue
        unit = (item.get("unit") or "").strip()
        default_price = item.get("default_price")
        if default_price is None:
            continue
        default_price_by_key[(item_name.casefold(), unit.casefold())] = _to_decimal(default_price)

    grouped_rows: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for row in order_rows:
        item_name = (row.get("item_name") or "").strip()
        if not item_name or row.get("price") is None:
            continue
        unit = (row.get("unit") or "").strip()
        grouped_rows[(item_name.casefold(), unit.casefold())].append(row)

    report = []
    for rows in grouped_rows.values():
        recent_rows = rows[:recent_history_limit]
        prices = [_to_decimal(row["price"]) for row in recent_rows]
        latest_row = recent_rows[0]
        mean_price = _quantize_money(sum(prices, _ZERO) / Decimal(len(prices)))
        median_price = _median_decimal(prices)
        item_name = (latest_row.get("item_name") or "").strip()
        unit = (latest_row.get("unit") or "").strip()
        current_price = default_price_by_key.get(
            (item_name.casefold(), unit.casefold()),
            prices[0],
        )
        report.append(
            {
                "item_name": item_name,
                "unit": unit or None,
                "sample_size": len(recent_rows),
                "current_price": _quantize_money(current_price),
                "latest_price": _quantize_money(prices[0]),
                "latest_order_date": latest_row.get("order_date"),
                "mean_price": mean_price,
                "median_price": median_price,
                "usual_label": _usual_label(current_price, mean_price, median_price),
                "latest_change_label": _latest_change_label(prices),
                "price_source": "default_price"
                if (item_name.casefold(), unit.casefold()) in default_price_by_key
                else "latest_order",
            }
        )

    report.sort(
        key=lambda row: (
            {"lebih tinggi": 0, "lebih rendah": 1, "sekitar biasa": 2}.get(row["usual_label"], 3),
            row["item_name"].casefold(),
            (row["unit"] or "").casefold(),
        )
    )
    return report

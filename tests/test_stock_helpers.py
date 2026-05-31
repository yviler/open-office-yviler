import os
import sys
from decimal import Decimal

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from utils.db.stock import (
    _estimate_portions_from_stock_qty,
    _estimate_weight_usage_from_pos_qty,
)


def test_estimate_weight_usage_from_pos_qty_uses_grams_per_portion():
    result = _estimate_weight_usage_from_pos_qty(
        Decimal("8"),
        pos_unit="porsi",
        estimated_grams_per_menu_unit=Decimal("300"),
    )

    assert result == Decimal("2.4")


def test_estimate_weight_usage_from_pos_qty_uses_weight_units_directly():
    result = _estimate_weight_usage_from_pos_qty(
        Decimal("12"),
        pos_unit="ons",
        estimated_grams_per_menu_unit=None,
    )

    assert result == Decimal("1.2")


def test_estimate_portions_from_stock_qty_returns_none_without_estimate():
    assert (
        _estimate_portions_from_stock_qty(
            Decimal("15"),
            estimated_grams_per_menu_unit=None,
        )
        is None
    )


def test_estimate_portions_from_stock_qty_converts_kg_to_portions():
    result = _estimate_portions_from_stock_qty(
        Decimal("9"),
        estimated_grams_per_menu_unit=Decimal("300"),
    )

    assert result == Decimal("30")

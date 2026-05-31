import os
import sys
from datetime import date
from decimal import Decimal

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from utils.vendor_price_report import build_vendor_price_report


def test_build_vendor_price_report_uses_default_price_when_available():
    report = build_vendor_price_report(
        order_rows=[
            {"item_name": "Kepiting", "unit": "kg", "price": Decimal("120000"), "order_date": date(2026, 4, 3)},
            {"item_name": "Kepiting", "unit": "kg", "price": Decimal("115000"), "order_date": date(2026, 3, 28)},
            {"item_name": "Kepiting", "unit": "kg", "price": Decimal("110000"), "order_date": date(2026, 3, 18)},
        ],
        vendor_items=[
            {"name": "Kepiting", "unit": "kg", "default_price": Decimal("125000")},
        ],
    )

    assert len(report) == 1
    row = report[0]
    assert row["current_price"] == Decimal("125000.00")
    assert row["mean_price"] == Decimal("115000.00")
    assert row["median_price"] == Decimal("115000.00")
    assert row["usual_label"] == "lebih tinggi"
    assert row["latest_change_label"] == "naik"
    assert row["price_source"] == "default_price"


def test_build_vendor_price_report_falls_back_to_latest_order_price():
    report = build_vendor_price_report(
        order_rows=[
            {"item_name": "Udang", "unit": "kg", "price": Decimal("90000"), "order_date": date(2026, 4, 2)},
            {"item_name": "Udang", "unit": "kg", "price": Decimal("92000"), "order_date": date(2026, 3, 25)},
            {"item_name": "Udang", "unit": "kg", "price": Decimal("91000"), "order_date": date(2026, 3, 19)},
        ],
        vendor_items=[],
    )

    row = report[0]
    assert row["current_price"] == Decimal("90000.00")
    assert row["mean_price"] == Decimal("91000.00")
    assert row["median_price"] == Decimal("91000.00")
    assert row["usual_label"] == "lebih rendah"
    assert row["latest_change_label"] == "turun"
    assert row["price_source"] == "latest_order"


def test_build_vendor_price_report_marks_price_as_usual_when_between_mean_and_median():
    report = build_vendor_price_report(
        order_rows=[
            {"item_name": "Cumi", "unit": "kg", "price": Decimal("100"), "order_date": date(2026, 4, 4)},
            {"item_name": "Cumi", "unit": "kg", "price": Decimal("90"), "order_date": date(2026, 4, 3)},
            {"item_name": "Cumi", "unit": "kg", "price": Decimal("130"), "order_date": date(2026, 4, 2)},
        ],
        vendor_items=[],
    )

    row = report[0]
    assert row["mean_price"] == Decimal("106.67")
    assert row["median_price"] == Decimal("100.00")
    assert row["usual_label"] == "sekitar biasa"


def test_build_vendor_price_report_limits_history_per_item():
    report = build_vendor_price_report(
        order_rows=[
            {"item_name": "Ikan", "unit": "kg", "price": Decimal("100"), "order_date": date(2026, 4, 5)},
            {"item_name": "Ikan", "unit": "kg", "price": Decimal("200"), "order_date": date(2026, 4, 4)},
            {"item_name": "Ikan", "unit": "kg", "price": Decimal("300"), "order_date": date(2026, 4, 3)},
        ],
        vendor_items=[],
        recent_history_limit=2,
    )

    row = report[0]
    assert row["sample_size"] == 2
    assert row["mean_price"] == Decimal("150.00")
    assert row["median_price"] == Decimal("150.00")

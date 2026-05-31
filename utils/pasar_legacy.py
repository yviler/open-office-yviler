import datetime as dt
from collections import defaultdict
from openpyxl import load_workbook


def parse_month_sheet(ws):
    """
    Parse one legacy monthly sheet into a list of item rows.

    We ignore G/H columns and daily total rows.
    """
    rows = []
    current_date = None

    # Find header row: A == 'TANGGAL'
    header_row_idx = None
    for i, row in enumerate(ws.iter_rows(min_row=1, max_row=30, values_only=True), start=1):
        if row[0] == "TANGGAL":
            header_row_idx = i
            break

    if not header_row_idx:
        return rows

    for i, row in enumerate(ws.iter_rows(min_row=header_row_idx + 1, values_only=True),
                            start=header_row_idx + 1):
        # A: TANGGAL, B: NAMA BARANG, C: UNIT, D: BERAT, E: HARGA, F: JUMLAH, G/H ignore
        tanggal, nama, unit, berat, harga, jumlah, *_ = (list(row) + [None] * 10)

        if isinstance(tanggal, dt.datetime):
            current_date = tanggal.date()

        if current_date is None and not any([nama, unit, berat, harga, jumlah]):
            continue

        # daily total: nama is None, jumlah not None, others empty
        is_daily_total = (
            current_date is not None
            and nama is None
            and jumlah is not None
            and unit is None
            and berat is None
            and harga is None
        )
        if is_daily_total:
            continue

        if nama and (jumlah is not None):
            try:
                qty = float(berat) if berat is not None else None
                price = float(harga) if harga is not None else None
            except Exception:
                continue

            rows.append({
                "date": current_date,
                "item_name": str(nama).strip(),
                "unit": str(unit).strip() if unit else None,
                "qty": qty,
                "price": price,
            })

    return rows


def parse_legacy_workbook(filepath):
    wb = load_workbook(filepath, data_only=True)
    by_date = defaultdict(list)

    for sheet_name in wb.sheetnames:
        name = sheet_name.strip()
        if not name.isdigit():
            continue  # only sheets '1','2',...

        ws = wb[sheet_name]
        month_rows = parse_month_sheet(ws)
        for r in month_rows:
            if r["date"]:
                by_date[r["date"]].append(r)

    return by_date

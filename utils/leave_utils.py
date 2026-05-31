from datetime import date, timedelta


def calculate_leave_length(
    start_date: date | None,
    end_date: date | None,
    start_half: bool = False,
    end_half: bool = False,
) -> float:
    if not start_date or not end_date:
        return 0.0
    days = (end_date - start_date).days + 1
    length = float(days)
    if start_half:
        length -= 0.5
    if end_half:
        length -= 0.5
    if start_date == end_date and (start_half or end_half):
        return 0.5
    return max(length, 0.0)


def format_leave_length(length: float) -> str:
    return f"{length:g}"


def iter_dates(start_date: date, end_date: date):
    current = start_date
    while current <= end_date:
        yield current
        current += timedelta(days=1)

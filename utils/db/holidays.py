from __future__ import annotations

from datetime import date
import json
import urllib.request

from psycopg.rows import dict_row

from .auth import _conn


def ensure_holidays(year: int, country_code: str = "ID") -> None:
    if year <= 0:
        return
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT 1
                FROM office.holidays
                WHERE year = %s
                  AND country_code = %s
                  AND source = 'nager'
                LIMIT 1
                """,
                (year, country_code),
            )
            if cursor.fetchone():
                return

    holidays = _fetch_nager_holidays(year, country_code)
    if not holidays:
        return

    with _conn() as conn:
        with conn.cursor() as cursor:
            for item in holidays:
                holiday_date = item.get("date")
                name = (item.get("localName") or item.get("name") or "").strip()
                if not holiday_date or not name:
                    continue
                cursor.execute(
                    """
                    INSERT INTO office.holidays
                        (holiday_date, name, year, country_code, is_national, source)
                    VALUES
                        (%s, %s, %s, %s, %s, %s)
                    ON CONFLICT (holiday_date, name, country_code) DO NOTHING
                    """,
                    (
                        holiday_date,
                        name,
                        year,
                        country_code,
                        bool(item.get("global", True)),
                        "nager",
                    ),
                )
        conn.commit()


def get_holidays_between(
    start_date: date,
    end_date: date,
    country_code: str = "ID",
) -> list[dict]:
    if start_date > end_date:
        return []
    for year in range(start_date.year, end_date.year + 1):
        ensure_holidays(year, country_code)

    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT holiday_date, name, is_national
                FROM office.holidays
                WHERE holiday_date BETWEEN %s AND %s
                  AND country_code = %s
                ORDER BY holiday_date, name
                """,
                (start_date, end_date, country_code),
            )
            return cursor.fetchall()


def _fetch_nager_holidays(year: int, country_code: str) -> list[dict]:
    url = f"https://date.nager.at/api/v3/PublicHolidays/{year}/{country_code}"
    try:
        with urllib.request.urlopen(url, timeout=15) as response:
            payload = response.read()
        return json.loads(payload.decode("utf-8"))
    except Exception:
        return []

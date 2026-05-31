from decimal import Decimal, InvalidOperation


def normalize_money(raw_value) -> str | None:
    if raw_value is None:
        return None
    value = str(raw_value).strip()
    if not value:
        return None
    return value.replace(",", "")


def normalize_decimal(raw_value) -> str | None:
    if raw_value is None:
        return None
    value = str(raw_value).strip()
    if not value:
        return None
    if "," in value and "." in value:
        value = value.replace(".", "").replace(",", ".")
    else:
        value = value.replace(",", ".")
    return value


def parse_money(raw_value) -> Decimal:
    value = normalize_money(raw_value)
    if value is None:
        raise InvalidOperation
    return Decimal(value)


def parse_decimal_locale(raw_value) -> Decimal:
    value = normalize_decimal(raw_value)
    if value is None:
        raise InvalidOperation
    return Decimal(value)

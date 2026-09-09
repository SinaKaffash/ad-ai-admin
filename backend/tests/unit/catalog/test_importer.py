from pathlib import Path

import pytest

from ad_ops.domains.catalog.importer import parse_catalog_workbook
from ad_ops.shared.errors import ApplicationError


def test_supplied_catalog_parses_all_channels_and_price_rows() -> None:
    path = Path(__file__).resolve().parents[4] / "datasets" / "telegram_channels_catalog.xlsx"
    parsed = parse_catalog_workbook(path.read_bytes())

    assert len(parsed.channels) == 56
    assert len(parsed.plans) == 191
    assert parsed.channels[0].username == "akhbarefori"
    assert parsed.plans[0].final_price == 74_500_000
    assert parsed.plans[0].festival_price is None


def test_invalid_catalog_is_rejected() -> None:
    with pytest.raises(ApplicationError, match="قابل خواندن نیست"):
        parse_catalog_workbook(b"not an xlsx")

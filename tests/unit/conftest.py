import pytest

from tests.unit.helpers import make_raw


@pytest.fixture
def good_rows():
    return [
        ["536365", "85123A", "WHITE HANGING HEART", 6, "2010-12-01 08:26:00", 2.55, "17850", "UK"],
        ["536365", "71053", "WHITE METAL LANTERN", 6, "2010-12-01 08:26:00", 3.39, "17850", "UK"],
        ["000123", "22752", "SET 7 BABUSHKA NESTING BOXES", 2, "2010-12-01 08:28:00", 7.65,
         "13047", "France"],
    ]


@pytest.fixture
def raw_df(good_rows):
    return make_raw(good_rows)

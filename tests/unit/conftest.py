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


@pytest.fixture(autouse=True)
def dashboard_uses_python_and_never_reaches_real_hive(monkeypatch, request):
    """Unit tests run offline: the dashboard defaults to the Python reference here, and any
    attempt to query real Hive fails loudly unless a test mocks ``load_hive_data`` itself.

    ``test_hive_source.py`` tests ``load_hive_data`` itself, always with a fake runner and a
    patched connection probe, so the guard is not installed there."""
    import retailpulse.hive_source as hs

    monkeypatch.setenv("RETAILPULSE_DASHBOARD_SOURCE", "python")
    if request.module.__name__.endswith("test_hive_source"):
        return

    def blocked(*args, **kwargs):
        raise AssertionError("a unit test tried to reach real Hive; mock load_hive_data")

    monkeypatch.setattr(hs, "load_hive_data", blocked)

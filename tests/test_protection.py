from app.constants import STATUSES


def test_status_count():
    assert len(STATUSES) == 8

import pytest

from app.core.errors import QuotaExceededError, RateLimitedError
from app.core.rate_limit import SlidingWindowLimiter
from app.services.quota import check_upload_allowed

MB = 1024 * 1024


def test_quota_allows_within_limits():
    check_upload_allowed(10 * MB, 100 * MB, max_file=25 * MB, quota=200 * MB)
    check_upload_allowed(25 * MB, 175 * MB, max_file=25 * MB, quota=200 * MB)  # exactly at quota


def test_quota_rejects_oversize_file():
    with pytest.raises(QuotaExceededError) as e:
        check_upload_allowed(26 * MB, 0, max_file=25 * MB, quota=200 * MB)
    assert e.value.code == "file_too_large"


def test_quota_rejects_over_quota():
    with pytest.raises(QuotaExceededError) as e:
        check_upload_allowed(5 * MB, 198 * MB, max_file=25 * MB, quota=200 * MB)
    assert e.value.code == "quota_exceeded"


def test_quota_rejects_empty():
    with pytest.raises(QuotaExceededError) as e:
        check_upload_allowed(0, 0, max_file=25 * MB, quota=200 * MB)
    assert e.value.status_code == 400


def test_rate_limit_window_and_isolation():
    now = [0.0]
    lim = SlidingWindowLimiter(clock=lambda: now[0])
    for _ in range(3):
        lim.check("search", "u1", 3, 60)
    with pytest.raises(RateLimitedError) as e:
        lim.check("search", "u1", 3, 60)
    assert 1 <= e.value.retry_after <= 61
    lim.check("search", "u2", 3, 60)  # other user unaffected
    lim.check("upload", "u1", 3, 60)  # other bucket unaffected
    now[0] = 61.0
    lim.check("search", "u1", 3, 60)  # window slid

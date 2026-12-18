def test_leap_day(candidate):
    assert candidate("dates", "valid", "2024-02-29") is True


def test_invalid(candidate):
    assert candidate("dates", "valid", "2023-02-29") is False

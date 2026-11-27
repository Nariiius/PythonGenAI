import pytest

from scripts.check_staged import check


def test_commit_gate_accepts_exact_line_and_path_limits():
    diff = b"149\t150\tfirst\0" b"1\t0\tsecond\0" b"0\t0\tthird\0" b"0\t0\tfourth\0"
    assert check(diff) == (300, 4)


@pytest.mark.parametrize(
    ("diff", "error"),
    [
        (b"200\t101\tfile\0", "301 lines"),
        (b"1\t0\ta\0" b"1\t0\tb\0" b"1\t0\tc\0" b"1\t0\td\0" b"1\t0\te\0", "5 paths"),
        (b"-\t-\timage.png\0", "binary change"),
    ],
)
def test_commit_gate_rejects_large_or_uncountable_diffs(diff, error):
    with pytest.raises(ValueError, match=error):
        check(diff)

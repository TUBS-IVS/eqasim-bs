import pytest

from scripts import compare_pytest_junit


PASS = '<testcase classname="tests.test_a" name="test_case" />'
SKIP = (
    '<testcase classname="tests.test_b" name="test_case">'
    '<skipped type="pytest.skip" message="data missing" /></testcase>'
)
COLLECTION_SKIP = (
    '<testcase classname="tests.test_c" name="py">'
    '<skipped message="collection skipped">dependency missing</skipped></testcase>'
)


@pytest.mark.parametrize(
    ("second_shard", "diagnostic"),
    [
        (SKIP + COLLECTION_SKIP, None),
        (PASS + COLLECTION_SKIP, "tests.test_b"),
        (SKIP.replace("data missing", "disabled") + COLLECTION_SKIP, "disabled"),
        (SKIP + COLLECTION_SKIP.replace("dependency missing", "disabled"), "collection skipped"),
        (SKIP.replace("skipped", "failure") + COLLECTION_SKIP, "failure"),
        ("", "no testcase"),
    ],
)
def test_compares_serial_with_split_junit(tmp_path, capsys, second_shard, diagnostic):
    serial = tmp_path / "serial.xml"
    first = tmp_path / "shard-0.xml"
    second = tmp_path / "shard-1.xml"
    serial.write_text(
        f"<testsuite>{PASS * 2}{SKIP * 2}{COLLECTION_SKIP}</testsuite>",
        encoding="utf-8",
    )
    first.write_text(
        f"<testsuites><testsuite><testsuite>{PASS}</testsuite></testsuite>"
        f"<testsuite>{PASS}{SKIP}</testsuite></testsuites>",
        encoding="utf-8",
    )
    second.write_text(f"<testsuite>{second_shard}</testsuite>", encoding="utf-8")

    result = compare_pytest_junit.main([str(serial), str(first), str(second)])
    output = capsys.readouterr()

    if diagnostic is None:
        assert result == 0
        assert "5 testcase records" in output.out
    else:
        assert result != 0
        assert diagnostic in output.err

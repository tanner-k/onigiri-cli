from pathlib import Path

import pytest

from onigiri import junit

PYTEST_XML = """<?xml version="1.0" encoding="utf-8"?>
<testsuites>
  <testsuite name="pytest" tests="4" failures="1" errors="1" skipped="1">
    <testcase classname="tests.test_auth" name="test_login"
              file="tests/test_auth.py" time="0.01"/>
    <testcase classname="tests.test_auth" name="test_logout"
              file="tests/test_auth.py" time="0.01">
      <failure message="assert False">tests/test_auth.py:12</failure>
    </testcase>
    <testcase classname="tests.test_auth" name="test_boom"
              file="tests/test_auth.py" time="0.01">
      <error message="ZeroDivisionError">boom</error>
    </testcase>
    <testcase classname="tests.test_auth" name="test_skipped"
              file="tests/test_auth.py" time="0.00">
      <skipped message="no db"/>
    </testcase>
    <testcase classname="tests.test_auth.TestSession" name="test_expiry"
              file="tests/test_auth.py" time="0.02"/>
  </testsuite>
</testsuites>
"""

VITEST_XML = """<?xml version="1.0" encoding="utf-8"?>
<testsuites name="vitest">
  <testsuite name="src/auth.test.ts">
    <testcase classname="src/auth.test.ts" name="renders the login form"/>
    <testcase classname="src/auth.test.ts" name="rejects a bad password">
      <failure message="expected 401"/>
    </testcase>
  </testsuite>
</testsuites>
"""

# What pytest --junitxml actually writes when it has no `file` attribute to
# offer: the module path arrives dotted in `classname`, never as `path::name`.
FILELESS_PYTEST_XML = """<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest">
  <testcase classname="tests.test_auth" name="test_login" time="0.01"/>
  <testcase classname="tests.test_auth" name="test_login[case-1]" time="0.01"/>
  <testcase classname="tests.test_auth.TestSession" name="test_expiry" time="0.01"/>
  <testcase classname="tests.test_auth" name="test_logout" time="0.01">
    <failure message="assert False"/>
  </testcase>
</testsuite></testsuites>
"""


def _xml(tmp_path: Path, name: str, body: str) -> Path:
    p = tmp_path / name
    p.write_text(body, encoding="utf-8")
    return p


# --- normalize -------------------------------------------------------------

@pytest.mark.parametrize(
    ("node_id", "want"),
    [
        ("tests/test_auth.py::test_login", "tests.test_auth::test_login"),
        ("tests.test_auth::test_login", "tests.test_auth::test_login"),
        # parametrize ids survive verbatim — the brackets are part of the name
        ("tests/test_auth.py::test_x[case-1]", "tests.test_auth::test_x[case-1]"),
        # a class becomes another dotted prefix segment, matching pytest's
        # classname="tests.test_auth.TestSession"
        (
            "tests/test_auth.py::TestSession::test_expiry",
            "tests.test_auth.TestSession::test_expiry",
        ),
        (
            "tests.test_auth.TestSession::test_expiry",
            "tests.test_auth.TestSession::test_expiry",
        ),
        ("src/auth.test.ts::renders the login form", "src.auth.test::renders the login form"),
        ("test_login", "test_login"),  # a bare name has nothing to normalize
    ],
)
def test_normalize_collapses_both_spellings_onto_one_form(node_id: str, want: str) -> None:
    assert junit.normalize(node_id) == want


def test_normalize_is_idempotent() -> None:
    once = junit.normalize("tests/test_auth.py::TestSession::test_expiry")
    assert junit.normalize(once) == once


def test_normalize_does_not_eat_a_dotted_package_segment() -> None:
    # ".api" is a package segment, not a file extension; stripping it would
    # silently merge tests.api::x with tests::x.
    assert junit.normalize("tests.api::test_x") == "tests.api::test_x"


# --- parse_junit -----------------------------------------------------------

def test_parse_junit_maps_pass_and_fail(tmp_path: Path) -> None:
    results = junit.parse_junit([_xml(tmp_path, "junit.xml", PYTEST_XML)])
    assert results["tests/test_auth.py::test_login"] == "green"
    assert results["tests/test_auth.py::test_logout"] == "red"


def test_parse_junit_treats_an_error_as_red(tmp_path: Path) -> None:
    results = junit.parse_junit([_xml(tmp_path, "junit.xml", PYTEST_XML)])
    assert results["tests/test_auth.py::test_boom"] == "red"


def test_parse_junit_omits_skipped_tests(tmp_path: Path) -> None:
    results = junit.parse_junit([_xml(tmp_path, "junit.xml", PYTEST_XML)])
    assert "tests/test_auth.py::test_skipped" not in results


def test_parse_junit_handles_a_class_based_node_id(tmp_path: Path) -> None:
    results = junit.parse_junit([_xml(tmp_path, "junit.xml", PYTEST_XML)])
    assert results["tests/test_auth.py::TestSession::test_expiry"] == "green"


def test_parse_junit_handles_a_file_less_reporter(tmp_path: Path) -> None:
    results = junit.parse_junit([_xml(tmp_path, "junit.xml", VITEST_XML)])
    assert results["src/auth.test.ts::renders the login form"] == "green"
    assert results["src/auth.test.ts::rejects a bad password"] == "red"


def test_parse_junit_prefers_red_on_a_colliding_bare_name(tmp_path: Path) -> None:
    body = """<testsuites><testsuite name="s">
      <testcase classname="a" name="test_x" file="a.py"/>
      <testcase classname="b" name="test_x" file="b.py"><failure/></testcase>
    </testsuite></testsuites>"""
    results = junit.parse_junit([_xml(tmp_path, "junit.xml", body)])
    assert results["a.py::test_x"] == "green"
    assert results["b.py::test_x"] == "red"
    assert results["test_x"] == "red", "an ambiguous bare name must fail safe"


def test_parse_junit_rejects_malformed_xml(tmp_path: Path) -> None:
    with pytest.raises(junit.JUnitError, match="not valid XML"):
        junit.parse_junit([_xml(tmp_path, "junit.xml", "<testsuites")])


def test_parse_junit_rejects_an_empty_file_list() -> None:
    with pytest.raises(junit.JUnitError, match="no JUnit XML"):
        junit.parse_junit([])


def test_parse_junit_ignores_a_nameless_testcase(tmp_path: Path) -> None:
    body = '<testsuites><testsuite name="s"><testcase classname="a"/></testsuite></testsuites>'
    assert junit.parse_junit([_xml(tmp_path, "junit.xml", body)]) == {}


# --- lookup: the node-id mapping, which is the whole point ------------------

@pytest.mark.parametrize(
    ("target", "want"),
    [
        ("tests/test_auth.py::test_login", "green"),
        ("tests/test_auth.py::test_login[case-1]", "green"),
        ("tests/test_auth.py::TestSession::test_expiry", "green"),
        ("tests/test_auth.py::test_logout", "red"),
    ],
)
def test_lookup_maps_a_pytest_node_id_onto_a_dotted_classname(
    tmp_path: Path, target: str, want: str
) -> None:
    """`path::name` is never spelled that way in the report. It still has to match."""
    results = junit.parse_junit([_xml(tmp_path, "junit.xml", FILELESS_PYTEST_XML)])
    assert target not in results, "this test would be vacuous if it matched verbatim"
    assert junit.lookup(results, target) == want


def test_lookup_matches_a_verbatim_node_id_too(tmp_path: Path) -> None:
    results = junit.parse_junit([_xml(tmp_path, "junit.xml", PYTEST_XML)])
    assert junit.lookup(results, "tests/test_auth.py::test_login") == "green"


def test_lookup_returns_none_for_a_target_that_ran_nothing(tmp_path: Path) -> None:
    results = junit.parse_junit([_xml(tmp_path, "junit.xml", PYTEST_XML)])
    assert junit.lookup(results, "tests/test_auth.py::test_typo") is None


def test_lookup_returns_none_for_a_skipped_target(tmp_path: Path) -> None:
    # A skip is not evidence the test passed, so it must not resolve at all.
    results = junit.parse_junit([_xml(tmp_path, "junit.xml", PYTEST_XML)])
    assert junit.lookup(results, "tests/test_auth.py::test_skipped") is None

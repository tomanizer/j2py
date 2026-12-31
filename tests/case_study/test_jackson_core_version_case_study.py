"""Direct ports from Jackson Core 2.18.2 VersionClassTest, followed by separate checks."""

from __future__ import annotations

import hashlib
from unittest.mock import patch

import pytest

from tests.case_study import jackson_core_version_harness as harness


@pytest.fixture(scope="module")
def translation():
    return harness.translate_version()


@pytest.fixture(scope="module")
def version(translation):
    return harness.link_version(translation)


def test_equals_and_hash_code(version) -> None:
    """Port all three assertions in VersionClassTest.equalsAndHashCode."""
    first = version(1, 2, 3, "", "", "")
    second = version(1, 2, 3, "", "", "")
    assert first.equals(second) is True
    assert second.equals(first) is True
    assert first.hash_code() == second.hash_code()


# Nine upstream ordering tests. Keep exact differences where the original checks them.
@pytest.mark.parametrize(
    ("args", "expected"),
    [
        pytest.param((0, -263, -1820, "", "", ""), 263, id="compareToOne"),
        pytest.param((0, 0, 0, "", "", ""), 0, id="compareToReturningZero"),
    ],
)
def test_unknown_exact_difference(version, args: tuple, expected: int) -> None:
    assert version.unknown_version().compare_to(version(*args)) == expected


def test_creates_version_taking_six_arguments_and_calls_compare_to(version) -> None:
    left = version(0, 0, 0, None, None, "")
    right = version(0, 0, 0, "", "", "//0.0.0")
    assert left.compare_to(right) < 0


def test_compare_to_two(version) -> None:
    assert version.unknown_version().compare_to(version(-1, 0, 0, "0.0.0", "", "")) > 0


def test_compare_to_six_arguments_and_unknown_version(version) -> None:
    other = version(0, 0, 0, "//0.0.0", "//0.0.0", "")
    assert version.unknown_version().compare_to(other) < 0


def test_compare_to_snapshot_same(version) -> None:
    left = version(0, 0, 0, "alpha", "com.fasterxml", "bogus")
    right = version(0, 0, 0, "alpha", "com.fasterxml", "bogus")
    assert left.compare_to(right) == 0


@pytest.mark.parametrize(
    ("first", "second"),
    [
        pytest.param("alpha", "beta", id="compareToSnapshotDifferent"),
        pytest.param("beta", None, id="compareWhenOnlyFirstHasSnapshot"),
        pytest.param("beta", "", id="compareWhenOnlySecondHasSnapshot"),
    ],
)
def test_snapshot_order_in_both_directions(version, first: str, second: str | None) -> None:
    earlier = version(0, 0, 0, first, "com.fasterxml", "bogus")
    later = version(0, 0, 0, second, "com.fasterxml", "bogus")
    assert earlier.compare_to(later) < 0
    assert later.compare_to(earlier) > 0


# Independent checks derived from the Version source, outside the upstream test count.
@pytest.mark.parametrize(
    ("field", "first", "second", "difference"),
    [
        ("group", "", "//0.0.0", -7),
        ("artifact", "", "//0.0.0", -7),
        ("snapshot", "alpha", "zeta", -25),
        ("snapshot", "😀", "\ue000", -1987),
    ],
)
def test_exact_version_string_differences(version, field, first, second, difference) -> None:
    def build(value):
        parts = {"snapshot": "rc", "group": "group", "artifact": "artifact"}
        parts[field] = value
        return version(1, 2, 3, parts["snapshot"], parts["group"], parts["artifact"])

    left, right = build(first), build(second)
    assert left.compare_to(right) == difference
    assert right.compare_to(left) == -difference


def test_unknown_is_a_singleton_not_just_zero(version) -> None:
    unknown = version.unknown_version()
    assert version.unknown_version() is unknown
    assert unknown.is_unknown_version() is True
    assert version(0, 0, 0, None, None, None).is_unknown_version() is False


def test_short_constructor_and_release_label(version) -> None:
    release = version(1, 2, 3, None)
    assert release.get_major_version() == 1
    assert release.get_minor_version() == 2
    assert release.get_patch_level() == 3
    assert (release.get_group_id(), release.get_artifact_id()) == ("", "")
    assert release.to_string() == "1.2.3"
    assert release.to_full_string() == "//1.2.3"


@pytest.mark.parametrize(("label", "expected"), [(None, False), ("", False), ("rc", True)])
def test_snapshot_flag_is_boolean(version, label: str | None, expected: bool) -> None:
    assert version(1, 2, 3, label, "com.fasterxml", "core").is_snapshot() is expected


def test_qualified_snapshot_label(version) -> None:
    snapshot = version(1, 2, 3, "rc", "com.fasterxml", "core")
    assert snapshot.to_string() == "1.2.3-rc"
    assert snapshot.to_full_string() == "com.fasterxml/core/1.2.3-rc"


def test_exact_upstream_pair() -> None:
    expected = {
        "Version.java": "e16cd8bc5b185ac04e177de24d9e72eefd701a369e311ef5f776b2f76400b485",
        "VersionClassTest.java": "d5449cfb5077fca3f2ba64d7fae34326f6bef5c16045768e57d5060dde5b32eb",
    }
    for filename, digest in expected.items():
        assert hashlib.sha256((harness.JAVA_DIR / filename).read_bytes()).hexdigest() == digest


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        pytest.param((1, 2, 3, "", "", ""), 2, id="upstream-pair"),
        pytest.param((1, 2, 3, None, None, None), 2, id="null-qualifier"),
        pytest.param(
            (2, 18, 2, "rc-1", "com.fasterxml.jackson", "jackson-core"),
            -1063863816,
            id="qualified-snapshot",
        ),
        pytest.param((2147483647, -1, 1, "é", "a", "b"), -2147483415, id="signed-overflow"),
    ],
)
def test_exact_java_hash_code(version, args: tuple, expected: int) -> None:
    # Two equal Python hashes alone cannot establish the Java result.
    assert version(*args).hash_code() == expected


def test_version_equality_requires_the_same_runtime_class(version) -> None:
    class Derived(version):
        pass

    args = (1, 2, 3, None, "group", "artifact")
    original = version(*args)
    derived = Derived(*args)
    assert original.equals(original) is True
    assert original.equals(None) is False
    assert original.equals(version(*args)) is True
    assert original.equals(derived) is False
    assert derived.equals(original) is False


@pytest.mark.parametrize(
    "changed",
    [
        pytest.param((2, 2, 3, None, "group", "artifact"), id="major"),
        pytest.param((1, 3, 3, None, "group", "artifact"), id="minor"),
        pytest.param((1, 2, 4, None, "group", "artifact"), id="patch"),
        pytest.param((1, 2, 3, "", "group", "artifact"), id="snapshot"),
        pytest.param((1, 2, 3, None, "other", "artifact"), id="group"),
        pytest.param((1, 2, 3, None, "group", "other"), id="artifact"),
    ],
)
def test_version_equality_checks_each_field(version, changed: tuple) -> None:
    original = version(1, 2, 3, None, "group", "artifact")
    other = version(*changed)
    assert original.equals(other) is False
    assert other.equals(original) is False


def test_rule_only_metrics(translation) -> None:
    assert translation.parse_ok and not translation.used_llm
    assert translation.diagnostics.coverage == 1.0
    assert not translation.diagnostics.unhandled
    assert "TODO(j2py)" not in translation.python_source
    assert "__j2py_todo__" not in translation.python_source


def test_no_external_stubs_or_residual_patches(translation) -> None:
    # Lock what the shared loader actually receives, including its injection point.
    original = translation.python_source
    with patch.object(harness, "load_translated_module") as loader:
        harness.link_version(translation)
    loader.assert_called_once_with(original, "_jackson_core_version", injected_globals={})

"""Import-policy coverage for Java platform/external types."""

from __future__ import annotations

import ast

import pytest

from j2py.analyze.symbols import extract_symbols
from j2py.parse.java_ast import parse_file, parse_source
from j2py.translate.name_resolution import (
    TypeBinding,
    build_file_name_bindings,
    imported_type_bindings,
)
from j2py.translate.rules.imports import java_import_policy
from j2py.translate.skeleton import translate_skeleton_with_diagnostics
from tests.conftest import CORPUS_CONSTRUCT_FIXTURES
from tests.translate.skeleton.helpers import (
    CFG,
    FIXTURES,
    assert_module_executes,
    translate_source_with_diagnostics,
)


@pytest.mark.parametrize(
    ("java_name", "python_name", "import_lines", "source"),
    [
        ("java.lang.Integer", "Integer", (), "drop_import"),
        (
            "java.util.Comparator",
            "Comparator",
            ("from j2py_runtime import Comparator",),
            "platform_placeholder",
        ),
        (
            "javax.management.ObjectName",
            "ObjectName",
            ("from j2py_runtime import ObjectName",),
            "platform_placeholder",
        ),
        (
            "javax.management.MalformedObjectNameException",
            "MalformedObjectNameException",
            ("from j2py_runtime import MalformedObjectNameException",),
            "platform_placeholder",
        ),
        (
            "org.springframework.core.NativeDetector",
            "NativeDetector",
            ("from typing import Any as NativeDetector",),
            "external_placeholder",
        ),
        (
            "java.sql.Connection",
            "Connection",
            ("from typing import Any as Connection",),
            "platform_placeholder",
        ),
        (
            "java.sql.SQLException",
            "OSError",
            (),
            "platform_placeholder",
        ),
        ("java.util.EnumSet", "EnumSet", (), "drop_import"),
        ("java.util.Locale", "Locale", (), "drop_import"),
        (
            "javax.sql.DataSource",
            "DataSource",
            ("from typing import Any as DataSource",),
            "platform_placeholder",
        ),
        (
            "org.springframework.jdbc.core.BeanPropertyRowMapper",
            "BeanPropertyRowMapper",
            ("from typing import Any as BeanPropertyRowMapper",),
            "external_placeholder",
        ),
    ],
)
def test_java_import_policy_classifies_evidence_types(
    java_name: str,
    python_name: str,
    import_lines: tuple[str, ...],
    source: str,
) -> None:
    policy = java_import_policy(java_name, CFG)

    assert policy is not None
    assert policy.python_name == python_name
    assert policy.import_lines == import_lines
    assert policy.source == source


def test_platform_import_bindings_do_not_request_java_module_imports() -> None:
    parsed = parse_source(
        """
        package org.springframework.jmx.support;

        import java.util.Comparator;
        import javax.management.ObjectName;
        import javax.management.MalformedObjectNameException;
        import org.springframework.core.NativeDetector;
        import com.example.ProjectType;

        public class UsesImports {}
        """,
    )

    bindings = imported_type_bindings(parsed, CFG)

    assert bindings["Comparator"] == TypeBinding(
        java_name="java.util.Comparator",
        raw_name="Comparator",
        python_name="Comparator",
        import_line="from j2py_runtime import Comparator",
        source="platform_placeholder",
    )
    assert bindings["ObjectName"].import_line == "from j2py_runtime import ObjectName"
    assert bindings["MalformedObjectNameException"].import_line == (
        "from j2py_runtime import MalformedObjectNameException"
    )
    assert bindings["NativeDetector"].source == "external_placeholder"
    assert bindings["ProjectType"] == TypeBinding(
        java_name="com.example.ProjectType",
        raw_name="ProjectType",
        python_name="ProjectType",
        import_line="from com.example.ProjectType import ProjectType",
    )


def test_raw_jdbc_fixture_preserves_boundaries_without_java_imports() -> None:
    parsed = parse_file(FIXTURES / "java" / "RawJdbcBoundary.java")
    result = translate_skeleton_with_diagnostics(parsed, extract_symbols(parsed), CFG)

    ast.parse(result.source)
    assert "from java.sql" not in result.source
    assert "from javax.sql" not in result.source
    assert "from typing import Any as Connection" in result.source
    assert "from typing import Any as DataSource" in result.source
    assert "from typing import Any as DriverManager" in result.source
    assert "from typing import Any as PreparedStatement" in result.source
    assert "from typing import Any as ResultSet" in result.source
    assert (
        "# TODO(j2py): JDBC boundary uses placeholders; configure "
        "import_map/type_map or migrate through SQLAlchemy/project DB shim." in result.source
    )
    assert "def load_name(self, connection: Connection," in result.source
    assert "-> str:" in result.source
    assert "def open_(self, url: str) -> Connection:" in result.source
    assert "return DriverManager.get_connection(url)" in result.source
    assert 'raise OSError("missing owner")' in result.source
    assert any(
        warning.category == "jdbc-boundary"
        and "SQLAlchemy" in warning.reason
        and warning.facts.get("java_import") == "java.sql.Connection"
        for warning in result.diagnostics.warnings
    )


def test_configured_jdbc_import_map_suppresses_boundary_todo() -> None:
    cfg = CFG.model_copy(
        update={
            "import_map": {
                **CFG.import_map,
                "java.sql.Connection": "from project.db import Connection",
            },
        },
    )
    result = translate_source_with_diagnostics(
        """
        import java.sql.Connection;

        public class ConfiguredJdbcBoundary {
            public Connection connection() {
                return null;
            }
        }
        """,
        cfg=cfg,
    )

    ast.parse(result.source)
    assert "from project.db import Connection" in result.source
    assert "# TODO(j2py): JDBC boundary uses placeholders;" not in result.source
    assert not [
        warning for warning in result.diagnostics.warnings if warning.category == "jdbc-boundary"
    ]


def test_sql_exception_maps_to_oserror_in_catch_and_throw() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.sql.SQLException;

        public class SqlExceptionBoundary {
            public void wrap() {
                try {
                    throw new SQLException("bad");
                }
                catch (SQLException ex) {
                    throw new SQLException("wrapped", ex);
                }
            }
        }
        """,
    )

    ast.parse(result.source)
    assert "from java.sql" not in result.source
    assert "# TODO(j2py): JDBC boundary uses placeholders;" in result.source
    assert 'raise OSError("bad")' in result.source
    assert "except OSError as ex:" in result.source
    assert 'raise OSError("wrapped") from ex' in result.source


def test_implicit_java_lang_type_does_not_become_same_package_import() -> None:
    parsed = parse_source(
        """
        package com.example;

        public class UsesImplicitInteger {
            public int compare(int left, int right) {
                return Integer.compare(left, right);
            }
        }
        """,
    )
    bindings = build_file_name_bindings(parsed, extract_symbols(parsed), CFG)

    resolved = bindings.imported_types.get("Integer")
    assert resolved is None

    result = translate_skeleton_with_diagnostics(parsed, extract_symbols(parsed), CFG)

    ast.parse(result.source)
    assert "from com.example.Integer import Integer" not in result.source
    assert "return ((left > right) - (left < right))" in result.source


def test_implicit_java_lang_jdk_calls_do_not_become_same_package_imports() -> None:
    parsed = parse_source(
        """
        package com.github.zafarkhaja.semver;

        public class JdkRefs {
            public long parse(String value) {
                Long parsed = Long.valueOf(value);
                return Math.incrementExact(parsed);
            }

            public int hash(long value) {
                return Long.hashCode(value);
            }

            public String join(String a, String b) {
                StringBuilder builder = new StringBuilder();
                builder.append(a);
                return String.join(".", a, b) + builder.toString();
            }

            public String joinOne(String a) {
                return String.join("-", a);
            }

            public String fromChars(char[] chars) {
                return new String(chars);
            }

            public void copy(String[] src, String[] dest) {
                System.arraycopy(src, 0, dest, 1, 2);
            }
        }
        """,
    )

    result = translate_skeleton_with_diagnostics(parsed, extract_symbols(parsed), CFG)

    ast.parse(result.source)
    assert "from com.github.zafarkhaja.semver.Long import Long" not in result.source
    assert "from com.github.zafarkhaja.semver.Math import Math" not in result.source
    assert "from com.github.zafarkhaja.semver.String import String" not in result.source
    assert (
        "from com.github.zafarkhaja.semver.StringBuilder import StringBuilder" not in result.source
    )
    assert "from com.github.zafarkhaja.semver.System import System" not in result.source
    assert "from j2py_runtime import (\n" in result.source
    for helper in (
        "StringBuilder",
        "_j2py_arraycopy",
        "_j2py_long_hash_code",
        "_j2py_signed",
        "_j2py_string_join",
    ):
        assert f"    {helper},\n" in result.source
    assert "_j2py_string_from_value" not in result.source
    assert "parsed = int(value)" in result.source
    assert "return _j2py_signed((parsed + 1), 64, checked=True)" in result.source
    assert "return _j2py_long_hash_code(value)" in result.source
    refs = assert_module_executes(result.source)["JdkRefs"]()
    assert refs.join("a", "b") == "a.ba"
    assert refs.join("a", None) == "a.nulla"
    assert refs.join_one("text") == "text"
    assert refs.join_one(None) == "null"
    assert 'return "".join(chars)' in result.source
    assert "_j2py_arraycopy(src, 0, dest, 1, 2)" in result.source


def test_explicit_util_enumset_and_locale_do_not_become_java_imports() -> None:
    result = translate_source_with_diagnostics(
        """
        package com.github.zafarkhaja.semver;

        import java.util.EnumSet;
        import java.util.Locale;

        public class UtilRefs {
            public String render(Kind kind) {
                return String.format(Locale.US, "%s", kind);
            }

            public EnumSet<Kind> only(Kind kind) {
                return EnumSet.of(kind);
            }

            enum Kind {
                ALPHA
            }
        }
        """,
    )

    ast.parse(result.source)
    assert "from java.util" not in result.source
    assert "from com.github.zafarkhaja.semver.EnumSet import EnumSet" not in result.source
    assert "from com.github.zafarkhaja.semver.Locale import Locale" not in result.source
    assert 'return "%s" % kind' in result.source
    # EnumSet.of lowers to the order-preserving runtime EnumSet (not a plain
    # Python set, which would lose Java's ordinal iteration order and toString).
    assert "return EnumSet.of(kind)" in result.source
    assert "from j2py_runtime import EnumSet" in result.source


def test_enum_set_factory_methods_route_to_runtime_enum_set() -> None:
    result = translate_source_with_diagnostics(
        """
        package com.example;

        import java.util.EnumSet;

        public class EnumSetFactories {
            enum Color { RED, GREEN, BLUE }

            void build() {
                EnumSet<Color> a = EnumSet.allOf(Color.class);
                EnumSet<Color> n = EnumSet.noneOf(Color.class);
                EnumSet<Color> r = EnumSet.range(Color.RED, Color.GREEN);
                EnumSet<Color> c = EnumSet.copyOf(a);
                EnumSet<Color> inverse = EnumSet.complementOf(n);
            }
        }
        """,
    )

    ast.parse(result.source)
    assert "from j2py_runtime import EnumSet" in result.source
    assert "EnumSet.all_of(" in result.source
    assert "EnumSet.none_of(" in result.source
    assert "EnumSet.range(" in result.source
    assert "EnumSet.copy_of(" in result.source
    assert "EnumSet.complement_of(" in result.source


def test_math_increment_exact_warns_overflow_semantics_not_preserved() -> None:
    result = translate_source_with_diagnostics(
        """
        package com.example;

        public class Counter {
            int bump(int value) {
                return Math.incrementExact(value);
            }
        }
        """,
    )

    ast.parse(result.source)
    assert "(value + 1)" in result.source
    reasons = [diagnostic.reason for diagnostic in result.diagnostics.warnings]
    assert any("incrementExact" in reason and "overflow" in reason for reason in reasons)


def test_java_lang_runtime_exception_superclass_maps_to_builtin_exception() -> None:
    parsed = parse_source(
        """
        package com.example;

        public class CustomFailure extends RuntimeException {
        }
        """,
    )
    result = translate_skeleton_with_diagnostics(parsed, extract_symbols(parsed), CFG)

    ast.parse(result.source)
    assert "from com.example.RuntimeException import RuntimeException" not in result.source
    assert "from j2py_runtime import RuntimeException" in result.source
    assert "class CustomFailure(RuntimeException):" in result.source


def test_anonymous_comparator_fixture_has_no_bogus_platform_imports() -> None:
    parsed = parse_file(FIXTURES / "llm" / "AnonymousComparator.java")
    result = translate_skeleton_with_diagnostics(parsed, extract_symbols(parsed), CFG)

    ast.parse(result.source)
    assert "from java." not in result.source
    assert "from javax." not in result.source
    assert "from com.example.Integer import Integer" not in result.source
    assert "from j2py_runtime import Comparator" in result.source
    assert "class _J2pyAnonymous1:" in result.source
    assert "class _J2pyAnonymous1(Comparator):" not in result.source
    assert (
        "return _j2py_integer_compare(_j2py_utf16_length(a), _j2py_utf16_length(b))"
        in result.source
    )
    compare = assert_module_executes(result.source)["AnonymousComparator"]().by_length().compare
    assert compare("😀", "ab") == 0
    assert compare("😀", "a") == 1
    assert compare("a", "abcd") == -1


@pytest.mark.parametrize(
    "fixture_path",
    [
        FIXTURES / "llm" / "AnonymousComparator.java",
        CORPUS_CONSTRUCT_FIXTURES / "JdkComparatorAnonymousClass.java",
    ],
    ids=["AnonymousComparator", "JdkComparatorAnonymousClass"],
)
def test_comparator_anonymous_class_uses_runtime_protocol_without_subclassing(
    fixture_path,
) -> None:
    parsed = parse_file(fixture_path)
    result = translate_skeleton_with_diagnostics(parsed, extract_symbols(parsed), CFG)

    ast.parse(result.source)
    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "from j2py_runtime import Comparator" in result.source
    assert "from java." not in result.source
    assert "class _J2pyAnonymous1:" in result.source
    assert "class _J2pyAnonymous1(Comparator):" not in result.source
    assert "def compare(self, a: str, b: str) -> int:" in result.source


def test_object_name_probe_has_no_bogus_platform_imports() -> None:
    result = translate_source_with_diagnostics(
        """
        package org.springframework.jmx.support;

        import javax.management.ObjectName;
        import javax.management.MalformedObjectNameException;

        public class ObjectNameManagerProbe {
            public ObjectName getInstance(String name) throws MalformedObjectNameException {
                return ObjectName.getInstance(name);
            }
        }
        """,
    )

    ast.parse(result.source)
    assert "from java." not in result.source
    assert "from javax." not in result.source
    assert "from j2py_runtime import ObjectName" in result.source
    assert "from j2py_runtime import MalformedObjectNameException" in result.source
    assert "def get_instance(self, name: str) -> ObjectName:" in result.source
    assert "return ObjectName.get_instance(name)" in result.source

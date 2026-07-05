"""Enforce the core / j2py-wire / framework-plugin import boundaries at the AST level.

The j2py core translator and the ``j2py.wire`` sidecar consumer are deliberately kept on
opposite sides of a serialized contract (``*.wiring.json``). This test locks the seam so a
future package split stays mechanical:

1. Core never depends on the consumer: nothing under ``j2py/`` (outside ``j2py/wire/``) may
   import ``j2py.wire`` -- the dependency arrow only points consumer -> core.
2. The consumer touches core only through the public facade: modules under ``j2py/wire/``
   may import core *only* via ``j2py.wiring_contract`` (plus their own package), never
   ``j2py.pipeline`` or ``j2py.translate.*`` Internal surfaces.
3. Core depends on framework producer plugins only through
   ``j2py.translate.framework_dispatch``. Plugins remain config-injected and may import
   core internals, but translate emitters never import plugin implementation modules
   directly.

See ADR 0022 / ADR 0024 and docs/developer/API_STABILITY.md.

Scope note: these tests use static AST analysis and therefore catch source-level imports
only. Dynamic imports (``importlib.import_module``, ``__import__``) are not detected.
"""

from __future__ import annotations

import ast
import importlib
import sys
import types
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
PKG_ROOT = REPO_ROOT / "j2py"

WIRE_PKG = "j2py.wire"
CONTRACT_MODULE = "j2py.wiring_contract"
PLUGINS_PKG = "j2py.framework_plugins"
FRAMEWORK_SEAM_MODULE = "j2py.translate.framework_dispatch"

TRANSLATE_ROOT = PKG_ROOT / "translate"
TRANSLATE_DOMAIN_ROOT_MODULES = {
    "classes.py",
    "expressions.py",
    "overloads.py",
    "statements.py",
}
TRANSLATE_DOMAIN_PREFIXES = (
    "class_",
    "expr_",
    "overload_",
    "stmt_",
    "stream_",
)
TRANSLATE_FORBIDDEN_FRAMEWORK_MODULES = {
    "bean_validation.py",
    "framework_annotations.py",
    "jdbc_row_mapper.py",
    "spring_model.py",
    "spring_repository.py",
    "spring_settings.py",
    "sqlalchemy_model.py",
    "expr/jdbc_calls.py",
}


def _module_name(path: Path) -> str:
    rel = path.relative_to(REPO_ROOT).with_suffix("")
    parts = list(rel.parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _imported_j2py_targets(path: Path) -> set[str]:
    """Absolute ``j2py.*`` modules imported by ``path``, including resolved relative imports."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    targets: set[str] = set()
    module_parts = _module_name(path).split(".")
    # __init__.py *is* the package, so level=1 stays at the same depth;
    # regular modules belong to the package one level up.
    is_init = path.name == "__init__.py"
    package_parts = module_parts if is_init else module_parts[:-1]

    def _add(name: str) -> None:
        if name == "j2py" or name.startswith("j2py."):
            targets.add(name)

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                _add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0:
                # absolute import
                if node.module:
                    _add(node.module)
            else:
                # relative import: strip (level-1) parts above the package root
                base = package_parts[: len(package_parts) - (node.level - 1)]
                if node.module:
                    # e.g. ``from .schema import X``  or  ``from ..pipeline import X``
                    _add(".".join(base + [node.module]))
                else:
                    # e.g. ``from . import schema, loader`` — each alias is a submodule
                    for alias in node.names:
                        _add(".".join(base + [alias.name]))
    return targets


def _is_wire(target: str) -> bool:
    # NB: the trailing dot matters -- ``j2py.wiring_contract`` must NOT count as wire.
    return target == WIRE_PKG or target.startswith(WIRE_PKG + ".")


def _is_plugin(target: str) -> bool:
    return target == PLUGINS_PKG or target.startswith(PLUGINS_PKG + ".")


def _python_files() -> list[Path]:
    return sorted(PKG_ROOT.rglob("*.py"))


def test_doctor_subsystem_uses_package_namespace() -> None:
    assert (PKG_ROOT / "doctor" / "__init__.py").exists(), "expected j2py.doctor facade package"
    assert not (PKG_ROOT / "doctor.py").exists(), "doctor facade belongs at j2py/doctor/__init__.py"
    root_modules = sorted(path.name for path in PKG_ROOT.glob("doctor_*.py"))
    assert not root_modules, (
        "doctor implementation modules belong under j2py/doctor/: " + ", ".join(root_modules)
    )


def test_translate_domain_modules_use_package_namespaces() -> None:
    expected_packages = ("classes", "expr", "overload", "stmt", "stream")
    missing = [
        f"{package}/__init__.py"
        for package in expected_packages
        if not (TRANSLATE_ROOT / package / "__init__.py").exists()
    ]
    missing.extend(
        f"{package}/facade.py"
        for package in expected_packages
        if not (TRANSLATE_ROOT / package / "facade.py").exists()
    )
    assert not missing, "expected translate domain packages: " + ", ".join(missing)

    root_domain_modules = sorted(
        path.name
        for path in TRANSLATE_ROOT.glob("*.py")
        if path.name in TRANSLATE_DOMAIN_ROOT_MODULES
        or path.name.startswith(TRANSLATE_DOMAIN_PREFIXES)
    )
    assert not root_domain_modules, (
        "translate domain modules belong under "
        "j2py/translate/{classes,expr,overload,stmt,stream}/: " + ", ".join(root_domain_modules)
    )


def test_framework_lowering_modules_live_outside_translate() -> None:
    offenders = sorted(
        str(path.relative_to(TRANSLATE_ROOT))
        for path in TRANSLATE_ROOT.rglob("*.py")
        if str(path.relative_to(TRANSLATE_ROOT)) in TRANSLATE_FORBIDDEN_FRAMEWORK_MODULES
    )
    assert not offenders, (
        "framework lowering implementations belong under j2py/framework_plugins/: "
        + ", ".join(offenders)
    )


def test_reporting_modules_use_package_namespace() -> None:
    assert (PKG_ROOT / "reporting" / "__init__.py").exists(), "expected j2py.reporting package"
    root_modules = sorted(
        path.name
        for path in (PKG_ROOT / name for name in ("report.py", "sarif.py"))
        if path.exists()
    )
    assert not root_modules, (
        "reporting implementation modules belong under j2py/reporting/: " + ", ".join(root_modules)
    )


def test_reporting_public_compatibility_imports() -> None:
    from j2py.report import write_translation_report
    from j2py.sarif import assessment_to_sarif

    from j2py.reporting.report import render_dashboard
    from j2py.reporting.sarif import SARIF_VERSION

    assert callable(write_translation_report)
    assert callable(render_dashboard)
    assert callable(assessment_to_sarif)
    assert SARIF_VERSION == "2.1.0"


def test_lazy_module_alias_caches_resolved_target(monkeypatch) -> None:
    import j2py

    public_name = "j2py._test_report_alias"
    target_name = "j2py.reporting._test_report_alias"
    target = types.ModuleType(target_name)
    target.marker = object()
    imports: list[str] = []

    def fake_import_module(name: str) -> types.ModuleType:
        imports.append(name)
        return target

    monkeypatch.setattr(j2py.importlib, "import_module", fake_import_module)
    monkeypatch.delitem(sys.modules, public_name, raising=False)
    monkeypatch.delattr(j2py, "_test_report_alias", raising=False)
    alias = j2py._LazyModuleAlias(public_name, target_name)
    j2py._test_report_alias = alias

    assert alias._target() is target
    assert alias._target() is target
    assert alias.marker is target.marker
    assert alias.__doc__ is target.__doc__
    assert j2py._test_report_alias is target
    assert imports == [target_name]
    assert sys.modules[public_name] is target


def test_translate_domain_facades_expose_only_declared_public_names() -> None:
    for module_name in (
        "j2py.translate.classes",
        "j2py.translate.expr",
        "j2py.translate.overload",
        "j2py.translate.stmt",
        "j2py.translate.stream",
    ):
        module = importlib.import_module(module_name)
        public_names = set(module.__all__)
        assert public_names <= set(dir(module))
        for public_name in public_names:
            getattr(module, public_name)
        missing_name = "_not_public"
        try:
            getattr(module, missing_name)
        except AttributeError:
            pass
        else:
            raise AssertionError(f"{module_name} exposed an undeclared facade name")


def test_core_does_not_import_wire() -> None:
    offenders: list[str] = []
    for path in _python_files():
        module = _module_name(path)
        if _is_wire(module) or module == CONTRACT_MODULE:
            continue  # the consumer and the shared facade are not "core" here
        for target in sorted(_imported_j2py_targets(path)):
            if _is_wire(target):
                offenders.append(f"{module} -> {target}")
    assert not offenders, (
        "core modules must not import the j2py.wire consumer (arrow is consumer -> core):\n"
        + "\n".join(offenders)
    )


def test_wire_consumer_touches_core_only_through_contract() -> None:
    offenders: list[str] = []
    for path in _python_files():
        module = _module_name(path)
        if not _is_wire(module):
            continue
        for target in sorted(_imported_j2py_targets(path)):
            allowed = _is_wire(target) or target == CONTRACT_MODULE
            if not allowed:
                offenders.append(f"{module} -> {target}")
    assert not offenders, (
        "j2py.wire may import core only via "
        f"{CONTRACT_MODULE!r} (not Internal j2py.pipeline / j2py.translate.* surfaces):\n"
        + "\n".join(offenders)
    )


def test_core_does_not_import_framework_plugins() -> None:
    offenders: list[str] = []
    for path in _python_files():
        module = _module_name(path)
        if _is_plugin(module) or module == FRAMEWORK_SEAM_MODULE:
            continue  # plugins may import sibling plugin modules; they are not "core"
        for target in sorted(_imported_j2py_targets(path)):
            if _is_plugin(target):
                offenders.append(f"{module} -> {target}")
    assert not offenders, (
        "core must stay framework-neutral: nothing outside j2py.framework_plugins may "
        f"import a producer plugin except {FRAMEWORK_SEAM_MODULE}:\n" + "\n".join(offenders)
    )


def test_translate_imports_framework_plugins_only_through_seam() -> None:
    offenders: list[str] = []
    for path in sorted(TRANSLATE_ROOT.rglob("*.py")):
        module = _module_name(path)
        if module == FRAMEWORK_SEAM_MODULE:
            continue
        for target in sorted(_imported_j2py_targets(path)):
            if _is_plugin(target):
                offenders.append(f"{module} -> {target}")
    assert not offenders, (
        "j2py.translate modules must reach framework lowering only through "
        f"{FRAMEWORK_SEAM_MODULE}:\n" + "\n".join(offenders)
    )


def test_contract_facade_does_not_import_wire() -> None:
    # The facade is owned by core; it must not depend on the consumer it serves.
    facade = PKG_ROOT / "wiring_contract.py"
    assert facade.exists(), "expected j2py/wiring_contract.py facade to exist"
    offenders = sorted(t for t in _imported_j2py_targets(facade) if _is_wire(t))
    assert not offenders, f"wiring_contract facade must not import j2py.wire: {offenders}"

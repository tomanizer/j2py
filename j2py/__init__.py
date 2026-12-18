"""j2py — Java to Python source converter."""

from __future__ import annotations

import importlib
import sys
import types

__version__ = "0.10.0"


class _LazyModuleAlias(types.ModuleType):
    """Lazy compatibility submodule that forwards to a relocated implementation."""

    _CONTROL_ATTRS = {
        "_CONTROL_ATTRS",
        "_public_name",
        "_target_name",
        "_resolved_target",
        "_target",
        "__class__",
        "__dict__",
        "__getattribute__",
    }

    def __init__(self, public_name: str, target_name: str) -> None:
        super().__init__(public_name)
        self.__dict__["_public_name"] = public_name
        self.__dict__["_target_name"] = target_name
        self.__dict__["_resolved_target"] = None

    def _target(self) -> types.ModuleType:
        cached = self.__dict__.get("_resolved_target")
        if isinstance(cached, types.ModuleType):
            return cached

        public_name = self.__dict__["_public_name"]
        target_name = self.__dict__["_target_name"]
        target = importlib.import_module(target_name)
        parent_name, _, attr_name = public_name.rpartition(".")
        if parent_name:
            parent = sys.modules.get(parent_name)
            if parent is not None:
                setattr(parent, attr_name, target)
        self.__dict__.update(target.__dict__)
        self.__dict__["_public_name"] = public_name
        self.__dict__["_target_name"] = target_name
        self.__dict__["_resolved_target"] = target
        sys.modules[public_name] = target
        return target

    def __getattribute__(self, name: str) -> object:
        if name in type(self)._CONTROL_ATTRS:
            return super().__getattribute__(name)
        return getattr(self._target(), name)

    def __dir__(self) -> list[str]:
        return sorted(set(super().__dir__()) | set(dir(self._target())))


def _install_lazy_module_alias(public_name: str, target_name: str) -> None:
    sys.modules.setdefault(
        public_name,
        _LazyModuleAlias(public_name, target_name),
    )


# Backward-compatible public module aliases. The implementations live under
# ``j2py.reporting`` so the package root stays focused on core entry points.
_install_lazy_module_alias(f"{__name__}.report", "j2py.reporting.report")
_install_lazy_module_alias(f"{__name__}.sarif", "j2py.reporting.sarif")

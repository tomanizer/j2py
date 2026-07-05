"""Core-facing seam for framework lowering.

Framework-specific implementations live under :mod:`j2py.framework_plugins`.
The rule layer imports them only through this module so the core/plugin
boundary remains explicit and easy to audit.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from j2py.framework_plugins.annotations import (
    ClassAnnotationMapping as ClassAnnotationMapping,
)
from j2py.framework_plugins.annotations import (
    annotation_full_name as annotation_full_name,
)
from j2py.framework_plugins.annotations import (
    annotation_map_entry as annotation_map_entry,
)
from j2py.framework_plugins.annotations import (
    annotation_simple_name as annotation_simple_name,
)
from j2py.framework_plugins.annotations import (
    annotation_template_values as annotation_template_values,
)
from j2py.framework_plugins.annotations import (
    annotation_values as annotation_values,
)
from j2py.framework_plugins.annotations import (
    class_annotation_mapping as class_annotation_mapping,
)
from j2py.framework_plugins.annotations import (
    field_annotation_comment_lines as field_annotation_comment_lines,
)
from j2py.framework_plugins.annotations import (
    field_init_parameter as field_init_parameter,
)
from j2py.framework_plugins.annotations import (
    has_annotation as has_annotation,
)
from j2py.framework_plugins.annotations import (
    method_annotation_decorator_lines as method_annotation_decorator_lines,
)
from j2py.framework_plugins.annotations import (
    parameter_annotation_metadata as parameter_annotation_metadata,
)
from j2py.framework_plugins.annotations import (
    parse_annotation_int as parse_annotation_int,
)
from j2py.framework_plugins.annotations import (
    render_annotation_template as render_annotation_template,
)
from j2py.framework_plugins.annotations import (
    transactional_annotation_comment_lines as transactional_annotation_comment_lines,
)
from j2py.framework_plugins.bean_validation import (
    BeanValidationField as BeanValidationField,
)
from j2py.framework_plugins.bean_validation import (
    bean_validation_field as bean_validation_field,
)
from j2py.framework_plugins.bean_validation import (
    has_bean_validation as has_bean_validation,
)
from j2py.framework_plugins.bean_validation import (
    has_bean_validation_fields as has_bean_validation_fields,
)
from j2py.framework_plugins.bean_validation import (
    is_required_field as is_required_field,
)
from j2py.framework_plugins.bean_validation import (
    should_promote_to_pydantic_model as should_promote_to_pydantic_model,
)
from j2py.framework_plugins.dispatch import (
    resolve_class as resolve_class,
)
from j2py.framework_plugins.dispatch import (
    resolve_field as resolve_field,
)
from j2py.framework_plugins.dispatch import (
    resolve_method as resolve_method,
)
from j2py.framework_plugins.jdbc_calls import (
    translate_jdbc_template_method_invocation as translate_jdbc_template_method_invocation,
)
from j2py.framework_plugins.spring_model import (
    collect_pydantic_model_class_names as collect_pydantic_model_class_names,
)
from j2py.framework_plugins.spring_settings import (
    ValueField as ValueField,
)
from j2py.framework_plugins.spring_settings import (
    configuration_properties_env_prefix as configuration_properties_env_prefix,
)
from j2py.framework_plugins.spring_settings import (
    spring_value_comment_lines as spring_value_comment_lines,
)
from j2py.framework_plugins.spring_settings import (
    spring_value_field as spring_value_field,
)
from j2py.framework_plugins.sqlalchemy_model import (
    collect_sqlalchemy_entity_table_names as collect_sqlalchemy_entity_table_names,
)
from j2py.framework_plugins.sqlalchemy_model import (
    sqlalchemy_model_field_lines as sqlalchemy_model_field_lines,
)

if TYPE_CHECKING:
    from j2py.config.loader import TranslationConfig
    from j2py.framework_plugins.spring_repository import (
        SpringDataRepositoryInfo as SpringDataRepositoryInfo,
    )
    from j2py.parse.java_ast import JavaNode
    from j2py.translate.classes.environment import ClassTranslationEnvironment
    from j2py.translate.diagnostics import TranslationDiagnostics

__all__ = [
    "BeanValidationField",
    "ClassAnnotationMapping",
    "SpringDataRepositoryInfo",
    "ValueField",
    "annotation_full_name",
    "annotation_map_entry",
    "annotation_simple_name",
    "annotation_template_values",
    "annotation_values",
    "bean_validation_field",
    "class_annotation_mapping",
    "collect_pydantic_model_class_names",
    "collect_sqlalchemy_entity_table_names",
    "configuration_properties_env_prefix",
    "field_annotation_comment_lines",
    "field_init_parameter",
    "has_annotation",
    "has_bean_validation",
    "has_bean_validation_fields",
    "is_required_field",
    "method_annotation_decorator_lines",
    "parameter_annotation_metadata",
    "parse_annotation_int",
    "render_annotation_template",
    "resolve_class",
    "resolve_field",
    "resolve_method",
    "should_promote_to_pydantic_model",
    "spring_data_repository_info",
    "spring_value_comment_lines",
    "spring_value_field",
    "sqlalchemy_model_field_lines",
    "transactional_annotation_comment_lines",
    "translate_jdbc_template_method_invocation",
    "translate_spring_data_repository_interface",
]


def spring_data_repository_info(
    node: JavaNode,
    cfg: TranslationConfig,
) -> SpringDataRepositoryInfo | None:
    """Return Spring Data repository type facts via the lazy framework seam."""
    from j2py.framework_plugins.spring_repository import spring_data_repository_info as impl

    return impl(node, cfg)


def translate_spring_data_repository_interface(
    node: JavaNode,
    cfg: TranslationConfig,
    diagnostics: TranslationDiagnostics,
    *,
    env: ClassTranslationEnvironment,
) -> list[str] | None:
    """Lower a Spring Data repository interface via the lazy framework seam."""
    from j2py.framework_plugins.spring_repository import (
        translate_spring_data_repository_interface as impl,
    )

    return impl(node, cfg, diagnostics, env=env)


def __getattr__(name: str) -> Any:
    if name == "SpringDataRepositoryInfo":
        from j2py.framework_plugins.spring_repository import SpringDataRepositoryInfo

        globals()[name] = SpringDataRepositoryInfo
        return SpringDataRepositoryInfo
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

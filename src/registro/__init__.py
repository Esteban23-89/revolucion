"""Registro local inmutable de propuestas y evidencias con vistas deterministas."""

from __future__ import annotations

from .core import (
    FIELDS,
    HASH,
    IDENTIFIER,
    OPERATIONS,
    PlatformSupportError,
    Registro,
    check_platform_support,
    conflicts,
    digest,
    encode,
    project,
    queries,
    rebuild,
    validate,
)

__version__ = "0.1.0-beta.7"

__all__ = [
    "FIELDS",
    "HASH",
    "IDENTIFIER",
    "OPERATIONS",
    "PlatformSupportError",
    "Registro",
    "__version__",
    "check_platform_support",
    "conflicts",
    "digest",
    "encode",
    "project",
    "queries",
    "rebuild",
    "validate",
]

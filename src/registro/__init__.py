"""Registro local inmutable de propuestas y evidencias con vistas deterministas."""

from __future__ import annotations

from .core import (
    FIELDS,
    HASH,
    IDENTIFIER,
    OPERATIONS,
    Registro,
    conflicts,
    digest,
    encode,
    project,
    queries,
    rebuild,
    validate,
)

__version__ = "0.1.0-beta.2"

__all__ = [
    "FIELDS",
    "HASH",
    "IDENTIFIER",
    "OPERATIONS",
    "Registro",
    "__version__",
    "conflicts",
    "digest",
    "encode",
    "project",
    "queries",
    "rebuild",
    "validate",
]

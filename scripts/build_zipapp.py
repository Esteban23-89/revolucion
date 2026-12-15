#!/usr/bin/env python3
"""Construye un archivo zipapp (.pyz) autónomo usando solo biblioteca estándar."""

from __future__ import annotations

import argparse
from pathlib import Path
import zipapp


def _should_include(relative_path: Path) -> bool:
    if "__pycache__" in relative_path.parts:
        return False
    if relative_path.suffix in {".pyc", ".pyo"}:
        return False
    return True


def build_zipapp(
    source_dir: Path,
    output_path: Path,
    interpreter: str = "/usr/bin/env python3",
) -> Path:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    zipapp.create_archive(
        source=source_dir,
        target=output_path,
        interpreter=interpreter,
        main="registro.cli:entrypoint",
        filter=_should_include,
        compressed=True,
    )
    return output_path


def main(argv: list[str] | None = None) -> int:
    repo_root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source",
        type=Path,
        default=repo_root / "src",
        help="directorio fuente que contiene el paquete `registro`",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=repo_root / "dist" / "registro.pyz",
        help="ruta de destino para el paquete .pyz",
    )
    parser.add_argument(
        "--interpreter",
        default="/usr/bin/env python3",
        help="intérprete para la cabecera ejecutable del .pyz",
    )
    args = parser.parse_args(argv)
    if not (args.source / "registro" / "__init__.py").is_file():
        raise SystemExit(f"Error: no se encontró el paquete `registro` en {args.source}")
    out = build_zipapp(args.source, args.output, interpreter=args.interpreter)
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

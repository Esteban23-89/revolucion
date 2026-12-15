#!/usr/bin/env python3
"""Demostración ficticia reproducible del registro local de propuestas y evidencias.

Ejecuta un flujo completo (init, evidencia, proponer con conflicto e idempotencia,
leer, publicar y auditar) usando únicamente la biblioteca estándar de Python.
"""

from __future__ import annotations

import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
FIXTURES_PATH = Path(__file__).resolve().parent / "fixtures.json"


def build_cli_invocation(pyz_path: Path | None) -> tuple[list[str], dict[str, str]]:
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if pyz_path is not None:
        return [sys.executable, "-B", str(pyz_path)], env
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{SRC_DIR}{os.pathsep}{existing}" if existing else str(SRC_DIR)
    return [sys.executable, "-B", "-m", "registro"], env


def invoke(
    base_cmd: list[str],
    env: dict[str, str],
    root: Path,
    args: list[str],
    stdin_obj: dict[str, object] | None = None,
) -> tuple[int, str, str]:
    payload = json.dumps(stdin_obj, ensure_ascii=False) if stdin_obj is not None else None
    proc = subprocess.run(
        [*base_cmd, str(root), *args],
        input=payload,
        text=True,
        capture_output=True,
        timeout=5.0,
        check=False,
        env=env,
    )
    return proc.returncode, proc.stdout.strip(), proc.stderr.strip()


def run_demo(escenario: str, pyz_path: Path | None, destino: Path | None) -> int:
    fixtures = json.loads(FIXTURES_PATH.read_text(encoding="utf-8"))
    caso = fixtures[escenario]
    base_cmd, env = build_cli_invocation(pyz_path)

    with ExitStack() as stack:
        if destino is not None:
            work_dir = destino
            work_dir.mkdir(parents=True, exist_ok=True)
            root = work_dir / "registro"
            entradas = work_dir / "entradas"
        else:
            work_dir = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix=f"demo-{escenario}-")))
            root = work_dir / "registro"
            entradas = work_dir / "entradas"
        entradas.mkdir(parents=True, exist_ok=True)

        print(f"Escenario ficticio: {caso['titulo']} ({escenario})")
        print(f"Directorio de trabajo: {root}")

        rc, out, err = invoke(base_cmd, env, root, ["init", "exp-001"])
        if rc != 0:
            print(f"Error en init ({rc}): {err}", file=sys.stderr)
            return 1
        print(f"1. init -> {out}")

        evidencias = []
        for idx, texto in enumerate(caso["evidencias"], start=1):
            archivo = entradas / f"evidencia-{idx}.txt"
            archivo.write_text(texto, encoding="utf-8")
            rc, out, err = invoke(base_cmd, env, root, ["evidencia", str(archivo)])
            if rc != 0:
                print(f"Error en evidencia {idx} ({rc}): {err}", file=sys.stderr)
                return 1
            ref = json.loads(out)
            evidencias.append(ref)
            print(f"2.{idx}. evidencia -> {ref['ruta']} ({ref['sha256'][:12]}...)")

        prop_a = {
            "esquema": 1,
            "id": f"{escenario}-prop-a",
            "expediente": "exp-001",
            "intento": "ronda-1",
            "base": 0,
            "autor": "revisor-tecnico",
            "operacion": "cierre",
            "campos": {"nota": caso["notas"][0]},
            "evidencia": evidencias[0],
        }
        prop_b = {
            "esquema": 1,
            "id": f"{escenario}-prop-b",
            "expediente": "exp-001",
            "intento": "ronda-1",
            "base": 0,
            "autor": "auditoria-externa",
            "operacion": "bloqueo",
            "campos": {"nota": caso["notas"][1]},
            "evidencia": evidencias[1],
        }

        for label, prop in (("3.1. proponer (cierre)", prop_a), ("3.2. proponer (bloqueo concurrente)", prop_b)):
            rc, out, err = invoke(base_cmd, env, root, ["proponer"], stdin_obj=prop)
            if rc != 0:
                print(f"Error en {label} ({rc}): {err}", file=sys.stderr)
                return 1
            print(f"{label} -> {out}")

        rc, out, err = invoke(base_cmd, env, root, ["proponer"], stdin_obj=prop_a)
        if rc != 0:
            print(f"Error en repetición idempotente ({rc}): {err}", file=sys.stderr)
            return 1
        print(f"3.3. repetición idempotente -> {out}")

        rc, out, err = invoke(base_cmd, env, root, ["leer", "--desde", "0"])
        if rc != 0:
            print(f"Error en leer ({rc}): {err}", file=sys.stderr)
            return 1
        resumen_lectura = json.loads(out)
        print(
            "4. leer -> "
            f"revisión={resumen_lectura['revision']}, "
            f"aceptación={resumen_lectura['aceptacion']}, "
            f"conflictos={resumen_lectura['conflictos']}"
        )

        rc, out, err = invoke(base_cmd, env, root, ["publicar"])
        if rc != 0:
            print(f"Error en publicar ({rc}): {err}", file=sys.stderr)
            return 1
        print(f"5. publicar -> {out}")

        rc, out, err = invoke(base_cmd, env, root, ["auditar"])
        if rc != 0:
            print(f"Error en auditar ({rc}): {err}", file=sys.stderr)
            return 1
        print(f"6. auditar -> incidencias={json.loads(out)['incidencias']}")

        vistas = root / "vistas" / "actual"
        for nombre in ("estado.md", "conflictos.md"):
            print(f"\n--- {nombre} ---")
            print((vistas / nombre).read_text(encoding="utf-8").rstrip())

    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--escenario",
        choices=("obra", "pagos"),
        default="obra",
        help="escenario ficticio definido en examples/fixtures.json",
    )
    parser.add_argument(
        "--pyz",
        type=Path,
        default=None,
        help="ruta opcional a registro.pyz; por defecto usa `python3 -m registro`",
    )
    parser.add_argument(
        "--destino",
        type=Path,
        default=None,
        help="directorio opcional para conservar el resultado (debe no contener un registro previo)",
    )
    args = parser.parse_args(argv)
    return run_demo(args.escenario, args.pyz, args.destino)


if __name__ == "__main__":
    raise SystemExit(main())

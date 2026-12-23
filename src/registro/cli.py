"""Interfaz de línea de comandos para el registro local de propuestas y evidencias."""

from __future__ import annotations

import argparse
try:
    import fcntl
except ImportError:
    fcntl = None
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
from tempfile import NamedTemporaryFile

from . import __version__
from .core import MAX_EVIDENCE as MAX_EVIDENCE
from .core import (
    IDENTIFIER, Registro, check_platform_support, conflicts, fsync_dir, fsync_stream,
    open_regular_file, project, queries, read_evidence, rebuild,
)

MAX_EVENT = 4096
META_FILE = "registro.json"


def name(value):
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise argparse.ArgumentTypeError("usa un identificador de hasta 48 caracteres")
    return value


def bounded_read(stream, limit):
    data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"entrada superior a {limit} bytes")
    return data


def unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"campo JSON repetido: {key}")
        result[key] = value
    return result


def initialize(root, case):
    root.mkdir(mode=0o700)
    (root / "evidencia").mkdir()
    db = Registro(root)
    db.initialize()
    (root / f"{case}.md").write_text(f"# Expediente {case}\n", encoding="utf-8")
    (root / META_FILE).write_text(json.dumps({"esquema": 1, "expediente": case}), encoding="utf-8")
    return {"expediente": case, "revision": 0}


def open_registry(root):
    marker = root / META_FILE
    if root.is_symlink() or not marker.is_file() or marker.is_symlink():
        raise ValueError("directorio de registro sin inicializar")
    with marker.open("rb") as stream:
        meta = json.loads(bounded_read(stream, MAX_EVENT))
    if not isinstance(meta, dict) or type(meta.get("esquema")) is not int or meta["esquema"] != 1:
        raise ValueError("versión de registro desconocida")
    case = name(meta["expediente"])
    db = Registro(root)
    if db.path.is_symlink() or not db.path.is_file() or (root / "evidencia").is_symlink():
        raise ValueError("registro ausente o indirecto")
    return db, case


def evidence(db, source):
    invalid = "se requiere un archivo regular de evidencia"
    data = read_evidence(source, invalid=invalid, symlink=invalid)
    data.decode("utf-8")
    if not data:
        raise ValueError("evidencia vacía")
    fingerprint = sha256(data).hexdigest()
    filename = f"ev-{fingerprint[:40]}.md"
    path = db.root / "evidencia" / filename
    # Se publica completo y sincronizado antes de que alguien pueda referenciarlo.
    linked = False
    with NamedTemporaryFile(dir=path.parent) as temporary:
        temporary.write(data)
        fsync_stream(temporary)
        try:
            os.link(temporary.name, path)
            linked = True
        except FileExistsError:
            pass
    if linked:
        try:
            fsync_dir(path.parent)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
    if path.is_symlink():
        raise ValueError("evidencia indirecta")
    reference = {"ruta": filename, "sha256": fingerprint}
    db.evidence({"evidencia": reference})
    return reference


def audit_views(db, case, events):
    views = db.root / "vistas"
    if not views.exists() and not views.is_symlink():
        return []
    if views.is_symlink() or not views.is_dir():
        return ["directorio de vistas inválido"]
    current = views / "actual"
    if not current.exists() and not current.is_symlink():
        return ["vistas/actual ausente"]
    generation = current.resolve()
    if not current.is_symlink() or generation.parent != views.resolve():
        return ["puntero de vistas inválido"]
    issues = []
    try:
        with open_regular_file(
            generation / "novedades.md",
            invalid="vista publicada ausente o ilegible",
            symlink="vista indirecta: novedades",
        ) as fd, os.fdopen(fd, "rb", closefd=False) as file:
            header = file.readline(256).decode("utf-8")
        found = re.fullmatch(rf"# {case} · historial(?: desde revisión (\d+))? · revisión \d+\n", header)
        if not found:
            return ["cabecera de novedades inválida"]
        after = int(found[1] or 0)
        if after > len(events):
            return ["cursor de novedades fuera de la revisión válida"]
        for label, view, base in queries(after):
            expected = project(case, events, view, base).encode()
            target = generation / f"{label}.md"
            try:
                with open_regular_file(
                    target,
                    invalid="vista publicada ausente o ilegible",
                    symlink=f"vista indirecta: {label}",
                ) as fd, os.fdopen(fd, "rb", closefd=False) as file:
                    if file.read(len(expected) + 1) != expected:
                        issues.append(f"vista desactualizada o alterada: {label}")
            except ValueError as error:
                issues.append(str(error))
    except (OSError, UnicodeError):
        issues.append("vista publicada ausente o ilegible")
    except ValueError as error:
        issues.append(str(error))
    return issues


def run(args):
    check_platform_support()
    if args.action == "init":
        return initialize(args.root, args.case), 0
    db, case = open_registry(args.root)
    # Todos los comandos de la CLI comparten una instantánea estable mientras se
    # audita o publica. Los escritores externos a esta CLI quedan fuera de garantía.
    with (db.root / META_FILE).open("rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return execute(db, case, args)


def execute(db, case, args):
    if args.action == "evidencia":
        return evidence(db, args.file), 0
    if args.action == "proponer":
        event = json.loads(bounded_read(sys.stdin.buffer, MAX_EVENT), object_pairs_hook=unique_fields)
        if not isinstance(event, dict) or event.get("expediente") != case:
            raise ValueError("el expediente no corresponde a este registro")
        return {"revision": db.append(event)}, 0
    if args.action == "limpiar-vistas":
        return db.prune_views(args.mantener), 0

    events, issue, _ = db.read(case)
    revision = len(events)
    if args.desde < 0 or args.desde > revision:
        raise ValueError(f"cursor fuera del historial válido: 0–{revision}")
    _, issues = db.audit(case)
    if args.action == "auditar":
        issues.extend(audit_views(db, case, events))
    if issue and issue not in issues:
        issues.insert(0, issue)
    result = {"expediente": case, "revision": revision, "incidencias": issues,
              "aceptacion": "pendiente", "conflictos": conflicts(events)}
    if args.action == "leer":
        result["eventos"] = [{"revision": index, "evento": body, "sha256": digest}
                             for index, body, digest in events if index > args.desde]
    if args.action == "publicar" and not issues:
        generation = rebuild(db, case, db.root / "vistas", args.desde)
        result["vistas"] = str(generation)
    return result, 1 if issues else 0


def build_parser():
    parser = argparse.ArgumentParser(
        prog="registro",
        description=__doc__,
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("root", type=Path, help="directorio exclusivo del registro")
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("init", help="inicializa un directorio de registro").add_argument("case", type=name)
    actions.add_parser("evidencia", help="incorpora un archivo UTF-8 de evidencia").add_argument("file", type=Path)
    actions.add_parser("proponer", help="lee un evento JSON por stdin")
    actions.add_parser(
        "limpiar-vistas",
        help="elimina generaciones antiguas de vistas conservando el puntero y las recientes",
    ).add_argument("--mantener", type=int, default=2, metavar="N",
                   help="generaciones recientes a conservar (N >= 1, por defecto 2)")
    for action, help_text in (
        ("leer", "consulta eventos desde una revisión"),
        ("auditar", "verifica integridad de SQLite, evidencias y vistas"),
        ("publicar", "reconstruye y publica las vistas Markdown"),
    ):
        actions.add_parser(action, help=help_text).add_argument("--desde", type=int, default=0)
    return parser


def main(argv=None):
    parser = build_parser()
    try:
        result, code = run(parser.parse_args(argv))
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        return code
    except (ValueError, TypeError, KeyError, OSError, sqlite3.Error, argparse.ArgumentTypeError) as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 2


def entrypoint():
    raise SystemExit(main())


if __name__ == "__main__":
    entrypoint()

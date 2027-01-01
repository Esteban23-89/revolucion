"""Interfaz de línea de comandos para el registro local de propuestas y evidencias."""

from __future__ import annotations

import argparse
try:
    import fcntl
except ImportError:
    fcntl = None
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import sys
import time
from tempfile import NamedTemporaryFile

from . import __version__
from .core import MAX_EVIDENCE as MAX_EVIDENCE
from .core import (
    IDENTIFIER, Registro, check_platform_support, conflicts, fsync_dir, fsync_stream,
    open_regular_file, project, queries, read_evidence, rebuild, validate,
)

MAX_EVENT = 4096
META_FILE = "registro.json"
# Solo estos subcomandos no modifican el registro y pueden compartir el bloqueo.
SHARED_ACTIONS = frozenset({"leer", "auditar"})
LOCK_POLL = 0.02
# Margen de una vista anterior sobre la actual (p. ej. "sin registros" frente a un ID corto).
VIEW_SLACK = 64
EXIT_OUTDATED = 3


def name(value):
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise argparse.ArgumentTypeError("usa un identificador de hasta 48 caracteres")
    return value


def wait_seconds(value):
    try:
        seconds = float(value)
    except ValueError:
        seconds = -1.0
    if not math.isfinite(seconds) or seconds < 0:
        raise argparse.ArgumentTypeError("usa un número finito de segundos >= 0")
    return seconds


def acquire_lock(stream, shared, wait):
    """Toma el flock del registro; `wait=None` espera sin límite."""
    mode = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
    if wait is None:
        fcntl.flock(stream, mode)
        return
    deadline = time.monotonic() + wait
    while True:
        try:
            fcntl.flock(stream, mode | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ValueError(f"registro ocupado: bloqueo no obtenido en {wait:g} s") from None
            time.sleep(min(LOCK_POLL, remaining))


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


def read_view(path, label, limit):
    with open_regular_file(
        path,
        invalid="vista publicada ausente o ilegible",
        symlink=f"vista indirecta: {label}",
    ) as fd, os.fdopen(fd, "rb", closefd=False) as file:
        return file.read(limit)


def audit_views(db, case, events):
    """Clasifica las vistas publicadas y devuelve `(estado_vistas, incidencias)`.

    `desactualizadas` exige que las cuatro vistas coincidan byte a byte con la
    proyección de una misma revisión anterior; cualquier otra diferencia es
    `alteradas`.
    """
    views = db.root / "vistas"
    if not views.exists() and not views.is_symlink():
        return "sin_publicar", []
    if views.is_symlink() or not views.is_dir():
        return "alteradas", ["directorio de vistas inválido"]
    current = views / "actual"
    if not current.exists() and not current.is_symlink():
        return "alteradas", ["vistas/actual ausente"]
    generation = current.resolve()
    if not current.is_symlink() or generation.parent != views.resolve():
        return "alteradas", ["puntero de vistas inválido"]
    latest = len(events)
    issues = []
    different = []
    try:
        # `novedades` nunca supera al historial completo más el sufijo del título.
        news_limit = len(project(case, events, "historial").encode()) + VIEW_SLACK
        news = read_view(generation / "novedades.md", "novedades", news_limit)
        header, newline, _ = news[:256].partition(b"\n")
        found = newline and re.fullmatch(
            rf"# {case} · historial(?: desde revisión (\d+))? · revisión (\d+)",
            header.decode("utf-8"),
        )
        if not found:
            return "alteradas", ["cabecera de novedades inválida"]
        after, revision = int(found[1] or 0), int(found[2])
        if revision > latest:
            return "alteradas", [
                f"vista alterada o no verificable: revisión {revision} posterior al historial válido"
            ]
        if after > revision:
            return "alteradas", ["cursor de novedades fuera de la revisión válida"]
        published = events[:revision]
        for label, view, base in queries(after):
            expected = project(case, published, view, base).encode()
            newest = expected if revision == latest else project(case, events, view, base).encode()
            try:
                content = news if label == "novedades" else read_view(
                    generation / f"{label}.md", label, len(newest) + VIEW_SLACK)
            except ValueError as error:
                issues.append(str(error))
                continue
            if content != expected:
                issues.append(f"vista alterada: {label}")
            elif content != newest:
                different.append(label)
    except (OSError, UnicodeError):
        return "alteradas", issues + ["vista publicada ausente o ilegible"]
    except ValueError as error:
        return "alteradas", issues + [str(error)]
    if issues:
        return "alteradas", issues
    if revision < latest:
        return "desactualizadas", [
            f"vista desactualizada: {label} (generación de revisión {revision}, historial en {latest})"
            for label in different
        ]
    return "al_dia", []


def run(args):
    check_platform_support()
    if args.action == "init":
        return initialize(args.root, args.case), 0
    db, case = open_registry(args.root)
    # La entrada se consume y valida sin bloqueo: un emisor lento o erróneo no
    # debe retener a los demás comandos.
    event = read_proposal(case) if args.action == "proponer" else None
    # Lecturas compartidas y escrituras exclusivas dan una instantánea estable
    # mientras se audita o publica. Los escritores externos a esta CLI quedan
    # fuera de garantía.
    with (db.root / META_FILE).open("rb") as lock:
        acquire_lock(lock, args.action in SHARED_ACTIONS, args.espera)
        return execute(db, case, args, event)


def read_proposal(case):
    event = json.loads(bounded_read(sys.stdin.buffer, MAX_EVENT), object_pairs_hook=unique_fields)
    if not isinstance(event, dict) or event.get("expediente") != case:
        raise ValueError("el expediente no corresponde a este registro")
    validate(event)
    return event


def execute(db, case, args, event=None):
    if args.action == "evidencia":
        return evidence(db, args.file), 0
    if args.action == "proponer":
        return {"revision": db.append(event)}, 0
    if args.action == "limpiar-vistas":
        return db.prune_views(args.mantener), 0

    snapshot = db.read(case)
    events, issue, _ = snapshot
    revision = len(events)
    if args.desde < 0 or args.desde > revision:
        raise ValueError(f"cursor fuera del historial válido: 0–{revision}")
    _, issues = db.audit(case, snapshot=snapshot)
    if issue and issue not in issues:
        issues.insert(0, issue)
    result = {"expediente": case, "revision": revision, "incidencias": issues,
              "aceptacion": "pendiente", "conflictos": conflicts(events)}
    code = 1 if issues else 0
    if args.action == "auditar":
        state, view_issues = audit_views(db, case, events)
        result["estado_vistas"] = state
        # Solo las vistas atrasadas, sin ningún otro hallazgo, usan el código 3.
        if view_issues:
            code = EXIT_OUTDATED if state == "desactualizadas" and not issues else 1
        issues.extend(view_issues)
    if args.action == "leer":
        result["eventos"] = [{"revision": index, "evento": body, "sha256": digest}
                             for index, body, digest in events if index > args.desde]
    if args.action == "publicar" and not issues:
        generation = rebuild(db, case, db.root / "vistas", args.desde)
        result["vistas"] = str(generation)
    return result, code


def build_parser():
    parser = argparse.ArgumentParser(
        prog="registro",
        description=__doc__,
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("root", type=Path, help="directorio exclusivo del registro")
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("init", help="inicializa un directorio de registro").add_argument("case", type=name)
    locking = argparse.ArgumentParser(add_help=False)
    locking.add_argument("--espera", type=wait_seconds, default=None, metavar="SEGUNDOS",
                         help="tiempo máximo de espera del bloqueo (por defecto, sin límite)")

    def add_locked(action, help_text):
        return actions.add_parser(action, help=help_text, parents=[locking])

    add_locked("evidencia", "incorpora un archivo UTF-8 de evidencia").add_argument("file", type=Path)
    add_locked("proponer", "lee un evento JSON por stdin")
    add_locked(
        "limpiar-vistas",
        "elimina generaciones antiguas de vistas conservando el puntero y las recientes",
    ).add_argument("--mantener", type=int, default=2, metavar="N",
                   help="generaciones recientes a conservar (N >= 1, por defecto 2)")
    for action, help_text in (
        ("leer", "consulta eventos desde una revisión"),
        ("auditar", "verifica integridad de SQLite, evidencias y vistas"),
        ("publicar", "reconstruye y publica las vistas Markdown"),
    ):
        add_locked(action, help_text).add_argument("--desde", type=int, default=0)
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

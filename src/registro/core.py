"""Núcleo de registro inmutable de propuestas y evidencias para un equipo Linux."""

from __future__ import annotations

from contextlib import closing, contextmanager
import errno
from hashlib import sha256
from itertools import combinations
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
from tempfile import mkdtemp

MAX_EVIDENCE = 64 * 1024

IDENTIFIER = re.compile(r"[a-z][a-z0-9-]{0,47}")
HASH = re.compile(r"[0-9a-f]{64}")
OPERATIONS = {"pruebas", "dependencia", "cierre", "bloqueo"}
FIELDS = {"esquema", "id", "expediente", "intento", "base", "autor", "operacion", "campos", "evidencia"}

REQUIRED_OS_ATTRIBUTES = (
    ("link", "os.link (enlaces duros)"),
    ("symlink", "os.symlink (enlaces simbólicos)"),
    ("O_NOFOLLOW", "os.O_NOFOLLOW (apertura sin seguir symlinks)"),
    ("O_NONBLOCK", "os.O_NONBLOCK (apertura no bloqueante)"),
)


class PlatformSupportError(ValueError):
    """La plataforma o la biblioteca estándar carecen de primitivas POSIX requeridas."""


def check_platform_support():
    """Verifica de forma temprana los requisitos POSIX mínimos de la CLI."""
    missing = []
    try:
        import fcntl  # noqa: F401
    except ImportError:
        missing.append("módulo fcntl (bloqueo con fcntl.flock)")
    for attribute, description in REQUIRED_OS_ATTRIBUTES:
        if not hasattr(os, attribute):
            missing.append(description)
    if missing:
        raise PlatformSupportError(
            "plataforma o sistema de archivos no compatible: faltan "
            + ", ".join(missing)
            + ". Se requiere un entorno POSIX local (Linux) con estas primitivas."
        )


def encode(event):
    return json.dumps(event, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def fsync_stream(stream):
    """Vuelca el búfer y sincroniza el descriptor de un archivo abierto en disco."""
    stream.flush()
    os.fsync(stream.fileno())


def fsync_dir(directory):
    """Sincroniza metadatos de un directorio POSIX tras crear, enlazar o renombrar."""
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    fd = os.open(directory, flags)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_bytes_durable(path, data):
    """Escribe un archivo completo y lo sincroniza en disco antes de cerrarlo."""
    try:
        with path.open("wb") as stream:
            stream.write(data)
            fsync_stream(stream)
    except BaseException:
        path.unlink(missing_ok=True)
        raise


@contextmanager
def open_regular_file(path, *, invalid, symlink):
    # O_NONBLOCK permite inspeccionar un FIFO sin esperar a un escritor.
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as error:
        if error.errno == errno.ELOOP:
            raise ValueError(symlink) from error
        if error.errno in (errno.ENOENT, errno.ENOTDIR):
            raise ValueError(invalid) from error
        raise

    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError(invalid)
        yield fd
    finally:
        os.close(fd)


def read_evidence(path, *, invalid, symlink):
    with open_regular_file(path, invalid=invalid, symlink=symlink) as fd:
        too_large = f"entrada superior a {MAX_EVIDENCE} bytes"
        if os.fstat(fd).st_size > MAX_EVIDENCE:
            raise ValueError(too_large)

        # El archivo puede crecer después de fstat. Se lee como máximo un
        # byte extra para distinguir ese caso de un archivo en el límite.
        data = bytearray()
        while len(data) <= MAX_EVIDENCE:
            chunk = os.read(fd, MAX_EVIDENCE + 1 - len(data))
            if not chunk:
                return data
            data.extend(chunk)
        raise ValueError(too_large)


class Registro:
    def __init__(self, root):
        self.root = Path(root)
        self.path = self.root / "registro.sqlite3"

    def connect(self):
        db = sqlite3.connect(self.path, timeout=3)
        try:
            db.execute("PRAGMA synchronous=FULL")
        except BaseException:
            db.close()
            raise
        return db

    def initialize(self):
        with closing(self.connect()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS eventos (
                    id TEXT PRIMARY KEY, expediente TEXT NOT NULL, revision INTEGER NOT NULL,
                    cuerpo TEXT NOT NULL, huella TEXT NOT NULL,
                    UNIQUE(expediente, revision)
                );
                CREATE TRIGGER IF NOT EXISTS eventos_no_replace BEFORE INSERT ON eventos
                WHEN EXISTS (SELECT 1 FROM eventos WHERE id = NEW.id)
                  OR EXISTS (SELECT 1 FROM eventos
                             WHERE expediente = NEW.expediente AND revision = NEW.revision)
                BEGIN SELECT RAISE(ABORT, 'historial inmutable'); END;
                CREATE TRIGGER IF NOT EXISTS eventos_no_update BEFORE UPDATE ON eventos
                BEGIN SELECT RAISE(ABORT, 'historial inmutable'); END;
                CREATE TRIGGER IF NOT EXISTS eventos_no_delete BEFORE DELETE ON eventos
                BEGIN SELECT RAISE(ABORT, 'historial inmutable'); END;
            """)

    def evidence(self, event):
        reference = event["evidencia"]
        file = self.root / "evidencia" / reference["ruta"]
        data = read_evidence(
            file,
            invalid=f"enlace roto: {reference['ruta']}",
            symlink=f"symlink prohibido: {reference['ruta']}",
        )
        if sha256(data).hexdigest() != reference["sha256"]:
            raise ValueError(f"huella de evidencia incorrecta: {reference['ruta']}")

    def append(self, event):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            return self.insert(db, event)

    def insert(self, db, event):
        """Valida e inserta dentro de una transacción de escritura ya abierta."""
        validate(event)
        body = encode(event)
        previous = db.execute("SELECT revision, cuerpo FROM eventos WHERE id = ?", (event["id"],)).fetchone()
        if previous:
            if previous[1] != body:
                raise ValueError("ID repetido con contenido distinto")
            self.evidence(event)
            return previous[0]
        if not (self.root / f"{event['expediente']}.md").is_file():
            raise ValueError(f"tarjeta ausente: {event['expediente']}")
        self.evidence(event)
        latest = db.execute("SELECT max(revision) FROM eventos WHERE expediente = ?",
                            (event["expediente"],)).fetchone()[0] or 0
        if event["base"] > latest:
            raise ValueError(f"revisión base futura: última válida {latest}")
        db.execute("INSERT INTO eventos VALUES (?, ?, ?, ?, ?)",
                   (event["id"], event["expediente"], latest + 1, body, digest(body)))
        return latest + 1

    def read(self, case, revision=None):
        """Devuelve el prefijo válido, un diagnóstico y bytes lógicos de la consulta."""
        with closing(self.connect()) as db:
            rows = db.execute("""
                SELECT id, revision, cuerpo, huella FROM eventos
                WHERE expediente = ? AND (? IS NULL OR revision <= ?)
                ORDER BY revision
            """, (case, revision, revision)).fetchall()
        events = []
        transferred = sum(len(body.encode()) + len(event_id.encode()) + len(sha.encode()) + 8
                          for event_id, _, body, sha in rows)
        for event_id, index, body, fingerprint in rows:
            try:
                if index != len(events) + 1 or digest(body) != fingerprint:
                    raise ValueError("discontinuidad o huella de registro incorrecta")
                event = json.loads(body)
                validate(event)
                if event["id"] != event_id or event["expediente"] != case or event["base"] >= index:
                    raise ValueError("identidad o revisión base incongruente")
            except ValueError as error:
                return events, f"revisión {index}: {error}", transferred
            events.append((index, event, fingerprint))
        return events, None, transferred

    def prune_views(self, keep=2):
        """Elimina generaciones antiguas de vistas conservando el puntero y `keep` recientes."""
        if type(keep) is not int or keep < 1:
            raise ValueError("retención inválida: se requiere keep >= 1")
        directory = self.root / "vistas"
        try:
            mode = directory.lstat().st_mode
        except FileNotFoundError:
            return {"eliminadas": [], "conservadas": []}
        if not stat.S_ISDIR(mode):
            raise ValueError("directorio de vistas inválido")

        current = directory / "actual"
        try:
            current_mode = current.lstat().st_mode
        except FileNotFoundError:
            current_name = None
        else:
            if not stat.S_ISLNK(current_mode):
                raise ValueError("puntero de vistas inválido")
            target = os.readlink(current)
            if os.path.isabs(target) or "/" in target or target in {".", ".."}:
                raise ValueError("puntero de vistas inválido")
            if current.resolve().parent != directory.resolve():
                raise ValueError("puntero de vistas inválido")
            current_name = target

        # Solo se consideran directorios regulares con el prefijo de generación.
        # Enlaces simbólicos y archivos ajenos se ignoran sin seguirse.
        generations = []
        for entry in directory.iterdir():
            if not entry.name.startswith("revision-"):
                continue
            try:
                info = entry.lstat()
            except FileNotFoundError:
                continue
            if stat.S_ISDIR(info.st_mode):
                generations.append((info.st_mtime_ns, entry.name))
        generations.sort()

        protected = {name for _, name in generations[-keep:]}
        if current_name is not None:
            protected.add(current_name)
        removed = []
        for _, name in generations:
            if name in protected:
                continue
            path = directory / name
            try:
                path_mode = path.lstat().st_mode
            except FileNotFoundError:
                continue
            if not stat.S_ISDIR(path_mode):
                continue
            shutil.rmtree(path)
            removed.append(name)
        if removed:
            fsync_dir(directory)
        conserved = [name for _, name in generations if name in protected]
        return {"eliminadas": removed, "conservadas": conserved}

    def audit(self, case, views=None, after=0, snapshot=None):
        """`snapshot` reutiliza un resultado previo de `read` para no releer el historial."""
        events, corruption, _ = self.read(case) if snapshot is None else snapshot
        issues = []
        if corruption:
            issues.append(corruption)
        with closing(self.connect()) as db:
            triggers = {
                row[0]
                for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'eventos'"
                ).fetchall()
            }
        for trigger in ("eventos_no_update", "eventos_no_delete", "eventos_no_replace"):
            if trigger not in triggers:
                issues.append(f"falta trigger de inmutabilidad: {trigger}")
        if not (self.root / f"{case}.md").is_file():
            issues.append(f"tarjeta ausente: {case}")
        # Varios eventos pueden compartir evidencia: cada referencia se lee una vez.
        references = {(event["evidencia"]["ruta"], event["evidencia"]["sha256"]): event
                      for _, event, _ in events}
        for event in references.values():
            try:
                self.evidence(event)
            except ValueError as error:
                if str(error) not in issues:
                    issues.append(str(error))
        if views is not None:
            generation = (views / "actual").resolve()
            for name, view, base in queries(after):
                path = generation / f"{name}.md"
                if not path.is_file() or path.read_bytes() != project(case, events, view, base).encode():
                    issues.append(f"vista desactualizada o ausente: {name}")
        return len(events), issues


def digest(text):
    return sha256(text.encode()).hexdigest()


def validate(event):
    if not isinstance(event, dict) or type(event.get("esquema")) is not int or event["esquema"] != 1:
        raise ValueError("esquema no admitido")
    if event.keys() != FIELDS:
        raise ValueError("campos de evento inválidos")
    for key in ("id", "expediente", "intento", "autor"):
        if not isinstance(event[key], str) or not IDENTIFIER.fullmatch(event[key]):
            raise ValueError(f"identificador inválido: {key}")
    if type(event["base"]) is not int or event["base"] < 0:
        raise ValueError("base inválida")
    if not isinstance(event["operacion"], str) or event["operacion"] not in OPERATIONS:
        raise ValueError("operación no admitida")
    fields = event["campos"]
    if not isinstance(fields, dict) or fields.keys() != {"nota"} or not isinstance(fields["nota"], str):
        raise ValueError("campos de operación inválidos")
    if not 0 < len(fields["nota"]) <= 160 or any(c in fields["nota"] for c in "\r\n"):
        raise ValueError("nota inválida")
    evidence = event["evidencia"]
    if not isinstance(evidence, dict) or evidence.keys() != {"ruta", "sha256"}:
        raise ValueError("evidencia obligatoria")
    if (not isinstance(evidence["ruta"], str) or not re.fullmatch(r"[a-z0-9-]{1,48}\.md", evidence["ruta"])
            or not isinstance(evidence["sha256"], str) or not HASH.fullmatch(evidence["sha256"])):
        raise ValueError("referencia de evidencia inválida")


def conflicts(events):
    proposals = [(revision, event) for revision, event, _ in events
                 if event["operacion"] in {"cierre", "bloqueo"}]
    return [(left["id"], right["id"]) for (left_revision, left), (_, right) in combinations(proposals, 2)
            if left["intento"] == right["intento"] and left["operacion"] != right["operacion"]
            and left_revision > right["base"]]


def project(case, events, view, after=0):
    """Devuelve la misma proyección Markdown para un lector estructurado o manual."""
    revision = events[-1][0] if events else 0
    title = f"{view} desde revisión {after}" if view == "historial" and after else view
    lines = [f"# {case} · {title} · revisión {revision}", ""]
    if view == "estado":
        lines.append("Aceptación humana pendiente. Autoridad: revisión humana.")
        if conflicts(events):
            lines.append("Conflicto pendiente de revisión humana. Consultar la vista de conflictos.")
        for operation in ("pruebas", "dependencia"):
            ids = ", ".join(event["id"] for _, event, _ in events if event["operacion"] == operation)
            lines.append(f"- {operation}: {ids or 'sin registros'}")
    elif view == "historial":
        for index, event, fingerprint in events:
            if index > after:
                ref = event["evidencia"]
                lines.append(f"- r{index} {event['id']} · {event['intento']} · base {event['base']} · "
                             f"{event['autor']} · {event['operacion']} · {event['campos']['nota']} · "
                             f"[{ref['ruta']}](../../evidencia/{ref['ruta']}) · {ref['sha256']} · {fingerprint}")
    elif view == "conflictos":
        lines.extend(f"- {left} y {right}: propuestas concurrentes; requiere revisión humana."
                     for left, right in conflicts(events))
    else:
        raise ValueError("vista desconocida")
    return "\n".join(lines) + "\n"


def queries(after):
    return (("estado", "estado", 0), ("historial", "historial", 0),
            ("conflictos", "conflictos", 0), ("novedades", "historial", after))


def rebuild(registry, case, directory, after=0):
    # La reserva comparte el mismo escritor que los eventos. La generación queda
    # completa antes de publicar el puntero y ningún evento se confirma entretanto.
    with closing(registry.connect()) as lock, lock:
        lock.execute("BEGIN IMMEDIATE")
        events, issue, _ = registry.read(case)
        if issue:
            raise ValueError(issue)
        try:
            mode = directory.lstat().st_mode
        except FileNotFoundError:
            directory.mkdir()
            created_dir = True
        else:
            if not stat.S_ISDIR(mode):
                raise ValueError("directorio de vistas inválido")
            created_dir = False
        generation = None
        pending = None
        try:
            if created_dir:
                fsync_dir(directory.parent)
            generation = Path(mkdtemp(prefix="revision-", dir=directory))
            pending = directory / f"actual-{generation.name}"
            for name, view, base in queries(after):
                write_bytes_durable(
                    generation / f"{name}.md",
                    project(case, events, view, base).encode("utf-8"),
                )
            fsync_dir(generation)
            pending.symlink_to(generation.name, target_is_directory=True)
            pending.replace(directory / "actual")
        except BaseException:
            if pending is not None:
                pending.unlink(missing_ok=True)
            if generation is not None:
                shutil.rmtree(generation, ignore_errors=True)
            if created_dir:
                try:
                    directory.rmdir()
                except OSError:
                    pass
            raise
        fsync_dir(directory)
        return generation

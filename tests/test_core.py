"""Pruebas unitarias del núcleo (`registro.core`)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, redirect_stderr
import errno
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from threading import Barrier
import types
import unittest
from unittest import mock

SRC_DIR = Path(__file__).resolve().parent.parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from registro import cli, core
from registro.core import Registro, conflicts, digest, encode, project, rebuild, validate


def make_event(
    ev_id: str,
    *,
    case: str = "exp-001",
    intento: str = "ronda-1",
    base: int = 0,
    autor: str = "autor-a",
    operacion: str = "pruebas",
    nota: str = "nota valida",
    ruta: str = "ev-01.md",
    sha: str | None = None,
) -> dict[str, object]:
    return {
        "esquema": 1,
        "id": ev_id,
        "expediente": case,
        "intento": intento,
        "base": base,
        "autor": autor,
        "operacion": operacion,
        "campos": {"nota": nota},
        "evidencia": {"ruta": ruta, "sha256": sha or ("a" * 64)},
    }


def write_evidence(root: Path, filename: str, text: str) -> dict[str, str]:
    ev_dir = root / "evidencia"
    ev_dir.mkdir(parents=True, exist_ok=True)
    data = text.encode("utf-8")
    (ev_dir / filename).write_bytes(data)
    return {"ruta": filename, "sha256": sha256(data).hexdigest()}


class TestRegistroCore(unittest.TestCase):
    def test_validate_accepts_valid_and_rejects_malformed(self) -> None:
        valid = make_event("ev-1")
        validate(valid)

        bad_cases = [
            {**valid, "esquema": 2},
            {**valid, "esquema": True},
            {k: v for k, v in valid.items() if k != "autor"},
            {**valid, "extra": 1},
            {**valid, "id": "Mayuscula"},
            {**valid, "id": "a" * 49},
            {**valid, "base": -1},
            {**valid, "base": True},
            {**valid, "operacion": "aprobar"},
            {**valid, "campos": {"nota": ""}},
            {**valid, "campos": {"nota": "x" * 161}},
            {**valid, "campos": {"nota": "linea1\nlinea2"}},
            {**valid, "campos": {"nota": "ok", "otro": "no"}},
            {**valid, "evidencia": {"ruta": "../escape.md", "sha256": "a" * 64}},
            {**valid, "evidencia": {"ruta": "ev-01.txt", "sha256": "a" * 64}},
            {**valid, "evidencia": {"ruta": "ev-01.md", "sha256": "A" * 64}},
            {**valid, "evidencia": {"ruta": "ev-01.md", "sha256": "abc"}},
        ]
        for candidate in bad_cases:
            with self.subTest(candidate=candidate):
                with self.assertRaises(ValueError):
                    validate(candidate)

    def test_append_idempotency_conflicts_and_immutability(self) -> None:
        with tempfile.TemporaryDirectory(prefix="reg-core-") as tmpdir:
            root = Path(tmpdir)
            (root / "exp-001.md").write_text("# Expediente exp-001\n", encoding="utf-8")
            ev1 = write_evidence(root, "ev-01.md", "evidencia uno")
            ev2 = write_evidence(root, "ev-02.md", "evidencia dos")

            reg = Registro(root)
            reg.initialize()

            prop_a = make_event(
                "ev-a",
                base=0,
                operacion="cierre",
                nota="propuesta cierre",
                ruta=ev1["ruta"],
                sha=ev1["sha256"],
            )
            prop_b = make_event(
                "ev-b",
                base=0,
                autor="autor-b",
                operacion="bloqueo",
                nota="propuesta bloqueo concurrente",
                ruta=ev2["ruta"],
                sha=ev2["sha256"],
            )
            prop_c = make_event(
                "ev-c",
                base=2,
                autor="autor-c",
                operacion="cierre",
                nota="propuesta posterior con base actualizada",
                ruta=ev1["ruta"],
                sha=ev1["sha256"],
            )

            self.assertEqual(reg.append(prop_a), 1)
            # Repetición idéntica conserva revisión
            self.assertEqual(reg.append(prop_a), 1)
            # Mismo ID con contenido distinto falla
            mutated = {**prop_a, "campos": {"nota": "nota alterada"}}
            with self.assertRaisesRegex(ValueError, "ID repetido"):
                reg.append(mutated)

            self.assertEqual(reg.append(prop_b), 2)

            # Base futura rechazada
            future = make_event(
                "ev-future",
                base=5,
                ruta=ev1["ruta"],
                sha=ev1["sha256"],
            )
            with self.assertRaisesRegex(ValueError, "base futura"):
                reg.append(future)

            self.assertEqual(reg.append(prop_c), 3)

            events, corruption, transferred = reg.read("exp-001")
            self.assertIsNone(corruption)
            self.assertEqual(len(events), 3)
            self.assertGreater(transferred, 0)

            # Solo (ev-a, ev-b) son concurrentes; ev-c tiene base=2 >= revisión de ev-b
            self.assertEqual(conflicts(events), [("ev-a", "ev-b")])

            # Verificación de triggers de inmutabilidad en SQLite
            with closing(reg.connect()) as db, db:
                with self.assertRaises(sqlite3.Error) as upd_ctx:
                    db.execute("UPDATE eventos SET cuerpo = '{}' WHERE id = 'ev-a'")
                self.assertIn("historial inmutable", str(upd_ctx.exception))

                with self.assertRaises(sqlite3.Error) as del_ctx:
                    db.execute("DELETE FROM eventos WHERE id = 'ev-a'")
                self.assertIn("historial inmutable", str(del_ctx.exception))

    def test_rebuild_rejects_symlink_and_non_directory(self) -> None:
        with tempfile.TemporaryDirectory(prefix="reg-views-path-") as tmpdir:
            root = Path(tmpdir)
            reg = Registro(root)
            reg.initialize()
            views = root / "vistas"
            outside = root / "outside"
            outside.mkdir()
            views.symlink_to(outside, target_is_directory=True)

            with self.assertRaisesRegex(ValueError, "directorio de vistas inválido"):
                rebuild(reg, "exp-001", views)
            self.assertEqual(list(outside.iterdir()), [])

            views.unlink()
            views.write_bytes(b"original")
            with self.assertRaisesRegex(ValueError, "directorio de vistas inválido"):
                rebuild(reg, "exp-001", views)
            self.assertEqual(views.read_bytes(), b"original")

    def test_replace_rejected_and_legacy_trigger_reported(self) -> None:
        with tempfile.TemporaryDirectory(prefix="reg-replace-") as tmpdir:
            root = Path(tmpdir)
            (root / "exp-001.md").touch()
            reg = Registro(root)
            reg.initialize()
            event = {
                **make_event("ev-1"),
                "evidencia": write_evidence(root, "ev-01.md", "evidencia"),
            }
            self.assertEqual(reg.append(event), 1)
            with closing(reg.connect()) as db, db:
                for event_id, revision in (("ev-1", 2), ("ev-2", 1)):
                    with self.subTest(event_id=event_id, revision=revision):
                        with self.assertRaisesRegex(sqlite3.IntegrityError, "historial inmutable"):
                            db.execute(
                                "INSERT OR REPLACE INTO eventos VALUES (?, ?, ?, ?, ?)",
                                (event_id, "exp-001", revision, encode(event), digest(encode(event))),
                            )
            self.assertEqual(reg.read("exp-001")[:2], ([(1, event, digest(encode(event)))], None))
            self.assertEqual(reg.audit("exp-001"), (1, []))

            with closing(reg.connect()) as db, db:
                db.execute("DROP TRIGGER eventos_no_replace")
            expected = (1, ["falta trigger de inmutabilidad: eventos_no_replace"])
            self.assertEqual(reg.audit("exp-001"), expected)
            self.assertEqual(reg.audit("exp-001"), expected)

    def test_concurrent_identical_appends_are_idempotent(self) -> None:
        with tempfile.TemporaryDirectory(prefix="reg-concurrent-") as tmpdir:
            root = Path(tmpdir)
            (root / "exp-001.md").touch()
            reg = Registro(root)
            reg.initialize()
            event = {
                **make_event("ev-1"),
                "evidencia": write_evidence(root, "ev-01.md", "evidencia"),
            }
            ready = Barrier(2)

            def append():
                ready.wait(timeout=5)
                return Registro(root).append(event)

            with ThreadPoolExecutor(max_workers=2) as pool:
                requests = [pool.submit(append) for _ in range(2)]
                self.assertEqual([request.result(timeout=5) for request in requests], [1, 1])
            self.assertEqual(reg.read("exp-001")[:2], ([(1, event, digest(encode(event)))], None))

    def test_append_retries_after_writer_rollback(self) -> None:
        with tempfile.TemporaryDirectory(prefix="reg-rollback-") as tmpdir:
            root = Path(tmpdir)
            (root / "exp-001.md").touch()
            reg = Registro(root)
            reg.initialize()
            pending = {
                **make_event("ev-1"),
                "evidencia": write_evidence(root, "ev-01.md", "evidencia"),
            }
            request = {**pending, "id": "ev-2"}
            writer = Registro(root)
            with ThreadPoolExecutor(max_workers=1) as pool, closing(reg.connect()) as db:
                db.execute("BEGIN IMMEDIATE")
                self.assertEqual(reg.insert(db, pending), 1)
                with self.assertRaisesRegex(sqlite3.OperationalError, "database is locked"):
                    pool.submit(writer.append, request).result(timeout=5)
                db.rollback()
                self.assertEqual(pool.submit(writer.append, request).result(timeout=5), 1)
            self.assertEqual(reg.read("exp-001")[:2], ([(1, request, digest(encode(request)))], None))

    def test_rebuild_views_and_corruption_detection(self) -> None:
        with tempfile.TemporaryDirectory(prefix="reg-views-") as tmpdir:
            root = Path(tmpdir)
            (root / "exp-001.md").write_text("# Expediente exp-001\n", encoding="utf-8")
            ev1 = write_evidence(root, "ev-01.md", "evidencia inicial")

            reg = Registro(root)
            reg.initialize()
            ev = make_event("ev-1", ruta=ev1["ruta"], sha=ev1["sha256"])
            self.assertEqual(reg.append(ev), 1)

            events, issue, _ = reg.read("exp-001")
            self.assertIsNone(issue)
            self.assertEqual(events[0][2], digest(encode(ev)))

            estado_md = project("exp-001", events, "estado")
            self.assertIn("revisión humana", estado_md)
            with self.assertRaises(ValueError):
                project("exp-001", events, "vista-inexistente")

            views_dir = root / "vistas"
            gen = rebuild(reg, "exp-001", views_dir, after=0)
            actual = views_dir / "actual"
            self.assertTrue(actual.is_symlink())
            self.assertEqual(actual.resolve(), gen.resolve())

            count, issues = reg.audit("exp-001", views=views_dir, after=0)
            self.assertEqual(count, 1)
            self.assertEqual(issues, [])

            # Simula alteración externa de la huella en SQLite
            with closing(reg.connect()) as db, db:
                db.execute("DROP TRIGGER eventos_no_update")
                db.execute("UPDATE eventos SET huella = ? WHERE id = 'ev-1'", ("0" * 64,))

            prefix, corruption, _ = reg.read("exp-001")
            self.assertEqual(prefix, [])
            self.assertIsNotNone(corruption)

            with self.assertRaises(ValueError):
                rebuild(reg, "exp-001", views_dir, after=0)
            # La generación previa publicada permanece intacta
            self.assertEqual(actual.resolve(), gen.resolve())

    def test_evidence_rejects_symlink_and_audit_detects_missing_triggers(self) -> None:
        with tempfile.TemporaryDirectory(prefix="reg-integrity-") as tmpdir:
            root = Path(tmpdir)
            (root / "exp-001.md").write_text("# Expediente exp-001\n", encoding="utf-8")
            ev1 = write_evidence(root, "ev-01.md", "evidencia original")

            reg = Registro(root)
            reg.initialize()
            ev = make_event("ev-1", ruta=ev1["ruta"], sha=ev1["sha256"])
            self.assertEqual(reg.append(ev), 1)

            # Reemplaza archivo en evidencia/ por symlink a archivo externo con igual contenido
            external = root / "externo.md"
            external.write_text("evidencia original", encoding="utf-8")
            ev_path = root / "evidencia" / ev1["ruta"]
            ev_path.unlink()
            ev_path.symlink_to(external)

            with self.assertRaisesRegex(ValueError, "symlink prohibido"):
                reg.evidence(ev)
            _, issues = reg.audit("exp-001")
            self.assertTrue(any("symlink prohibido" in item for item in issues))

            # Restaura evidencia regular y elimina triggers de inmutabilidad
            ev_path.unlink()
            ev_path.write_text("evidencia original", encoding="utf-8")
            with closing(reg.connect()) as db, db:
                db.execute("DROP TRIGGER eventos_no_update")
                db.execute("DROP TRIGGER eventos_no_delete")

            _, issues_triggers = reg.audit("exp-001")
            self.assertIn("falta trigger de inmutabilidad: eventos_no_update", issues_triggers)
            self.assertIn("falta trigger de inmutabilidad: eventos_no_delete", issues_triggers)

    def test_evidence_accepts_exact_size_limit(self) -> None:
        with tempfile.TemporaryDirectory(prefix="reg-ev-limit-") as tmpdir:
            root = Path(tmpdir) / "registro"
            cli.initialize(root, "exp-001")
            reg = Registro(root)
            source = Path(tmpdir) / "entrada.md"
            source.write_bytes(b"x" * core.MAX_EVIDENCE)

            reference = cli.evidence(reg, source)
            event = make_event("ev-1", ruta=reference["ruta"], sha=reference["sha256"])
            self.assertEqual(reg.append(event), 1)
            self.assertEqual(reg.audit("exp-001"), (1, []))

    def test_evidence_rejects_symlink_and_fifo_in_both_readers(self) -> None:
        with tempfile.TemporaryDirectory(prefix="reg-ev-types-") as tmpdir:
            root = Path(tmpdir)
            reference = write_evidence(root, "ev-01.md", "evidencia original")
            path = root / "evidencia" / reference["ruta"]
            event = {"evidencia": reference}
            reg = Registro(root)
            external = root / "externo.md"
            path.replace(external)
            path.symlink_to(external)

            with self.assertRaisesRegex(ValueError, "symlink prohibido"):
                reg.evidence(event)
            with self.assertRaisesRegex(ValueError, "archivo regular"):
                cli.evidence(reg, path)

            path.unlink()
            os.mkfifo(path)
            with mock.patch("registro.core.os.read") as read:
                with self.assertRaisesRegex(ValueError, "enlace roto"):
                    reg.evidence(event)
                with self.assertRaisesRegex(ValueError, "archivo regular"):
                    cli.evidence(reg, path)
                read.assert_not_called()

    def test_evidence_rejects_oversize_and_bounds_read_if_size_changes(self) -> None:
        with tempfile.TemporaryDirectory(prefix="reg-ev-oversize-") as tmpdir:
            root = Path(tmpdir)
            reference = write_evidence(root, "ev-01.md", "evidencia original")
            path = root / "evidencia" / reference["ruta"]
            original_stat = path.stat()
            with path.open("r+b") as stream:
                stream.truncate(2 * core.MAX_EVIDENCE)
            reg = Registro(root)
            event = {"evidencia": reference}
            error = f"entrada superior a {core.MAX_EVIDENCE} bytes"

            for reader, args in ((reg.evidence, (event,)), (cli.evidence, (reg, path))):
                with self.subTest(reader=reader.__module__):
                    with mock.patch("registro.core.os.read") as read:
                        with self.assertRaisesRegex(ValueError, error):
                            reader(*args)
                        read.assert_not_called()
                    # Simula un tamaño observado antes de que crezca el archivo.
                    with (
                        mock.patch("registro.core.os.fstat", return_value=original_stat),
                        mock.patch("registro.core.os.read", wraps=os.read) as read,
                    ):
                        with self.assertRaisesRegex(ValueError, error):
                            reader(*args)
                        self.assertEqual(read.call_args_list[0].args[1], core.MAX_EVIDENCE + 1)
                        self.assertLessEqual(sum(call.args[1] for call in read.call_args_list),
                                             core.MAX_EVIDENCE + 1)

    def test_idempotent_retry_verifies_evidence_and_adds_no_rows(self) -> None:
        with tempfile.TemporaryDirectory(prefix="reg-retry-ev-") as tmpdir:
            root = Path(tmpdir)
            (root / "exp-001.md").write_text("# Expediente exp-001\n", encoding="utf-8")
            ev1 = write_evidence(root, "ev-01.md", "evidencia original")

            reg = Registro(root)
            reg.initialize()
            ev = make_event("ev-1", ruta=ev1["ruta"], sha=ev1["sha256"])
            self.assertEqual(reg.append(ev), 1)

            # Reintento con evidencia válida: conserva revisión y no añade filas
            self.assertEqual(reg.append(ev), 1)

            # Reintento con cuerpo distinto para el mismo ID: sigue fallando
            ev_diff = dict(ev)
            ev_diff["campos"] = {"nota": "otro"}
            with self.assertRaisesRegex(ValueError, "ID repetido con contenido distinto"):
                reg.append(ev_diff)

            # Reintento con evidencia alterada: debe fallar y no añadir filas
            ev_path = root / "evidencia" / ev1["ruta"]
            ev_path.write_text("evidencia alterada", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "huella de evidencia incorrecta"):
                reg.append(ev)

            # Reintento con evidencia ausente: debe fallar y no añadir filas
            ev_path.unlink()
            with self.assertRaisesRegex(ValueError, "enlace roto"):
                reg.append(ev)

            with closing(reg.connect()) as db:
                total = db.execute("SELECT COUNT(*) FROM eventos").fetchone()[0]
            self.assertEqual(total, 1)

    def test_fsync_called_for_evidence_and_rebuild(self) -> None:
        with tempfile.TemporaryDirectory(prefix="reg-fsync-") as tmpdir:
            root = Path(tmpdir) / "registro"
            cli.initialize(root, "exp-001")
            reg = Registro(root)

            src = Path(tmpdir) / "entrada.txt"
            src.write_text("evidencia durable", encoding="utf-8")

            events_log: list[str] = []
            real_fsync = os.fsync
            real_link = os.link
            real_fsync_dir = core.fsync_dir

            def traced_fsync(fd: int) -> None:
                events_log.append("fsync")
                real_fsync(fd)

            def traced_link(src_path: str | os.PathLike[str], dst_path: str | os.PathLike[str]) -> None:
                events_log.append("link")
                real_link(src_path, dst_path)

            def traced_fsync_dir(directory: Path) -> None:
                events_log.append(f"fsync_dir:{Path(directory).name}")
                real_fsync_dir(directory)

            with (
                mock.patch("registro.core.os.fsync", side_effect=traced_fsync),
                mock.patch("registro.cli.os.link", side_effect=traced_link),
                mock.patch("registro.cli.fsync_dir", side_effect=traced_fsync_dir),
            ):
                ref = cli.evidence(reg, src)

            self.assertIn("fsync", events_log)
            self.assertIn("link", events_log)
            self.assertIn("fsync_dir:evidencia", events_log)
            # El archivo temporal se sincroniza antes de os.link y el directorio después
            self.assertLess(events_log.index("fsync"), events_log.index("link"))
            self.assertLess(events_log.index("link"), events_log.index("fsync_dir:evidencia"))

            ev = make_event("ev-1", ruta=ref["ruta"], sha=ref["sha256"])
            self.assertEqual(reg.append(ev), 1)

            rebuild_log: list[str] = []
            real_replace = Path.replace

            def traced_rebuild_fsync(fd: int) -> None:
                rebuild_log.append("fsync")
                real_fsync(fd)

            def traced_rebuild_fsync_dir(directory: Path) -> None:
                rebuild_log.append(f"fsync_dir:{Path(directory).name}")
                real_fsync_dir(directory)

            def traced_replace(self_path: Path, target: Path) -> Path:
                rebuild_log.append("replace")
                return real_replace(self_path, target)

            views_dir = root / "vistas"
            with (
                mock.patch("registro.core.os.fsync", side_effect=traced_rebuild_fsync),
                mock.patch("registro.core.fsync_dir", side_effect=traced_rebuild_fsync_dir),
                mock.patch.object(Path, "replace", traced_replace),
            ):
                generation = rebuild(reg, "exp-001", views_dir, after=0)

            # 4 vistas + fsync_dir(root) al crear vistas/ + fsync_dir(generation) + fsync_dir(vistas)
            self.assertGreaterEqual(rebuild_log.count("fsync"), 4)
            self.assertIn(f"fsync_dir:{root.name}", rebuild_log)
            self.assertIn(f"fsync_dir:{generation.name}", rebuild_log)
            self.assertIn("fsync_dir:vistas", rebuild_log)
            self.assertLess(rebuild_log.index(f"fsync_dir:{generation.name}"), rebuild_log.index("replace"))
            self.assertLess(rebuild_log.index("replace"), rebuild_log.index("fsync_dir:vistas"))

    def test_enospc_during_evidence_leaves_no_partial_or_broken_link(self) -> None:
        with tempfile.TemporaryDirectory(prefix="reg-enospc-ev-") as tmpdir:
            root = Path(tmpdir) / "registro"
            cli.initialize(root, "exp-001")
            reg = Registro(root)

            src = Path(tmpdir) / "entrada.txt"
            src.write_text("evidencia sin espacio", encoding="utf-8")

            enospc = OSError(errno.ENOSPC, "No space left on device")
            with mock.patch("registro.core.os.fsync", side_effect=enospc):
                with self.assertRaises(OSError) as ctx:
                    cli.evidence(reg, src)
            self.assertEqual(ctx.exception.errno, errno.ENOSPC)

            # No deben quedar archivos parciales ni temporales en evidencia/
            self.assertEqual(list((root / "evidencia").iterdir()), [])
            count, issues = reg.audit("exp-001")
            self.assertEqual(count, 0)
            self.assertEqual(issues, [])

            # A través de cli.main devuelve código 2 ante ENOSPC con error JSON en stderr
            stderr_buf = io.StringIO()
            with mock.patch("registro.core.os.fsync", side_effect=enospc), redirect_stderr(stderr_buf):
                rc = cli.main([str(root), "evidencia", str(src)])
            self.assertEqual(rc, 2)
            err_payload = json.loads(stderr_buf.getvalue())
            self.assertIn("No space left on device", err_payload["error"])
            self.assertEqual(list((root / "evidencia").iterdir()), [])

    def test_enospc_during_rebuild_preserves_previous_views_and_cleans_staging(self) -> None:
        with tempfile.TemporaryDirectory(prefix="reg-enospc-pub-") as tmpdir:
            root = Path(tmpdir) / "registro"
            cli.initialize(root, "exp-001")
            reg = Registro(root)

            ev1 = write_evidence(root, "ev-01.md", "evidencia inicial")
            self.assertEqual(reg.append(make_event("ev-1", ruta=ev1["ruta"], sha=ev1["sha256"])), 1)

            views_dir = root / "vistas"
            gen1 = rebuild(reg, "exp-001", views_dir, after=0)
            actual = views_dir / "actual"
            snap1 = {p.name: p.read_bytes() for p in sorted(gen1.glob("*.md"))}

            self.assertEqual(reg.append(make_event("ev-2", base=1, ruta=ev1["ruta"], sha=ev1["sha256"])), 2)

            real_write = core.write_bytes_durable
            call_count = 0

            def fail_on_second_view(path: Path, data: bytes) -> None:
                nonlocal call_count
                call_count += 1
                if call_count == 2:
                    raise OSError(errno.ENOSPC, "No space left on device")
                real_write(path, data)

            with mock.patch("registro.core.write_bytes_durable", side_effect=fail_on_second_view):
                with self.assertRaises(OSError) as ctx:
                    rebuild(reg, "exp-001", views_dir, after=0)
            self.assertEqual(ctx.exception.errno, errno.ENOSPC)

            # vistas/actual conserva la generación previa intacta y sin basura de staging
            self.assertTrue(actual.is_symlink())
            self.assertEqual(actual.resolve(), gen1.resolve())
            self.assertEqual({p.name: p.read_bytes() for p in sorted(actual.resolve().glob("*.md"))}, snap1)
            entries = sorted(p.name for p in views_dir.iterdir())
            self.assertEqual(entries, sorted(["actual", gen1.name]))

    def test_first_rebuild_failure_removes_empty_views_dir_and_partial_writes(self) -> None:
        with tempfile.TemporaryDirectory(prefix="reg-first-enospc-") as tmpdir:
            root = Path(tmpdir) / "registro"
            cli.initialize(root, "exp-001")
            reg = Registro(root)

            target = Path(tmpdir) / "parcial.md"
            with mock.patch("registro.core.os.fsync", side_effect=OSError(errno.ENOSPC, "No space")):
                with self.assertRaises(OSError):
                    core.write_bytes_durable(target, b"parcial")
            self.assertFalse(target.exists())

            views_dir = root / "vistas"
            with mock.patch("registro.core.os.fsync", side_effect=OSError(errno.ENOSPC, "No space")):
                with self.assertRaises(OSError):
                    rebuild(reg, "exp-001", views_dir, after=0)
            self.assertFalse(views_dir.exists())
            self.assertEqual(cli.audit_views(reg, "exp-001", []), ("sin_publicar", []))

    def test_evidence_unlinks_if_dir_fsync_fails(self) -> None:
        with tempfile.TemporaryDirectory(prefix="reg-ev-dirfail-") as tmpdir:
            root = Path(tmpdir) / "registro"
            cli.initialize(root, "exp-001")
            reg = Registro(root)
            src = Path(tmpdir) / "entrada.txt"
            src.write_text("evidencia dir fail", encoding="utf-8")

            with mock.patch("registro.cli.fsync_dir", side_effect=OSError(errno.EINVAL, "Invalid")):
                with self.assertRaises(OSError):
                    cli.evidence(reg, src)
            self.assertEqual(list((root / "evidencia").iterdir()), [])
            ref = cli.evidence(reg, src)
            self.assertTrue((root / "evidencia" / ref["ruta"]).is_file())


    def test_connections_use_synchronous_full(self) -> None:
        with tempfile.TemporaryDirectory(prefix="reg-sync-") as tmpdir:
            reg = Registro(Path(tmpdir))
            reg.initialize()
            with closing(reg.connect()) as db:
                self.assertEqual(db.execute("PRAGMA synchronous").fetchone(), (2,))

    def test_cli_reads_history_views_and_shared_evidence_once(self) -> None:
        with tempfile.TemporaryDirectory(prefix="reg-single-read-") as tmpdir:
            root = Path(tmpdir) / "registro"
            cli.initialize(root, "exp-001")
            reg = Registro(root)
            ref = write_evidence(root, "ev-01.md", "contenido")
            for number in (1, 2):
                reg.append(make_event(f"ev-{number}", ruta=ref["ruta"], sha=ref["sha256"]))
            parser = cli.build_parser()
            # publicar relee una vez dentro de la transacción de escritura.
            for action, reads in (("publicar", 2), ("leer", 1), ("auditar", 1)):
                with (
                    mock.patch.object(Registro, "read", autospec=True, side_effect=Registro.read) as read,
                    mock.patch.object(Registro, "evidence", autospec=True, side_effect=Registro.evidence) as ev,
                    mock.patch("registro.cli.read_view", side_effect=cli.read_view) as view,
                ):
                    _, code = cli.execute(reg, "exp-001", parser.parse_args([str(root), action]))
                self.assertEqual(code, 0, action)
                self.assertEqual(read.call_count, reads, action)
                self.assertEqual(ev.call_count, 1, action)
                self.assertEqual(view.call_count, 4 if action == "auditar" else 0, action)

    def test_proponer_consumes_stdin_before_locking(self) -> None:
        with tempfile.TemporaryDirectory(prefix="reg-stdin-") as tmpdir:
            root = Path(tmpdir) / "registro"
            cli.initialize(root, "exp-001")
            ref = write_evidence(root, "ev-01.md", "contenido")
            payload = encode(make_event("ev-1", ruta=ref["ruta"], sha=ref["sha256"])).encode()

            def read_while_unlocked(limit: int) -> bytes:
                with (root / "registro.json").open("rb") as other:
                    cli.fcntl.flock(other, cli.fcntl.LOCK_EX | cli.fcntl.LOCK_NB)
                return payload

            stdin = types.SimpleNamespace(buffer=types.SimpleNamespace(read=read_while_unlocked))
            args = cli.build_parser().parse_args([str(root), "proponer"])
            with mock.patch("registro.cli.sys.stdin", stdin):
                self.assertEqual(cli.run(args), ({"revision": 1}, 0))

    def test_check_platform_support_passes_on_linux(self) -> None:
        self.assertIsNone(core.check_platform_support())

    def test_check_platform_support_reports_missing_fcntl(self) -> None:
        with mock.patch.dict(sys.modules, {"fcntl": None}):
            with self.assertRaisesRegex(core.PlatformSupportError, "fcntl"):
                core.check_platform_support()

    def test_check_platform_support_reports_missing_os_primitives(self) -> None:
        for attribute, label in (
            ("link", "os.link"),
            ("symlink", "os.symlink"),
            ("O_NOFOLLOW", "os.O_NOFOLLOW"),
            ("O_NONBLOCK", "os.O_NONBLOCK"),
        ):
            with self.subTest(attribute=attribute):
                fake_os = types.ModuleType("fake_os")
                fake_os.__dict__.update(os.__dict__)
                delattr(fake_os, attribute)
                with mock.patch("registro.core.os", fake_os):
                    with self.assertRaisesRegex(core.PlatformSupportError, label):
                        core.check_platform_support()

    def test_cli_reports_unsupported_platform_with_controlled_exit(self) -> None:
        with tempfile.TemporaryDirectory(prefix="reg-platform-") as tmpdir:
            root = Path(tmpdir) / "registro"
            stderr_buf = io.StringIO()
            with (
                mock.patch.dict(sys.modules, {"fcntl": None}),
                redirect_stderr(stderr_buf),
            ):
                rc = cli.main([str(root), "init", "exp-001"])
            self.assertEqual(rc, 2)
            payload = json.loads(stderr_buf.getvalue())
            self.assertIn("plataforma o sistema de archivos no compatible", payload["error"])
            self.assertIn("fcntl", payload["error"])
            self.assertFalse(root.exists())

    def test_prune_views_keeps_current_and_last_generations(self) -> None:
        with tempfile.TemporaryDirectory(prefix="reg-prune-keep-") as tmpdir:
            root = Path(tmpdir)
            reg = Registro(root)
            reg.initialize()
            views = root / "vistas"
            views.mkdir()
            names = [f"revision-000{i}" for i in range(1, 5)]
            for index, name in enumerate(names):
                generation = views / name
                generation.mkdir()
                (generation / "estado.md").write_text(name, encoding="utf-8")
                os.utime(generation, ns=(1_000_000_000 + index, 1_000_000_000 + index))
            (views / "actual").symlink_to(names[-1], target_is_directory=True)

            result = reg.prune_views(keep=2)

            self.assertEqual(result, {"eliminadas": names[:2], "conservadas": names[2:]})
            self.assertEqual(sorted(p.name for p in views.iterdir()),
                             sorted(["actual", *names[2:]]))
            self.assertTrue((views / "actual").is_symlink())
            self.assertEqual(os.readlink(views / "actual"), names[-1])
            self.assertEqual((views / names[2] / "estado.md").read_text(encoding="utf-8"), names[2])

            # El puntero actual nunca se borra aunque sea más antiguo que las últimas generaciones.
            (views / "actual").unlink()
            (views / "actual").symlink_to(names[2], target_is_directory=True)
            newer = views / "revision-0005"
            newer.mkdir()
            os.utime(newer, ns=(2_000_000_000, 2_000_000_000))
            self.assertEqual(
                reg.prune_views(keep=1),
                {"eliminadas": [names[3]], "conservadas": [names[2], "revision-0005"]},
            )
            self.assertTrue((views / names[2]).is_dir())
            self.assertFalse((views / names[3]).exists())
            self.assertTrue(newer.is_dir())
            self.assertEqual(os.readlink(views / "actual"), names[2])

    def test_prune_views_never_follows_symlinks_or_leaves_views(self) -> None:
        with tempfile.TemporaryDirectory(prefix="reg-prune-safe-") as tmpdir:
            root = Path(tmpdir)
            reg = Registro(root)
            reg.initialize()
            views = root / "vistas"
            views.mkdir()
            outside = root / "outside"
            outside.mkdir()
            (outside / "estado.md").write_text("fuera", encoding="utf-8")
            for index, name in enumerate(("revision-0001", "revision-0002")):
                generation = views / name
                generation.mkdir()
                os.utime(generation, ns=(1_000_000_000 + index, 1_000_000_000 + index))
            (views / "revision-0003").symlink_to(outside, target_is_directory=True)
            (views / "revision-archivo").write_text("no es generación", encoding="utf-8")
            (views / "actual").symlink_to("revision-0002", target_is_directory=True)

            self.assertEqual(reg.prune_views(keep=1),
                             {"eliminadas": ["revision-0001"], "conservadas": ["revision-0002"]})
            self.assertFalse((views / "revision-0001").exists())
            self.assertTrue((views / "revision-0003").is_symlink())
            self.assertTrue((views / "revision-archivo").is_file())
            self.assertEqual((outside / "estado.md").read_text(encoding="utf-8"), "fuera")

            # Puntero inválido o vistas/ no regular abortan sin borrar nada.
            (views / "actual").unlink()
            (views / "actual").write_text("no symlink", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "puntero de vistas inválido"):
                reg.prune_views(keep=1)
            self.assertTrue((views / "revision-0002").is_dir())

            (views / "actual").unlink()
            (views / "actual").symlink_to(outside, target_is_directory=True)
            with self.assertRaisesRegex(ValueError, "puntero de vistas inválido"):
                reg.prune_views(keep=1)
            self.assertEqual(list(outside.iterdir()), [outside / "estado.md"])

            other_root = root / "otro"
            other_root.mkdir()
            real = other_root / "real"
            real.mkdir()
            other_views = other_root / "vistas"
            other_views.symlink_to(real, target_is_directory=True)
            with self.assertRaisesRegex(ValueError, "directorio de vistas inválido"):
                Registro(other_root).prune_views(keep=1)
            self.assertEqual(list(real.iterdir()), [])
            other_views.unlink()
            other_views.write_text("archivo", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "directorio de vistas inválido"):
                Registro(other_root).prune_views(keep=1)
            self.assertEqual(other_views.read_text(encoding="utf-8"), "archivo")

    def test_prune_views_rejects_keep_below_one(self) -> None:
        with tempfile.TemporaryDirectory(prefix="reg-prune-keep-invalid-") as tmpdir:
            root = Path(tmpdir)
            reg = Registro(root)
            reg.initialize()
            views = root / "vistas"
            views.mkdir()
            generation = views / "revision-0001"
            generation.mkdir()
            for keep in (0, -1, True, 1.5):
                with self.subTest(keep=keep):
                    with self.assertRaisesRegex(ValueError, "keep >= 1"):
                        reg.prune_views(keep=keep)
                    self.assertTrue(generation.is_dir())

    def test_prune_views_is_noop_without_views_directory(self) -> None:
        with tempfile.TemporaryDirectory(prefix="reg-prune-absent-") as tmpdir:
            root = Path(tmpdir)
            reg = Registro(root)
            reg.initialize()
            self.assertFalse((root / "vistas").exists())
            self.assertEqual(reg.prune_views(keep=2), {"eliminadas": [], "conservadas": []})
            self.assertFalse((root / "vistas").exists())


if __name__ == "__main__":
    unittest.main()

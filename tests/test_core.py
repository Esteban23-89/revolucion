"""Pruebas unitarias del núcleo (`registro.core`)."""

from __future__ import annotations

from contextlib import closing
from hashlib import sha256
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

SRC_DIR = Path(__file__).resolve().parent.parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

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


if __name__ == "__main__":
    unittest.main()

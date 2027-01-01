"""Pruebas reproducibles de extremo a extremo para la CLI y el paquete zipapp.

Diseñadas para ejecutarse offline dentro de presupuestos acotados (tmpfs 16 MiB,
<= 15 s por corrida, salida compacta < 64 KiB) usando solo biblioteca estándar.
"""

from __future__ import annotations

import concurrent.futures
import fcntl
import hashlib
import json
import os
from pathlib import Path
import select
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.parse

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
FIXTURES_PATH = REPO_ROOT / "examples" / "fixtures.json"
BUILD_SCRIPT = REPO_ROOT / "scripts" / "build_zipapp.py"
SUBPROCESS_TIMEOUT_S = 3.0


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def parse_json_safe(raw: str) -> dict[str, object] | None:
    text = raw.strip()
    if not text:
        return None
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else {"valor": obj}
    except json.JSONDecodeError:
        return None


def base_cli_env() -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{SRC_DIR}{os.pathsep}{existing}" if existing else str(SRC_DIR)
    return env


def default_cli_cmd() -> list[str]:
    pyz = os.environ.get("REGISTRO_CLI_PYZ")
    if pyz:
        return [sys.executable, "-B", pyz]
    return [sys.executable, "-B", "-m", "registro"]


def run_cli(
    root: Path | None,
    args: list[str],
    *,
    stdin_obj: dict[str, object] | None = None,
    stdin_raw: str | None = None,
    cmd_prefix: list[str] | None = None,
) -> tuple[int, dict[str, object] | None, dict[str, object] | None, str, str]:
    prefix = cmd_prefix if cmd_prefix is not None else default_cli_cmd()
    cmd = [*prefix, *([str(root)] if root is not None else []), *args]
    if stdin_raw is not None:
        payload = stdin_raw
    elif stdin_obj is not None:
        payload = json.dumps(stdin_obj, ensure_ascii=False)
    else:
        payload = None
    proc = subprocess.run(
        cmd,
        input=payload,
        text=True,
        capture_output=True,
        timeout=SUBPROCESS_TIMEOUT_S,
        check=False,
        env=base_cli_env(),
    )
    return (
        proc.returncode,
        parse_json_safe(proc.stdout),
        parse_json_safe(proc.stderr),
        proc.stdout,
        proc.stderr,
    )


def snapshot_views(root: Path) -> tuple[bool, str | None, dict[str, bytes]]:
    actual = root / "vistas" / "actual"
    if not actual.is_symlink():
        return False, None, {}
    target_rel = os.readlink(actual)
    resolved = actual.resolve()
    if not resolved.is_dir():
        return False, target_rel, {}
    files = {p.name: p.read_bytes() for p in sorted(resolved.glob("*.md"))}
    return True, target_rel, files


def build_proposal(
    ev_id: str,
    base: int,
    autor: str,
    operacion: str,
    nota: str,
    evidencia: dict[str, str],
    *,
    expediente: str = "exp-001",
) -> dict[str, object]:
    return {
        "esquema": 1,
        "id": ev_id,
        "expediente": expediente,
        "intento": "ronda",
        "base": base,
        "autor": autor,
        "operacion": operacion,
        "campos": {"nota": nota},
        "evidencia": {"ruta": evidencia["ruta"], "sha256": evidencia["sha256"]},
    }


class TestRegistroCLI(unittest.TestCase):
    def test_version_flag(self) -> None:
        rc, _, _, stdout, _ = run_cli(None, ["--version"])
        self.assertEqual(rc, 0)
        self.assertIn("0.1.0-beta.7", stdout)

    def _prepare(self, tmpdir: str) -> tuple[Path, dict[str, str]]:
        root = Path(tmpdir) / "registro"
        self.assertEqual(run_cli(root, ["init", "exp-001"])[0], 0)
        source = Path(tmpdir) / "ev.txt"
        source.write_text("evidencia", encoding="utf-8")
        rc, reference, _, _, _ = run_cli(root, ["evidencia", str(source)])
        self.assertEqual(rc, 0)
        assert reference is not None
        return root, {"ruta": str(reference["ruta"]), "sha256": str(reference["sha256"])}

    def test_lock_modes_and_bounded_wait(self) -> None:
        with tempfile.TemporaryDirectory(prefix="reg-lock-") as tmpdir:
            root, ev = self._prepare(tmpdir)
            event = build_proposal("ev-1", 0, "autor-a", "pruebas", "nota", ev)
            with (root / "registro.json").open("rb") as lock:
                fcntl.flock(lock, fcntl.LOCK_SH)
                for command in ("leer", "auditar"):
                    self.assertEqual(run_cli(root, [command, "--espera", "0"])[0], 0, command)
                for command in ("proponer", "publicar", "limpiar-vistas"):
                    rc, _, error, _, _ = run_cli(root, [command, "--espera", "0.1"], stdin_obj=event)
                    self.assertEqual(rc, 2, command)
                    assert error is not None
                    self.assertIn("registro ocupado", str(error["error"]))

                fcntl.flock(lock, fcntl.LOCK_EX)
                for command in ("leer", "auditar"):
                    self.assertEqual(run_cli(root, [command, "--espera", "0"])[0], 2, command)
                # La entrada inválida se rechaza sin esperar al bloqueo ocupado.
                for raw in ("no es json", "{}", json.dumps({**event, "operacion": "aprobar"})):
                    rc, _, error, _, _ = run_cli(root, ["proponer"], stdin_raw=raw)
                    self.assertEqual(rc, 2, raw)
                    assert error is not None
                    self.assertNotIn("registro ocupado", str(error["error"]))

            self.assertEqual(run_cli(root, ["proponer", "--espera", "0"], stdin_obj=event)[0], 0)
            for bad in ("-1", "nan", "inf", "x"):
                self.assertEqual(run_cli(root, ["leer", "--espera", bad])[0], 2, bad)

    def test_audit_distinguishes_outdated_from_altered_views(self) -> None:
        with tempfile.TemporaryDirectory(prefix="reg-views-state-") as tmpdir:
            root, ev = self._prepare(tmpdir)

            def audit() -> tuple[int, str, list[str]]:
                rc, result, _, _, _ = run_cli(root, ["auditar"])
                assert result is not None
                return rc, str(result["estado_vistas"]), list(result["incidencias"])

            def propose(number: int) -> None:
                event = build_proposal(f"e{number}", number - 1, "a", "pruebas", "nota", ev)
                self.assertEqual(run_cli(root, ["proponer"], stdin_obj=event)[0], 0)

            def view(name: str) -> Path:
                return (root / "vistas" / "actual").resolve() / f"{name}.md"

            self.assertEqual(audit(), (0, "sin_publicar", []))
            # Generación vacía: "sin registros" es más largo que el ID posterior.
            self.assertEqual(run_cli(root, ["publicar"])[0], 0)
            empty_estado = view("estado").read_bytes()
            propose(1)
            self.assertEqual(audit()[:2], (3, "desactualizadas"))
            self.assertEqual(run_cli(root, ["publicar", "--desde", "1"])[0], 0)
            self.assertEqual(audit(), (0, "al_dia", []))
            propose(2)
            rc, state, issues = audit()
            self.assertEqual((rc, state, len(issues)), (3, "desactualizadas", 4))
            self.assertTrue(all(i.startswith("vista desactualizada: ") for i in issues))

            # Atrasada y además manipulada: prevalece "alteradas".
            view("estado").write_bytes(view("estado").read_bytes() + b"manipulado\n")
            self.assertEqual(audit(), (1, "alteradas", ["vista alterada: estado"]))
            view("estado").unlink()
            self.assertEqual(audit()[:2], (1, "alteradas"))

            # Una sola vista de otra generación también es alteración.
            self.assertEqual(run_cli(root, ["publicar"])[0], 0)
            view("estado").write_bytes(empty_estado)
            self.assertEqual(audit(), (1, "alteradas", ["vista alterada: estado"]))

            view("novedades").write_text("# exp-001 · historial · revisión 99\n", encoding="utf-8")
            self.assertEqual(audit()[:2], (1, "alteradas"))

            # Vistas atrasadas junto a evidencia dañada no rebajan el código 1.
            self.assertEqual(run_cli(root, ["publicar"])[0], 0)
            propose(3)
            (root / "evidencia" / ev["ruta"]).write_text("corrupta", encoding="utf-8")
            self.assertEqual(audit()[:2], (1, "desactualizadas"))

    def test_audit_reports_fifo_views_without_holding_lock(self) -> None:
        with tempfile.TemporaryDirectory(prefix="reg-fifo-views-") as tmpdir:
            root = Path(tmpdir) / "registro"
            self.assertEqual(run_cli(root, ["init", "exp-001"])[0], 0)
            for label in ("novedades", "estado"):
                with self.subTest(label=label):
                    self.assertEqual(run_cli(root, ["publicar"])[0], 0)
                    view = root / "vistas" / "actual" / f"{label}.md"
                    view.unlink()
                    os.mkfifo(view)
                    rc, result, _, _, _ = run_cli(root, ["auditar"])
                    self.assertEqual(rc, 1)
                    self.assertIn("vista publicada ausente o ilegible", result["incidencias"])
                    self.assertEqual(run_cli(root, ["leer"])[0], 0)

    def test_limpiar_vistas_keeps_current_and_recent_generations(self) -> None:
        with tempfile.TemporaryDirectory(prefix="reg-prune-cli-") as tmpdir:
            root = Path(tmpdir) / "registro"
            self.assertEqual(run_cli(root, ["init", "exp-001"])[0], 0)
            views = root / "vistas"
            # Sin vistas/ todavía, limpiar-vistas no falla.
            rc_none, out_none, _, _, _ = run_cli(root, ["limpiar-vistas"])
            self.assertEqual(rc_none, 0)
            self.assertEqual(out_none, {"conservadas": [], "eliminadas": []})

            names = [f"revision-000{i}" for i in range(1, 4)]
            for index, name in enumerate(names):
                self.assertEqual(run_cli(root, ["publicar"])[0], 0)
                published = os.readlink(views / "actual")
                (views / published).rename(views / name)
                (views / "actual").unlink()
                (views / "actual").symlink_to(name, target_is_directory=True)
                os.utime(views / name, ns=(1_000_000_000 + index, 1_000_000_000 + index))
            self.assertEqual(os.readlink(views / "actual"), names[-1])

            rc, result, _, _, _ = run_cli(root, ["limpiar-vistas", "--mantener", "1"])
            self.assertEqual(rc, 0)
            self.assertEqual(result, {"conservadas": [names[-1]], "eliminadas": names[:-1]})
            self.assertTrue((views / names[-1]).is_dir())
            self.assertFalse((views / names[0]).exists())
            self.assertFalse((views / names[1]).exists())
            self.assertEqual(os.readlink(views / "actual"), names[-1])
            self.assertEqual(run_cli(root, ["auditar"])[0], 0)

            rc_bad, _, err_bad, _, _ = run_cli(root, ["limpiar-vistas", "--mantener", "0"])
            self.assertEqual(rc_bad, 2)
            self.assertIsNotNone(err_bad)

    def test_scenarios_obra_and_pagos_full_lifecycle(self) -> None:
        fixtures_all = json.loads(FIXTURES_PATH.read_text(encoding="utf-8"))
        for escenario in ("obra", "pagos"):
            with self.subTest(escenario=escenario):
                self._run_scenario(escenario, fixtures_all[escenario])

    def _run_scenario(self, escenario: str, fx: dict[str, object]) -> None:
        evidencias_txt = list(fx["evidencias"])
        notas_txt = list(fx["notas"])

        with tempfile.TemporaryDirectory(prefix=f"e2e-{escenario}-") as tmpdir:
            base_dir = Path(tmpdir)
            root = base_dir / "registro"
            src_ev_dir = base_dir / "entradas"
            src_ev_dir.mkdir(parents=True, exist_ok=True)

            # 1. Init
            rc, out_init, _, _, _ = run_cli(root, ["init", "exp-001"])
            self.assertEqual(rc, 0)
            self.assertEqual(out_init, {"expediente": "exp-001", "revision": 0})

            # 2. Evidencias y verificación independiente de SHA-256
            ev_order = [1, 0] if escenario == "pagos" else [0, 1]
            ev_records: dict[int, dict[str, str]] = {}
            for idx in ev_order:
                content = str(evidencias_txt[idx]).encode("utf-8")
                expected_hash = sha256_bytes(content)
                in_file = src_ev_dir / f"ev-{escenario}-{idx + 1}.txt"
                in_file.write_bytes(content)
                erc, eout, _, _, _ = run_cli(root, ["evidencia", str(in_file)])
                self.assertEqual(erc, 0)
                self.assertIsNotNone(eout)
                assert eout is not None
                self.assertEqual(eout["sha256"], expected_hash)
                copied = root / "evidencia" / str(eout["ruta"])
                self.assertTrue(copied.is_file())
                self.assertEqual(sha256_bytes(copied.read_bytes()), expected_hash)
                ev_records[idx] = {"ruta": str(eout["ruta"]), "sha256": str(eout["sha256"])}

            self.assertNotEqual(ev_records[0]["sha256"], ev_records[1]["sha256"])

            # 3. Dos propuestas concurrentes incompatibles (2 escritores)
            id_a = f"{escenario}-ev-a"
            id_b = f"{escenario}-ev-b"
            prop_a = build_proposal(id_a, 0, "agente-a", "cierre", str(notas_txt[0]), ev_records[0])
            prop_b = build_proposal(id_b, 0, "agente-b", "bloqueo", str(notas_txt[1]), ev_records[1])
            barrier = threading.Barrier(2)

            def submit(payload: dict[str, object]) -> tuple[int, dict[str, object] | None]:
                barrier.wait(timeout=2.0)
                r_code, r_out, _, _, _ = run_cli(root, ["proponer"], stdin_obj=payload)
                return r_code, r_out

            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                fa = pool.submit(submit, prop_a)
                fb = pool.submit(submit, prop_b)
                rca, outa = fa.result(timeout=SUBPROCESS_TIMEOUT_S + 2.0)
                rcb, outb = fb.result(timeout=SUBPROCESS_TIMEOUT_S + 2.0)

            self.assertEqual(rca, 0)
            self.assertEqual(rcb, 0)
            self.assertIsNotNone(outa)
            self.assertIsNotNone(outb)
            assert outa is not None and outb is not None
            self.assertEqual({outa["revision"], outb["revision"]}, {1, 2})

            rc_leer, leer0, _, _, _ = run_cli(root, ["leer", "--desde", "0"])
            self.assertEqual(rc_leer, 0)
            self.assertIsNotNone(leer0)
            assert leer0 is not None
            self.assertEqual(len(leer0["eventos"]), 2)
            self.assertEqual(leer0["aceptacion"], "pendiente")
            conflictos = leer0["conflictos"]
            self.assertTrue(any(set(pair) == {id_a, id_b} for pair in conflictos))

            # 4. Repetición idempotente y rechazo de mutación bajo mismo ID
            rc_idem, idem_out, _, _, _ = run_cli(root, ["proponer"], stdin_obj=prop_a)
            self.assertEqual(rc_idem, 0)
            self.assertEqual(idem_out, outa)

            prop_a_mut = build_proposal(
                id_a, 0, "agente-a", "cierre", f"{notas_txt[0]} [alterado]", ev_records[0]
            )
            rc_mut, _, err_mut, _, _ = run_cli(root, ["proponer"], stdin_obj=prop_a_mut)
            self.assertEqual(rc_mut, 2)
            self.assertIsNotNone(err_mut)

            _, leer_post, _, _, _ = run_cli(root, ["leer", "--desde", "0"])
            assert leer_post is not None
            self.assertEqual(len(leer_post["eventos"]), 2)

            # 5. Consultas delta y cursores inválidos
            for desde, expected_len in ((0, 2), (1, 1), (2, 0)):
                rc_d, out_d, _, _, _ = run_cli(root, ["leer", "--desde", str(desde)])
                self.assertEqual(rc_d, 0)
                assert out_d is not None
                self.assertEqual(len(out_d["eventos"]), expected_len)

            for bad_cursor in ("-1", "3"):
                rc_bad, _, err_bad, _, _ = run_cli(root, ["leer", "--desde", bad_cursor])
                self.assertEqual(rc_bad, 2)
                self.assertIsNotNone(err_bad)

            # 6. Eventos adicionales en pagos con base válida
            expected_ids = [id_a, id_b]
            expected_cursor = 2
            if escenario == "pagos":
                id_c = "pagos-ev-c"
                id_d = "pagos-ev-d"
                prop_c = build_proposal(id_c, 2, "agente-c", "pruebas", str(notas_txt[0]), ev_records[1])
                prop_d = build_proposal(id_d, 3, "agente-d", "dependencia", str(notas_txt[1]), ev_records[0])
                rcc, outc, _, _, _ = run_cli(root, ["proponer"], stdin_obj=prop_c)
                rcd, outd, _, _, _ = run_cli(root, ["proponer"], stdin_obj=prop_d)
                self.assertEqual(rcc, 0)
                self.assertEqual(rcd, 0)
                assert outc is not None and outd is not None
                self.assertEqual(outc["revision"], 3)
                self.assertEqual(outd["revision"], 4)
                expected_ids.extend([id_c, id_d])
                expected_cursor = 4

            # 7. Publicación inicial (4 vistas Markdown)
            rc_pub, out_pub, _, _, _ = run_cli(root, ["publicar"])
            self.assertEqual(rc_pub, 0)
            self.assertIsNotNone(out_pub)
            is_sym, target_inicial, snap_inicial = snapshot_views(root)
            self.assertTrue(is_sym)
            self.assertEqual(
                set(snap_inicial.keys()),
                {"estado.md", "historial.md", "conflictos.md", "novedades.md"},
            )

            # 8. Evidencia dañada y faltante preservan publicación previa
            ev_file = root / "evidencia" / ev_records[0]["ruta"]
            backup_bytes = ev_file.read_bytes()

            ev_file.write_bytes(backup_bytes + b"\ncorrupto")
            rc_aud_dmg, out_aud_dmg, _, _, _ = run_cli(root, ["auditar"])
            self.assertEqual(rc_aud_dmg, 1)
            assert out_aud_dmg is not None
            self.assertTrue(out_aud_dmg["incidencias"])

            rc_pub_dmg, _, _, _, _ = run_cli(root, ["publicar"])
            self.assertEqual(rc_pub_dmg, 1)
            _, target_dmg, snap_dmg = snapshot_views(root)
            self.assertEqual(target_dmg, target_inicial)
            self.assertEqual(snap_dmg, snap_inicial)

            ev_file.unlink()
            rc_aud_miss, out_aud_miss, _, _, _ = run_cli(root, ["auditar"])
            self.assertEqual(rc_aud_miss, 1)
            assert out_aud_miss is not None
            self.assertTrue(out_aud_miss["incidencias"])
            _, target_miss, snap_miss = snapshot_views(root)
            self.assertEqual(target_miss, target_inicial)
            self.assertEqual(snap_miss, snap_inicial)

            # 9. Restauración y reconstrucción determinista byte a byte
            ev_file.write_bytes(backup_bytes)
            rc_aud_rest, out_aud_rest, _, _, _ = run_cli(root, ["auditar"])
            self.assertEqual(rc_aud_rest, 0)
            assert out_aud_rest is not None
            self.assertEqual(out_aud_rest["incidencias"], [])

            rc_pub_rest, _, _, _, _ = run_cli(root, ["publicar"])
            self.assertEqual(rc_pub_rest, 0)
            is_sym_rest, _, snap_rest = snapshot_views(root)
            self.assertTrue(is_sym_rest)
            self.assertEqual(snap_rest, snap_inicial)

            combined_md = "\n".join(b.decode("utf-8") for b in snap_rest.values())
            for eid in expected_ids:
                self.assertIn(eid, combined_md)
            first_line = snap_rest["novedades.md"].splitlines()[0].decode("utf-8")
            self.assertEqual(first_line, f"# exp-001 · historial · revisión {expected_cursor}")

            # 10. Integridad SQLite en modo solo lectura
            db_path = root / "registro.sqlite3"
            uri = f"file:{urllib.parse.quote(str(db_path))}?mode=ro"
            conn = sqlite3.connect(uri, uri=True, timeout=2.0)
            try:
                row = conn.execute("PRAGMA integrity_check;").fetchone()
                self.assertEqual(row, ("ok",))
            finally:
                conn.close()

    def test_input_validation_symlinks_and_view_tampering(self) -> None:
        with tempfile.TemporaryDirectory(prefix="e2e-edge-") as tmpdir:
            base = Path(tmpdir)
            root = base / "registro"
            inputs = base / "inputs"
            inputs.mkdir()

            # Directorio sin inicializar
            rc, _, err, _, _ = run_cli(root, ["leer"])
            self.assertEqual(rc, 2)
            self.assertIsNotNone(err)

            # Init y doble init rechazado
            self.assertEqual(run_cli(root, ["init", "exp-002"])[0], 0)
            self.assertEqual(run_cli(root, ["init", "exp-002"])[0], 2)

            # Evidencias inválidas: vacía, no UTF-8, > 64 KiB, symlink
            empty_file = inputs / "vacia.txt"
            empty_file.write_bytes(b"")
            self.assertEqual(run_cli(root, ["evidencia", str(empty_file)])[0], 2)

            bad_utf8 = inputs / "binario.txt"
            bad_utf8.write_bytes(b"\xff\xfe\x00")
            self.assertEqual(run_cli(root, ["evidencia", str(bad_utf8)])[0], 2)

            too_big = inputs / "grande.txt"
            too_big.write_bytes(b"a" * (64 * 1024 + 1))
            self.assertEqual(run_cli(root, ["evidencia", str(too_big)])[0], 2)

            good_ev = inputs / "buena.txt"
            good_ev.write_text("evidencia valida", encoding="utf-8")
            link_ev = inputs / "enlace.txt"
            link_ev.symlink_to(good_ev)
            self.assertEqual(run_cli(root, ["evidencia", str(link_ev)])[0], 2)

            rc_ev, ev_ref, _, _, _ = run_cli(root, ["evidencia", str(good_ev)])
            self.assertEqual(rc_ev, 0)
            assert ev_ref is not None
            ev_dict = {"ruta": str(ev_ref["ruta"]), "sha256": str(ev_ref["sha256"])}

            # Entradas inválidas en proponer: clave duplicada, tamaño excesivo, expediente ajeno
            rc_dup, _, _, _, _ = run_cli(root, ["proponer"], stdin_raw='{"esquema":1,"esquema":1}')
            self.assertEqual(rc_dup, 2)

            rc_over, _, _, _, _ = run_cli(root, ["proponer"], stdin_raw=" " * 4097)
            self.assertEqual(rc_over, 2)

            wrong_case = build_proposal(
                "ev-ajeno", 0, "autor-a", "pruebas", "nota", ev_dict, expediente="otro-exp"
            )
            rc_wrong, _, _, _, _ = run_cli(root, ["proponer"], stdin_obj=wrong_case)
            self.assertEqual(rc_wrong, 2)

            # Alteración y desactualización de vistas detectadas por auditar
            ev1 = build_proposal(
                "ev-1", 0, "autor-a", "pruebas", "primera nota", ev_dict, expediente="exp-002"
            )
            self.assertEqual(run_cli(root, ["proponer"], stdin_obj=ev1)[0], 0)
            self.assertEqual(run_cli(root, ["publicar"])[0], 0)
            self.assertEqual(run_cli(root, ["auditar"])[0], 0)

            estado_path = (root / "vistas" / "actual").resolve() / "estado.md"
            estado_path.write_text("# alterado\n", encoding="utf-8")
            rc_tamper, out_tamper, _, _, _ = run_cli(root, ["auditar"])
            self.assertEqual(rc_tamper, 1)
            assert out_tamper is not None
            self.assertTrue(any("estado" in str(i) for i in out_tamper["incidencias"]))

            self.assertEqual(run_cli(root, ["publicar"])[0], 0)
            self.assertEqual(run_cli(root, ["auditar"])[0], 0)

            ev2 = build_proposal(
                "ev-2", 1, "autor-a", "dependencia", "segunda nota", ev_dict, expediente="exp-002"
            )
            self.assertEqual(run_cli(root, ["proponer"], stdin_obj=ev2)[0], 0)
            # Vista ahora desactualizada respecto a revisión 2
            self.assertEqual(run_cli(root, ["auditar"])[0], 3)
            self.assertEqual(run_cli(root, ["publicar"])[0], 0)
            self.assertEqual(run_cli(root, ["auditar"])[0], 0)

            # Si se borra vistas/actual existiendo vistas/, auditar debe reportar incidencia
            (root / "vistas" / "actual").unlink()
            rc_no_actual, out_no_actual, _, _, _ = run_cli(root, ["auditar"])
            self.assertEqual(rc_no_actual, 1)
            assert out_no_actual is not None
            self.assertIn("vistas/actual ausente", out_no_actual["incidencias"])
            self.assertEqual(run_cli(root, ["publicar"])[0], 0)
            self.assertEqual(run_cli(root, ["auditar"])[0], 0)

    def test_zipapp_build_and_exit_codes(self) -> None:
        with tempfile.TemporaryDirectory(prefix="e2e-zipapp-") as tmpdir:
            base = Path(tmpdir)
            pyz_path = base / "registro.pyz"
            build_proc = subprocess.run(
                [sys.executable, "-B", str(BUILD_SCRIPT), "--output", str(pyz_path)],
                text=True,
                capture_output=True,
                timeout=SUBPROCESS_TIMEOUT_S,
                check=False,
                env=base_cli_env(),
            )
            self.assertEqual(build_proc.returncode, 0, build_proc.stderr)
            self.assertTrue(pyz_path.is_file())
            self.assertLess(pyz_path.stat().st_size, 256 * 1024)

            pyz_cmd = [sys.executable, "-B", str(pyz_path)]
            rc_v, _, _, out_v, _ = run_cli(None, ["--version"], cmd_prefix=pyz_cmd)
            self.assertEqual(rc_v, 0)
            self.assertIn("0.1.0-beta.7", out_v)

            root = base / "reg-pyz"
            ev_in = base / "ev.txt"
            ev_in.write_text("evidencia zipapp", encoding="utf-8")

            self.assertEqual(run_cli(root, ["init", "exp-pyz"], cmd_prefix=pyz_cmd)[0], 0)
            rc_ev, ev_ref, _, _, _ = run_cli(root, ["evidencia", str(ev_in)], cmd_prefix=pyz_cmd)
            self.assertEqual(rc_ev, 0)
            assert ev_ref is not None
            prop = build_proposal(
                "ev-pyz-1",
                0,
                "autor-z",
                "pruebas",
                "verificacion zipapp",
                {"ruta": str(ev_ref["ruta"]), "sha256": str(ev_ref["sha256"])},
                expediente="exp-pyz",
            )
            self.assertEqual(run_cli(root, ["proponer"], stdin_obj=prop, cmd_prefix=pyz_cmd)[0], 0)
            self.assertEqual(run_cli(root, ["publicar"], cmd_prefix=pyz_cmd)[0], 0)
            self.assertEqual(run_cli(root, ["auditar"], cmd_prefix=pyz_cmd)[0], 0)

            # Código de salida 1 ante corrupción de evidencia
            (root / "evidencia" / str(ev_ref["ruta"])).write_text("corrupto", encoding="utf-8")
            self.assertEqual(run_cli(root, ["auditar"], cmd_prefix=pyz_cmd)[0], 1)

            # Código de salida 2 ante error de entrada
            self.assertEqual(run_cli(root, ["leer", "--desde", "-1"], cmd_prefix=pyz_cmd)[0], 2)

    def _run_and_sigkill(self, script: str, extra_args: list[str]) -> int:
        proc = subprocess.Popen(
            [sys.executable, "-B", "-c", script, *extra_args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=base_cli_env(),
        )
        try:
            assert proc.stdout is not None
            readable, _, _ = select.select([proc.stdout], [], [], SUBPROCESS_TIMEOUT_S)
            if not readable:
                proc.kill()
                proc.wait(timeout=SUBPROCESS_TIMEOUT_S)
                err = proc.stderr.read() if proc.stderr else ""
                self.fail(f"subproceso expiró antes del punto de corte; stderr={err}")
            ready = proc.stdout.readline()
            if ready.strip() != "READY":
                if proc.poll() is None:
                    proc.kill()
                proc.wait(timeout=SUBPROCESS_TIMEOUT_S)
                err = proc.stderr.read() if proc.stderr else ""
                self.fail(f"subproceso no alcanzó el punto de corte ({ready!r}); stderr={err}")
            proc.kill()
            return proc.wait(timeout=SUBPROCESS_TIMEOUT_S)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=SUBPROCESS_TIMEOUT_S)
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                if stream is not None:
                    stream.close()

    def test_sigkill_during_evidence_append_and_publish_preserves_integrity(self) -> None:
        with tempfile.TemporaryDirectory(prefix="e2e-sigkill-") as tmpdir:
            base = Path(tmpdir)
            root = base / "registro"
            inputs = base / "inputs"
            inputs.mkdir()

            self.assertEqual(run_cli(root, ["init", "exp-kill"])[0], 0)

            ev1_in = inputs / "ev1.txt"
            ev1_in.write_text("evidencia base integra", encoding="utf-8")
            rc_ev1, ev1_ref, _, _, _ = run_cli(root, ["evidencia", str(ev1_in)])
            self.assertEqual(rc_ev1, 0)
            assert ev1_ref is not None
            ev1_dict = {"ruta": str(ev1_ref["ruta"]), "sha256": str(ev1_ref["sha256"])}

            prop1 = build_proposal(
                "ev-kill-1", 0, "autor-a", "pruebas", "revision inicial", ev1_dict, expediente="exp-kill"
            )
            self.assertEqual(run_cli(root, ["proponer"], stdin_obj=prop1)[0], 0)
            self.assertEqual(run_cli(root, ["publicar"])[0], 0)
            self.assertEqual(run_cli(root, ["auditar"])[0], 0)
            is_sym_1, target_1, snap_1 = snapshot_views(root)
            self.assertTrue(is_sym_1)

            # 1. SIGKILL durante ingesta de evidencia justo antes de os.link
            ev2_in = inputs / "ev2.txt"
            ev2_bytes = b"evidencia interrumpida antes de link"
            ev2_in.write_bytes(ev2_bytes)
            ev2_final = root / "evidencia" / f"ev-{sha256_bytes(ev2_bytes)[:40]}.md"

            ev_script = (
                "import os, sys\n"
                "from pathlib import Path\n"
                "from registro import cli\n"
                "from registro.core import Registro\n"
                "def pause_link(src, dst):\n"
                "    print('READY', flush=True)\n"
                "    sys.stdin.readline()\n"
                "cli.os.link = pause_link\n"
                "cli.evidence(Registro(Path(sys.argv[1])), Path(sys.argv[2]))\n"
            )
            rc_kill_ev = self._run_and_sigkill(ev_script, [str(root), str(ev2_in)])
            self.assertEqual(rc_kill_ev, -signal.SIGKILL)
            self.assertFalse(ev2_final.exists())
            rc_aud_1, out_aud_1, _, _, _ = run_cli(root, ["auditar"])
            self.assertEqual(rc_aud_1, 0)
            assert out_aud_1 is not None
            self.assertEqual(out_aud_1["incidencias"], [])

            # 2. SIGKILL durante proponer tras INSERT pero antes de COMMIT en SQLite
            prop2 = build_proposal(
                "ev-kill-2", 1, "autor-b", "dependencia", "transaccion sin commit", ev1_dict, expediente="exp-kill"
            )
            append_script = (
                "import json, sys\n"
                "from contextlib import closing\n"
                "from pathlib import Path\n"
                "from registro.core import Registro\n"
                "reg = Registro(Path(sys.argv[1]))\n"
                "event = json.loads(sys.argv[2])\n"
                "with closing(reg.connect()) as db:\n"
                "    db.execute('BEGIN IMMEDIATE')\n"
                "    reg.insert(db, event)\n"
                "    print('READY', flush=True)\n"
                "    sys.stdin.readline()\n"
                "    db.commit()\n"
            )
            rc_kill_app = self._run_and_sigkill(append_script, [str(root), json.dumps(prop2)])
            self.assertEqual(rc_kill_app, -signal.SIGKILL)

            rc_leer, out_leer, _, _, _ = run_cli(root, ["leer", "--desde", "0"])
            self.assertEqual(rc_leer, 0)
            assert out_leer is not None
            self.assertEqual(out_leer["revision"], 1)
            self.assertEqual(len(out_leer["eventos"]), 1)

            rc_aud_2, out_aud_2, _, _, _ = run_cli(root, ["auditar"])
            self.assertEqual(rc_aud_2, 0)
            assert out_aud_2 is not None
            self.assertEqual(out_aud_2["incidencias"], [])

            db_uri = f"file:{urllib.parse.quote(str(root / 'registro.sqlite3'))}?mode=ro"
            conn = sqlite3.connect(db_uri, uri=True, timeout=2.0)
            try:
                self.assertEqual(conn.execute("PRAGMA integrity_check;").fetchone(), ("ok",))
            finally:
                conn.close()

            # 3. SIGKILL durante publicar justo antes de Path.replace sobre vistas/actual
            self.assertEqual(run_cli(root, ["proponer"], stdin_obj=prop2)[0], 0)
            publish_script = (
                "import sys\n"
                "from pathlib import Path\n"
                "from registro.core import Registro, rebuild\n"
                "def pause_replace(self, target):\n"
                "    print('READY', flush=True)\n"
                "    sys.stdin.readline()\n"
                "Path.replace = pause_replace\n"
                "reg = Registro(Path(sys.argv[1]))\n"
                "rebuild(reg, 'exp-kill', Path(sys.argv[1]) / 'vistas', after=0)\n"
            )
            rc_kill_pub = self._run_and_sigkill(publish_script, [str(root)])
            self.assertEqual(rc_kill_pub, -signal.SIGKILL)

            # vistas/actual sigue apuntando a la generación 1 sin enlace roto ni corrupción
            is_sym_after, target_after, snap_after = snapshot_views(root)
            self.assertTrue(is_sym_after)
            self.assertEqual(target_after, target_1)
            self.assertEqual(snap_after, snap_1)

            # auditar detecta correctamente que la vista está desactualizada respecto a rev 2
            rc_aud_3, out_aud_3, _, _, _ = run_cli(root, ["auditar"])
            self.assertEqual(rc_aud_3, 3)
            assert out_aud_3 is not None
            self.assertEqual(out_aud_3["revision"], 2)
            self.assertTrue(any("vista desactualizada" in str(i) for i in out_aud_3["incidencias"]))

            # Un nuevo publicar completa la publicación y deja auditar limpio
            self.assertEqual(run_cli(root, ["publicar"])[0], 0)
            rc_aud_4, out_aud_4, _, _, _ = run_cli(root, ["auditar"])
            self.assertEqual(rc_aud_4, 0)
            assert out_aud_4 is not None
            self.assertEqual(out_aud_4["incidencias"], [])


if __name__ == "__main__":
    unittest.main()

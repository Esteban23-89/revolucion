# Historial de cambios

Este archivo registra únicamente cambios reales presentes en este repositorio. No incluye historial previo ni compromisos de versiones futuras.

## [0.1.0-beta.1] - Sin publicar (preparación local)

### Añadido
- Paquete autónomo `src/registro/` sin dependencias externas en tiempo de ejecución:
  - `registro.core`: almacenamiento inmutable en SQLite (`eventos` con triggers `BEFORE UPDATE` y `BEFORE DELETE`), validación de esquema v1, verificación SHA-256 de evidencias y cuerpos, semántica de idempotencia por `id`, detección de propuestas concurrentes incompatibles (`cierre` vs `bloqueo` sobre el mismo `intento` con `left_revision > right.base`) y reconstrucción determinista de 4 vistas Markdown (`estado.md`, `historial.md`, `conflictos.md`, `novedades.md`) mediante publicación por enlace simbólico `vistas/actual`.
  - `registro.cli` y `registro.__main__`: interfaz CLI con subcomandos `init`, `evidencia`, `proponer`, `leer`, `auditar`, `publicar` y bandera `--version`, serialización de operaciones locales mediante `fcntl.flock`, ingesta atómica por `os.link` y códigos de salida diferenciados (`0`, `1`, `2`).
  - `registro.cli:entrypoint`: punto de entrada compatible con `python3 -m registro` y con `zipapp` preservando los códigos de salida.
- Script offline `scripts/build_zipapp.py` para construir `registro.pyz` con biblioteca estándar excluyendo `__pycache__` y `.pyc`.
- Demostración ficticia reproducible en `examples/demo.py` y `examples/fixtures.json` (escenarios `obra` y `pagos`).
- Pruebas reproducibles offline en `tests/test_core.py` y `tests/test_cli_e2e.py`, acotadas para ejecutarse en tmpfs de 16 MiB, <= 15 s por corrida y < 64 KiB de salida.
- Documentación operativa y técnica: `README.md`, `CONTRIBUTING.md`, `docs/CONTRATO.md`, `docs/LIMITACIONES.md`, `docs/REPORTE_DE_FALLOS.md`, `docs/RELEASE.md`, `docs/LICENCIA_Y_TITULARIDAD_CHECKLIST.md` y `docs/MEJORAS_FUTURAS.md`.

- Archivo `LICENSE` bajo licencia MIT (`Copyright (c) 2026 Esteban23-89`).

### Pendiente antes de publicación pública
- Configuración de canales públicos reales de mantenimiento y reporte de fallos.
- Ejecución de las pruebas previas pendientes documentadas en `docs/LIMITACIONES.md`.

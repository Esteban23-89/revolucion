# Historial de cambios

Este archivo registra únicamente cambios reales presentes en este repositorio. No incluye historial previo ni compromisos de versiones futuras.

## [0.1.0-beta.7] - 2026-12-31

- `proponer` lee y valida `stdin` antes de tomar el bloqueo: un emisor lento o una entrada inválida ya no retienen al resto de comandos (#5).
- Nueva opción `--espera SEGUNDOS` en los subcomandos que bloquean. Sin ella se espera sin límite, como antes; al agotarse responde con código `2`.
- `leer` y `auditar` usan bloqueo compartido (`LOCK_SH`) y pueden ejecutarse a la vez; las escrituras siguen siendo exclusivas.
- `auditar` añade `estado_vistas` (`sin_publicar`, `al_dia`, `desactualizadas`, `alteradas`) (#7).
  - **Cambio incompatible:** si el único hallazgo son vistas desactualizadas, `auditar` devuelve `3` en lugar de `1`. El mensaje `vista desactualizada o alterada: <vista>` pasa a `vista desactualizada: <vista> (...)` o `vista alterada: <vista>`.
- Las conexiones SQLite fijan `PRAGMA synchronous=FULL`. `leer` y `auditar` leen el historial una sola vez, y cada evidencia compartida y cada vista se leen una sola vez por auditoría (parte de #8).

## [0.1.0-beta.6] - 2026-12-22

- `check_platform_support()` en `registro.core` detecta de forma temprana la ausencia de `fcntl`, `os.link`, `os.symlink`, `os.O_NOFOLLOW` u `os.O_NONBLOCK` y lanza `PlatformSupportError` con un diagnóstico claro.
- La CLI ejecuta la comprobación al arrancar cada subcomando y, si la plataforma no es compatible, responde con `{"error": "<mensaje>"}` y código de salida `2` en lugar de trazas `ImportError`/`AttributeError`. La importación de `fcntl` queda tolerante a su ausencia para permitir el diagnóstico.
- Cuatro pruebas nuevas simulan la ausencia de `fcntl` y de cada primitiva `os` y verifican el mensaje diagnóstico y el código de salida controlado de la CLI.

## [0.1.0-beta.5] - 2026-12-20

- `Registro.prune_views(keep=2)` y el subcomando `limpiar-vistas [--mantener N]` eliminan generaciones antiguas `vistas/revision-*` conservando el destino de `vistas/actual` y las últimas `N` generaciones.
- La limpieza solo considera directorios regulares: ignora enlaces simbólicos y archivos ajenos, no sigue enlaces al borrar, valida `keep >= 1` y no falla si `vistas/` aún no existe. Rechaza `vistas/` no regular y punteros `vistas/actual` inválidos sin borrar nada.
- Cuatro pruebas nuevas cubren retención, seguridad de enlaces, validación de `keep` y ausencia de `vistas/`, más una prueba de CLI para el subcomando.

## [0.1.0-beta.4] - 2026-12-19

- `rebuild()` rechaza enlaces simbólicos y otras rutas que no sean directorios como destino de vistas.
- SQLite bloquea inserciones que reemplazarían un evento por ID o revisión del expediente (`eventos_no_replace`). La auditoría informa de triggers ausentes sin migrar registros.
  - **Nota de actualización desde `0.1.0-beta.2`/`beta.3`:** en registros antiguos sin `eventos_no_replace`, `leer` y `publicar` devolverán `rc=1` hasta añadir el trigger ejecutando `Registro(root).initialize()`.
- La CLI audita vistas con aperturas no bloqueantes, validación de archivo regular y lecturas acotadas.
- Cinco pruebas nuevas cubren los tres cambios, la idempotencia concurrente y el reintento tras rollback.

## [0.1.0-beta.3] - 2026-12-19

### Corregido
- La importación y la verificación de evidencias abren el archivo con `os.O_NOFOLLOW`, validan que el descriptor corresponde a un archivo regular con `os.fstat` y rechazan entradas de más de 64 KiB con lectura acotada.

## [0.1.0-beta.2] - 2026-12-17

### Añadido y corregido
- Durabilidad POSIX ante cortes (cierra #2):
  - `registro.core`: helpers `fsync_stream`, `fsync_dir` (`O_RDONLY | O_DIRECTORY`) y `write_bytes_durable` con limpieza en fallo. `rebuild()` sincroniza cada vista, la generación completa y el directorio `vistas/` tras el reemplazo atómico de `vistas/actual`, eliminando `vistas/` vacío si falla la primera publicación.
  - `registro.cli`: `evidence()` sincroniza el archivo temporal antes de `os.link` y sincroniza `evidencia/` tras enlazar (deshaciendo el enlace si falla `fsync_dir`).
  - Pruebas en `tests/test_core.py` y `tests/test_cli_e2e.py` cubriendo orden de `fsync`, simulación `ENOSPC` y cortes reales con `SIGKILL`.
- Guía rápida para usuarios nuevos sin jerga técnica en `README.md`.

## [0.1.0-beta.1] - Publicación inicial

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

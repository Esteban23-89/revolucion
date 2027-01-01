# Revolución (R.T.A.E.A.)

**R**egistro local de **T**areas, **A**cuerdos y **E**videncias entre **A**gentes — versión `0.1.0-beta.7`

Cuando varios agentes o personas trabajan a la vez sobre un mismo proyecto en tu equipo —uno programa, otro prueba y otro revisa—, todos necesitan dejar constancia de qué hicieron, con qué pruebas y si un cambio ya puede cerrarse.

El problema es que, cuando coordinan editando los mismos archivos de texto, el último que escribe pisa al anterior, una prueba puede alterarse sin dejar rastro y, si un agente dice «listo para lanzar» mientras otro dice «bloqueado por fallo», el desacuerdo desaparece.

**Revolución (R.T.A.E.A.)** resuelve esto guardando cada propuesta en un historial de solo anexado en SQLite, sellando cada evidencia con su huella SHA-256, conservando los conflictos visibles para que decida una persona y generando resúmenes Markdown reproducibles.

> **Estado:** beta `0.1.0-beta.7`. No se garantiza estabilidad de esquema ni compatibilidad hacia atrás. Pensado para un único equipo Linux con sistema de archivos POSIX local.
>
> **Nomenclatura:** el proyecto se llama **Revolución (R.T.A.E.A.)** y su módulo/CLI se invoca como `registro` (`python3 -B -m registro` o `registro.pyz`).
>
> **Licencia:** MIT ([`LICENSE`](LICENSE), `Copyright (c) 2026 Esteban23-89`).

---

## 🧭 Guía rápida para empezar (si es tu primera vez)

**¿Para qué sirve esto en una frase?**  
Es un **archivador oficial en tu carpeta** para que varias personas o IAs trabajen sobre la misma tarea sin pisarse ni borrar lo que ya se decidió.

**¿Qué necesitas?**  
Solo Linux y Python 3.10+ (no hay que instalar paquetes externos ni crear servidores).

**Pruébalo en 4 pasos sin riesgo (en una carpeta vacía):**
1. **Empaqueta o descarga el programa en un solo archivo** (`python3 scripts/build_zipapp.py --output registro.pyz`) y crea tu primer archivador:  
   `python3 registro.pyz ./mi-carpeta init mi-primera-tarea`
2. **Guarda una prueba o nota** (queda sellada para que nadie la altere):  
   `python3 registro.pyz ./mi-carpeta evidencia mi-nota.txt`
3. **Genera el resumen Markdown:**  
   `python3 registro.pyz ./mi-carpeta publicar`
4. **Mira el resumen legible en Markdown** en `./mi-carpeta/vistas/actual/estado.md`.

*Si algo sale mal o ves un error, no borres archivos a mano: ejecuta `auditar` para ver exactamente qué ocurrió.*

---

## ✨ Qué hace hoy la beta `0.1.0-beta.7`

En el código actual de `registro.core` y `registro.cli`, esta beta cubre un flujo local acotado y verificable sin dependencias externas:

- **Historial de solo anexado en SQLite:** los triggers impiden actualizaciones, borrados de filas y reinserciones que colisionan con el ID o la revisión. Cada evento guarda su serialización canónica y su huella SHA-256. Estas protecciones cubren cambios accidentales. Quien tenga acceso directo de escritura al archivo SQLite puede eliminarlo o modificarlo. La auditoría avisa si falta un trigger en un registro antiguo, sin aplicar una migración.
- **Evidencias selladas por SHA-256:** `evidencia` valida archivos UTF-8 de 1 a 65.536 bytes (`64 KiB`), los enlaza de forma inmutable en `evidencia/ev-<sha256[:40]>.md` mediante temporal + `os.link` y comprueba la huella al registrar, insertar y auditar.
- **Idempotencia estricta por `id`:** reenviar el mismo `id` con idéntico cuerpo canónico devuelve la revisión original (`rc=0`); reutilizar un `id` con distinto contenido falla (`rc=2`).
- **Detección de conflictos sin auto-resolución:** `conflicts()` detecta pares `cierre` vs `bloqueo` sobre el mismo `intento` cuando `left_revision > right.base` y mantiene siempre `"aceptacion": "pendiente"` para revisión humana.
- **Publicación atómica de 4 vistas Markdown:** `rebuild()` genera `estado.md`, `historial.md`, `conflictos.md` y `novedades.md` bajo transacción `BEGIN IMMEDIATE` y rota atómicamente el enlace simbólico `vistas/actual`; si `audit()` detecta corrupción (`rc=1`), conserva intacta la vista previa.
- **Cero dependencias:** funciona únicamente con la biblioteca estándar de Python 3.10+ y puede empaquetarse offline como `zipapp` (`.pyz`).
- **Comprobación temprana de portabilidad POSIX:** al arrancar cualquier subcomando, la CLI verifica `fcntl`, `os.link`, `os.symlink`, `os.O_NOFOLLOW` y `os.O_NONBLOCK`; si falta alguno responde con un error JSON claro y código `2` en lugar de una traza `ImportError`/`AttributeError`.

| Incluido hoy | Fuera de alcance en esta beta |
| --- | --- |
| Registro local en SQLite por expediente (`0700`) | Red, sincronización remota o multi-máquina |
| Bloqueo cooperativo local por `fcntl.flock`, compartido en lecturas (probado hasta 2 escritores) | Soporte acreditado en Windows o macOS |
| Auditoría de hashes en SQLite, evidencias y vistas (`os.fsync` en `evidencia` y `publicar`) | Durabilidad `fsync` en `init` o pruebas de fallo de disco hardware |
| Detección visible de conflictos para decisión humana | Auto-resolución de conflictos o cifrado/firmas |

---

## 📋 Requisitos

- Linux con sistema de archivos POSIX local que soporte enlaces duros (`os.link`), enlaces simbólicos, `rename(2)` atómico sobre enlace simbólico y bloqueos `fcntl.flock` (p. ej. `ext4`, `xfs`, `btrfs` o `tmpfs`).
- La CLI comprueba al arrancar que existan `fcntl`, `os.link`, `os.symlink`, `os.O_NOFOLLOW` y `os.O_NONBLOCK`; esta comprobación detecta ausencias de plataforma/biblioteca, no sondea las capacidades efectivas de cada sistema de archivos.
- Python 3.10 o superior con módulo `sqlite3` habilitado.
- Sin dependencias externas en tiempo de ejecución, construcción ni pruebas.

No se incluye `pyproject.toml` en esta beta para evitar asumir un backend de construcción de terceros en entornos sin red.

---

## ⚡ Flujo rápido en 3 pasos

El ejemplo usa un directorio temporal limpio para no tocar tu repositorio. Primero prepara el espacio de trabajo e inicializa el expediente:

```bash
WORK=$(mktemp -d)
REG="$WORK/mi-registro"

# Paso 1: abrir el expediente local y crear su base SQLite
PYTHONPATH=src python3 -B -m registro "$REG" init exp-001
```

Después sella un archivo de evidencia y envía una propuesta JSON v1 referenciando la salida `$EV` directamente:

```bash
# Paso 2: sellar evidencia UTF-8 (<= 64 KiB) y proponer evento por stdin
printf 'Acta tecnica #1: verificacion inicial.\n' > "$WORK/acta.txt"
EV=$(PYTHONPATH=src python3 -B -m registro "$REG" evidencia "$WORK/acta.txt")

PYTHONPATH=src python3 -B -m registro "$REG" proponer <<JSON
{
  "esquema": 1,
  "id": "ev-001",
  "expediente": "exp-001",
  "intento": "ronda-1",
  "base": 0,
  "autor": "revisor-a",
  "operacion": "pruebas",
  "campos": {"nota": "Evidencia inicial incorporada."},
  "evidencia": $EV
}
JSON
```

Por último, consulta las novedades, publica las 4 vistas Markdown legibles para personas y audita la integridad del expediente:

```bash
# Paso 3: leer historial, publicar vistas en $REG/vistas/actual/ y auditar
PYTHONPATH=src python3 -B -m registro "$REG" leer --desde 0
PYTHONPATH=src python3 -B -m registro "$REG" publicar
PYTHONPATH=src python3 -B -m registro "$REG" auditar
```

Salida JSON esperada en `auditar` cuando no hay incidencias:

```json
{"aceptacion": "pendiente", "conflictos": [], "expediente": "exp-001", "incidencias": [], "revision": 1}
```

### Demo realista en 1 comando

Incluye dos escenarios ficticios en `examples/fixtures.json` (`obra` y `pagos`):

```bash
python3 -B examples/demo.py --escenario obra
python3 -B examples/demo.py --escenario pagos
```

---

## 🤖 Guía rápida de CLI para agentes e IA

Sintaxis general: `registro [--version] <root> <subcomando> [opciones]` (las respuestas salen en JSON por `stdout` y los errores como `{"error": "<mensaje>"}` por `stderr`).

| Subcomando | Entrada | Salida JSON y efecto |
| --- | --- | --- |
| `init <exp>` | Nombre de expediente (`^[a-z][a-z0-9-]{0,47}$`) | Crea `<root>` (`0700`), `registro.sqlite3`, `registro.json` y `evidencia/` |
| `evidencia <archivo>` | Archivo UTF-8 (`1..65536` B) | Devuelve `{"ruta": "ev-....md", "sha256": "..."}` |
| `proponer` | Evento JSON v1 por `stdin` (`<= 4096` B) | Inserta revisión y devuelve `{"revision": N}` |
| `leer [--desde N]` | Revisión base `N >= 0` | Devuelve novedades desde `N`, conflictos e incidencias |
| `publicar [--desde N]` | Revisión base `N >= 0` | Rota atómicamente `vistas/actual/` o conserva la vista previa si hay corrupción |
| `limpiar-vistas [--mantener N]` | Generaciones recientes a conservar (`N >= 1`, por defecto `2`) | Elimina generaciones antiguas `vistas/revision-*` y devuelve `{"conservadas": [...], "eliminadas": [...]}` |
| `auditar [--desde N]` | Revisión base `N >= 0` | Verifica SQLite, huellas de evidencias y vistas publicadas; informa `estado_vistas` |

Todos los subcomandos salvo `init` admiten `--espera SEGUNDOS` (después del subcomando) para limitar la espera del bloqueo; sin la opción se espera sin límite. `leer` y `auditar` comparten el bloqueo entre sí.

`limpiar-vistas` nunca elimina el destino de `vistas/actual` ni las últimas `N` generaciones, ignora enlaces simbólicos y archivos ajenos, y rechaza `--mantener` menor que `1` (`rc=2`). Si `vistas/` aún no existe, responde con listas vacías sin crear nada.

Reglas mínimas del evento v1 para `proponer`:
- 9 campos exactos sin claves duplicadas: `esquema` (`1`), `id`, `expediente`, `intento`, `base` (`<= ultima_revision`), `autor`, `operacion`, `campos` (dict), `evidencia` (dict `{"ruta", "sha256"}`).
- Valores válidos de `operacion`: `pruebas`, `dependencia`, `cierre`, `bloqueo`.

### Códigos de salida de la CLI

| Código | Significado |
| --- | --- |
| `0` | Operación completada sin incidencias de integridad (puede haber conflictos pendientes de revisión humana). |
| `1` | Integridad comprometida en `leer`, `publicar` o `auditar` (incluidas las vistas alteradas en `auditar`). |
| `2` | Error de argumentos, esquema, entrada inválida, plataforma POSIX no compatible, mutación bajo ID repetido, symlink prohibido, bloqueo no obtenido a tiempo o error de E/S/SQLite. |
| `3` | Solo en `auditar`: las vistas están desactualizadas y no hay ningún otro hallazgo. Se resuelve con `publicar`. |

---

## 📦 Ejecución y empaquetado offline

Desde la raíz del repositorio, sin instalar paquetes ni usar red:

```bash
# Ejecución directa como paquete
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python3 -B -m registro --version

# Construir y ejecutar un zipapp autónomo (.pyz)
python3 -B scripts/build_zipapp.py --output dist/registro.pyz
python3 -B dist/registro.pyz --version
```

También puede ejecutarse la demo contra un `.pyz` recién construido:

```bash
python3 -B examples/demo.py --escenario obra --pyz dist/registro.pyz
```

---

## 🛡️ Seguridad, integridad y verificación

- **Garantías reales:** verificación SHA-256 de cuerpos y evidencias, `os.fsync` en evidencias, vistas y directorios padre (probado con `ENOSPC` y `SIGKILL`), aperturas endurecidas (`O_NOFOLLOW`, `O_NONBLOCK`, `fstat` y cota de lectura de 64 KiB en evidencias y vistas), bloqueo local `fcntl.flock` entre llamadas CLI, preservación de `vistas/actual` ante fallo de `publicar` y permisos `0700` al inicializar.
- **Límites documentados:** el `dir_fd` completo, las pruebas con más de 2 escritores, el corte eléctrico físico, la compatibilidad fuera de Linux y la migración automática de esquema siguen pendientes; la limpieza de generaciones `vistas/revision-*` es manual mediante `limpiar-vistas` (ver [LIMITACIONES.md](docs/LIMITACIONES.md)).

### Pruebas reproducibles offline

Las pruebas usan únicamente `unittest` y archivos temporales dentro de `TMPDIR`, acotadas para ejecutarse offline en un `tmpfs` de 16 MiB, menos de 15 segundos por corrida y salida inferior a 64 KiB:

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest discover -s tests -p "test_*.py" -v
```

Para ejecutar las pruebas de integración contra un `.pyz` específico:

```bash
REGISTRO_CLI_PYZ="$PWD/dist/registro.pyz" PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest discover -s tests -p "test_cli_e2e.py" -v
```

---

## 🧭 Hacia dónde va

Líneas técnicas abiertas en [MEJORAS_FUTURAS.md](docs/MEJORAS_FUTURAS.md) y [LIMITACIONES.md](docs/LIMITACIONES.md), sin calendario artificial ni compromisos de entrega:

- **Durabilidad y endurecimiento POSIX:** `os.fsync`, `O_NOFOLLOW`, `O_NONBLOCK`, `fstat` y cotas de lectura ya están en la beta; quedan pendientes `dir_fd` completo y pruebas ante corte eléctrico o disco lleno real.
- **Operación continua:** `limpiar-vistas` ya ofrece retención segura de generaciones `vistas/revision-*`; quedan pruebas de contención con más de 2 escritores y distintos filesystems.
- **Resolución humana trazable:** futura operación append-only para cerrar conflictos registrados conservando el historial.
- **Empaquetado y migración:** `pyproject.toml` (PEP 440) manteniendo el flujo offline `.pyz`, migración explícita de esquema y CI automático en Python 3.10–3.14.

---

## 📚 Documentación y licencia

- **Técnica:** [Contrato técnico y CLI](docs/CONTRATO.md) · [Limitaciones y pruebas pendientes](docs/LIMITACIONES.md) · [Mejoras futuras](docs/MEJORAS_FUTURAS.md) · [Historial de cambios](CHANGELOG.md)
- **Proyecto y publicación:** [Guía de contribución](CONTRIBUTING.md) · [Reporte de fallos](docs/REPORTE_DE_FALLOS.md) · [Instrucciones de release](docs/RELEASE.md) · [Checklist de licencia y titularidad](docs/LICENCIA_Y_TITULARIDAD_CHECKLIST.md)

La licencia de esta beta es **MIT** ([`LICENSE`](LICENSE), `Copyright (c) 2026 Esteban23-89`).

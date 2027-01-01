# Contrato técnico y de CLI (`0.1.0-beta.7`)

Este documento describe el comportamiento real implementado en `src/registro/core.py` y `src/registro/cli.py`. Durante la etapa beta, el contrato puede evolucionar entre versiones; no implica garantía de compatibilidad hacia atrás.

## 1. Estructura de un directorio de registro

Cada directorio inicializado con `init` administra exactamente un expediente:

```text
<root>/                       # permisos iniciales 0700 (no symlink)
├── registro.json             # {"esquema": 1, "expediente": "<case>"} (archivo de bloqueo flock)
├── registro.sqlite3          # base SQLite de solo anexado (tabla `eventos` + triggers)
├── <case>.md                 # tarjeta base del expediente
├── evidencia/                # archivos de evidencia nombrados ev-<sha256[:40]>.md
└── vistas/                   # creado al ejecutar `publicar`
    ├── actual -> revision-XXXXXX
    └── revision-XXXXXX/
        ├── estado.md
        ├── historial.md
        ├── conflictos.md
        └── novedades.md
```

## 2. Esquema de evento v1

Cada evento recibido por `proponer` debe ser un objeto JSON UTF-8 de como máximo `4096` bytes, sin claves duplicadas, con exactamente los 9 campos siguientes:

| Campo | Tipo / Regla |
| --- | --- |
| `esquema` | Entero exacto `1` (`bool` rechazado). |
| `id` | Cadena `^[a-z][a-z0-9-]{0,47}$`. |
| `expediente` | Cadena `^[a-z][a-z0-9-]{0,47}$`; en CLI debe coincidir con `registro.json`. |
| `intento` | Cadena `^[a-z][a-z0-9-]{0,47}$`. |
| `base` | Entero `>= 0` (`bool` rechazado). Al insertar debe cumplir `base <= última_revisión`; al leer `base < revisión`. |
| `autor` | Cadena `^[a-z][a-z0-9-]{0,47}$`. |
| `operacion` | Uno de: `"pruebas"`, `"dependencia"`, `"cierre"`, `"bloqueo"`. |
| `campos` | Objeto con exactamente la clave `"nota"`: cadena no vacía de 1 a 160 caracteres sin `\r` ni `\n`. |
| `evidencia` | Objeto con exactamente `"ruta"` (`^[a-z0-9-]{1,48}\.md$`) y `"sha256"` (`^[0-9a-f]{64}$`). |

## 3. Reglas de integridad, idempotencia y conflictos

- **Serialización canónica y huella SHA-256:**
  - El cuerpo del evento se codifica con `json.dumps(event, ensure_ascii=False, sort_keys=True, separators=(",", ":"))`.
  - Su huella almacenada en `eventos.huella` es `sha256(cuerpo.encode("utf-8")).hexdigest()`.
  - Cada archivo de evidencia debe ser texto UTF-8 no vacío de hasta `65536` bytes (`64 KiB`), se publica mediante archivo temporal + `os.link` como `evidencia/ev-<sha256[:40]>.md`, y su SHA-256 completo (64 hex) se verifica al registrar la evidencia, al insertar un evento y al auditar.
- **Protección del historial de solo anexado:**
  - La tabla `eventos` tiene `PRIMARY KEY (id)` y `UNIQUE (expediente, revision)`.
  - Los triggers `eventos_no_update` y `eventos_no_delete` abortan cualquier `UPDATE` o `DELETE` con el mensaje `historial inmutable`.
  - El trigger `eventos_no_replace` aborta un `INSERT` si el ID o la pareja `(expediente, revision)` ya existe, incluso con `OR REPLACE`. La auditoría informa de los triggers ausentes, incluidos los de un registro antiguo, sin alterar su esquema.
  - Los triggers protegen frente a cambios accidentales. El acceso directo de escritura al archivo SQLite permite modificarlo o borrarlo por completo.
  - La lectura (`read`) valida secuencialidad (`revision == 1, 2, ...`), huella SHA-256 de cada cuerpo, validez del esquema, coherencia de `id`/`expediente` y `base < revision`. Ante la primera inconsistencia devuelve únicamente el prefijo válido y un diagnóstico de corrupción.
- **Idempotencia:**
  - Reenviar un evento con un `id` ya existente y cuerpo canónico idéntico devuelve la revisión original sin duplicar filas (`rc=0`).
  - Reenviar un `id` ya existente con cualquier cambio en su cuerpo canónico falla con `ID repetido con contenido distinto` (`rc=2`).
- **Conflictos concurrentes:**
  - Se evalúan únicamente eventos con `operacion` en `{"cierre", "bloqueo"}`.
  - Dos propuestas `(left_revision, left)` y `(right_revision, right)` con `left_revision < right_revision` forman un conflicto `(left["id"], right["id"])` si y solo si:
    1. `left["intento"] == right["intento"]`,
    2. `left["operacion"] != right["operacion"]`, y
    3. `left_revision > right["base"]`.
  - El registro **no** resuelve conflictos ni marca aceptación automática: el campo `"aceptacion"` permanece `"pendiente"` y las vistas señalan revisión humana pendiente.
- **Reconstrucción determinista de vistas:**
  - `publicar` genera 4 archivos Markdown (`estado.md`, `historial.md`, `conflictos.md`, `novedades.md`) dentro de un nuevo directorio `vistas/revision-*` bajo transacción `BEGIN IMMEDIATE` y luego reemplaza atómicamente el enlace simbólico `vistas/actual`.
  - Si existen incidencias de integridad (SQLite, tarjeta `<case>.md` o evidencia dañada/faltante), `publicar` devuelve código `1` y **no** reemplaza `vistas/actual`, preservando la última publicación válida.
  - `rebuild()` rechaza un destino de vistas que sea un enlace simbólico o un archivo de otro tipo. La CLI audita archivos de vista regulares, sin seguir enlaces finales y con lecturas limitadas a la cabecera o al tamaño esperado más un byte.
  - `prune_views(keep=2)` (subcomando `limpiar-vistas [--mantener N]`) ordena las generaciones `vistas/revision-*` por fecha de modificación y elimina las más antiguas conservando siempre el destino de `vistas/actual` y las últimas `N`. Solo considera directorios regulares: ignora enlaces simbólicos y archivos ajenos, no sigue enlaces al borrar y rechaza `keep < 1` (`rc=2`). Si `vistas/` no existe, no hace nada; si `vistas/` es un enlace o no es un directorio, o `vistas/actual` no es un symlink interno válido, aborta sin borrar.
  - Al restaurar la evidencia íntegra y volver a ejecutar `publicar`, los bytes generados de las 4 vistas coinciden de forma determinista con el mismo historial y cursor.

## 4. Subcomandos CLI y salidas JSON

Invocación general:

```text
registro [--version] <root> <subcomando> [argumentos]
```

| Subcomando | Entrada / Opciones | Salida `stdout` (JSON) | Códigos de salida |
| --- | --- | --- | --- |
| `--version` | Sin `<root>` | `registro 0.1.0-beta.7` (texto) | `0` |
| `init <case>` | `<root>` no debe existir | `{"expediente": ..., "revision": 0}` | `0`, `2` |
| `evidencia <file>` | Archivo regular UTF-8, `1..65536` B, no symlink | `{"ruta": "ev-....md", "sha256": "..."}` | `0`, `2` |
| `proponer` | Evento JSON v1 por `stdin`, `<= 4096` B | `{"revision": <n>}` | `0`, `2` |
| `leer [--desde N]` | `0 <= N <= revision` | `{"aceptacion", "conflictos", "eventos", "expediente", "incidencias", "revision"}` | `0`, `1`, `2` |
| `auditar [--desde N]` | `0 <= N <= revision` | `{"aceptacion", "conflictos", "estado_vistas", "expediente", "incidencias", "revision"}` | `0`, `1`, `2`, `3` |
| `publicar [--desde N]` | `0 <= N <= revision` | Como `auditar` sin `estado_vistas`, añadiendo `"vistas": "<ruta>"` si `incidencias` está vacía | `0`, `1`, `2` |
| `limpiar-vistas [--mantener N]` | `N >= 1` (por defecto `2`) | `{"conservadas": [...], "eliminadas": [...]}` con nombres de generación | `0`, `2` |

### Bloqueo y `--espera`

- `proponer` lee y valida `stdin` (tamaño, JSON, esquema v1 y expediente) antes de tomar el bloqueo.
- `leer` y `auditar` toman `flock` compartido (`LOCK_SH`); `evidencia`, `proponer`, `publicar` y `limpiar-vistas`, exclusivo (`LOCK_EX`).
- Esos subcomandos admiten `--espera SEGUNDOS` (número finito `>= 0`; `0` intenta una sola vez). Sin la opción se espera sin límite. Al agotarse: `registro ocupado: ...` y código `2`.
- `--espera` solo limita el `flock` de la CLI. El `timeout` de SQLite sigue en 3 s. Las conexiones usan `PRAGMA synchronous=FULL`.

### Estado de las vistas en `auditar`

| `estado_vistas` | Significado | Código |
| --- | --- | --- |
| `sin_publicar` | No existe `vistas/`. | `0` |
| `al_dia` | Las 4 vistas coinciden con el historial actual. | `0` |
| `desactualizadas` | Las 4 vistas coinciden byte a byte con una misma revisión anterior. Se resuelve con `publicar`. | `3` |
| `alteradas` | Contenido modificado, generaciones mezcladas, vista ausente, puntero o estructura inválidos, o revisión posterior al historial válido. | `1` |

Cualquier otro hallazgo (SQLite, tarjeta o evidencia) hace que el código sea `1`, sea cual sea `estado_vistas`. Un puntero `vistas/actual` redirigido a una generación antigua íntegra se informa como `desactualizadas`.

Antes de ejecutar cualquier subcomando, la CLI llama a `check_platform_support()` y exige la presencia de `fcntl`, `os.link`, `os.symlink`, `os.O_NOFOLLOW` y `os.O_NONBLOCK`. Si falta alguno, responde con `{"error": "<diagnóstico>"}` en `stderr` y código de salida `2`. Esta comprobación es de plataforma y biblioteca estándar; los fallos de capacidades del sistema de archivos (p. ej. `os.link` sin soporte) se informan al ejecutar la operación correspondiente.

En errores manejados de código `2`, la CLI escribe `{"error": "<mensaje>"}` en `stderr`. Errores de sintaxis de argumentos gestionados por `argparse` escriben el mensaje de uso en `stderr` y también salen con código `2`.

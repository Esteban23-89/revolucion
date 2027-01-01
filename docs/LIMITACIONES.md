# Limitaciones conocidas y pruebas pendientes (`0.1.0-beta.7`)

Este documento detalla explícitamente qué depende de Linux y del sistema de archivos, qué garantías **no** están acreditadas en esta beta y qué pruebas previas aún faltan antes de considerar una versión estable.

## 1. Dependencias de Linux y del sistema de archivos

El diseño actual requiere un **único equipo Linux** con un **sistema de archivos POSIX local** (como ext4, xfs, btrfs o tmpfs):

- **`fcntl.flock` (`src/registro/cli.py`):** bloquea `registro.json` durante cada comando de la CLI salvo `init`: compartido en `leer` y `auditar`, exclusivo en el resto. `flock` no garantiza orden de llegada, así que lecturas solapadas de forma continua pueden retrasar indefinidamente a un escritor; `--espera` permite acotar esa espera. Es un bloqueo cooperativo (*advisory*): cualquier proceso que acceda directamente a `registro.sqlite3` o a los archivos sin pasar por esta CLI no queda serializado.
- **`os.link` (`src/registro/cli.py`):** la publicación de evidencias crea un archivo temporal en `evidencia/` y publica un enlace duro hacia `ev-<sha256[:40]>.md`. Falla en sistemas de archivos sin soporte para enlaces duros (p. ej. FAT32, exFAT o ciertos montajes FUSE).
- **Enlaces simbólicos y reemplazo atómico (`src/registro/core.py`):** `publicar` crea un enlace simbólico temporal y lo reemplaza sobre `vistas/actual` mediante `Path.replace` (`rename(2)` POSIX sobre symlink). Requiere soporte nativo de symlinks y semántica POSIX de `rename(2)`.
- **Permisos POSIX (`mode=0o700`):** `init` crea el directorio raíz con permisos de propietario en POSIX.
- **Sistemas de archivos en red no acreditados:** NFS, SMB/CIFS, sshfs y otros montajes remotos o FUSE **no** están probados ni recomendados por diferencias en semántica de `flock`, `link(2)` y `rename(2)` para SQLite.

## 2. Portabilidad no acreditada

- **Detección temprana (`check_platform_support()`):** la CLI comprueba al arrancar que existan `fcntl`, `os.link`, `os.symlink`, `os.O_NOFOLLOW` y `os.O_NONBLOCK`, y falla con un diagnóstico claro y código `2` si falta alguno. Esta comprobación no sondea las capacidades efectivas de un sistema de archivos concreto (soporte real de hardlinks, symlinks, `flock` o `rename(2)`), que solo se manifiestan al ejecutar la operación afectada.
- **Windows:** no soportado (falta `fcntl`, difiere la semántica de enlaces simbólicos y reemplazo de directorios/enlaces).
- **macOS / BSD:** no probado ni acreditado. Aunque comparten llamadas POSIX similares, no se han ejecutado pruebas en esas plataformas.
- **Versiones de Python:** orientado a Python 3.10+ en Linux; versiones anteriores no están acreditadas.

## 3. Interrupción y durabilidad parcialmente acreditadas

- **Sincronización POSIX (`os.fsync`) en evidencias y vistas, sin acreditación ante corte físico de energía:** la ingesta de evidencias (`cli.evidence`) y la publicación atómica de vistas (`core.rebuild`) invocan `os.fsync()` sobre cada archivo escrito y sobre sus directorios contenedores (`evidencia/`, `vistas/revision-*`, `vistas/` y el directorio raíz al crear `vistas/`). Esto reduce ventanas de pérdida de metadatos en sistemas POSIX locales, pero **no** sustituye pruebas de corte físico de alimentación (*power-loss testing*) ni garantiza persistencia en controladoras con caché volátil.
- **Interrupción controlada (`SIGKILL`) y `ENOSPC` simulados en pruebas:** la suite cubre fallos simulados de `ENOSPC` durante la ingesta de evidencias y la generación de vistas, así como cortes `SIGKILL` sobre subprocesos antes de `os.link`, antes del `COMMIT` SQLite y antes de `Path.replace` sobre `vistas/actual`. Sigue pendiente validar estos escenarios bajo agotamiento real de disco y fallos de E/S del kernel.
- **Configuración SQLite por defecto:** se utiliza el modo de journal por defecto de SQLite con `synchronous=FULL` y `timeout=3` segundos; no se ha evaluado corrupción parcial de páginas SQLite bajo cortes reales de alimentación.

## 4. Límites de seguridad, concurrencia y operación

- **Acceso directo a SQLite:** los triggers protegen frente a cambios accidentales. Quien tenga escritura directa sobre el archivo puede modificarlo, reemplazarlo o borrarlo por completo. La auditoría informa de triggers ausentes sin instalarlos.
- **Protección de rutas locales:** la lectura de evidencias y la auditoría CLI de vistas abren archivos regulares con `O_NOFOLLOW` y `O_NONBLOCK`. Las evidencias tienen una cota de 64 KiB y las vistas se cotejan con una cota derivada de la proyección. Los controles de directorios intermedios y publicación se basan en rutas y pueden verse afectados por cambios concurrentes de un proceso con permisos de escritura.
- **Concurrencia acotada:** la suite cubre dos escritores de la CLI y dos solicitudes concurrentes a `Registro.append`, incluida la recuperación tras rollback. Con alta contención el tiempo de espera SQLite (`timeout=3` s) o la espera en `flock` (sin límite salvo `--espera`) pueden provocar latencia o errores.
- **Un expediente por directorio:** `registro.json` fija un único `expediente` por directorio inicializado.
- **Límites de tamaño y formato:** evidencia UTF-8 de `1` a `65536` bytes (`64 KiB`); evento JSON de hasta `4096` bytes; nota de `1` a `160` caracteres en una sola línea; identificadores en minúsculas de hasta 48 caracteres.
- **Acumulación de generaciones de vistas:** cada ejecución exitosa de `publicar` crea un nuevo subdirectorio `vistas/revision-*` y actualiza `vistas/actual`, pero no elimina generaciones anteriores. La limpieza es manual y acotada mediante `limpiar-vistas [--mantener N]`, que conserva el puntero actual y las últimas `N` generaciones; no existe una política automática por antigüedad ni por espacio en disco.
- **Sin cierre integrado de aceptación humana:** el registro detecta conflictos y mantiene `"aceptacion": "pendiente"`, pero no incluye todavía una operación de resolución firmada que cierre un conflicto.
- **Sin funciones de red ni control de acceso:** no incluye autenticación, cifrado en reposo, firmas criptográficas de autoría ni sincronización entre equipos.

## 5. Pruebas previas que aún faltan

Antes de plantear una versión estable o ampliar garantías, faltan como mínimo las siguientes verificaciones:

1. **Pruebas reales de corte de energía y E/S del kernel:** complementar las pruebas existentes de `SIGKILL` y `ENOSPC` simulado con escenarios de volumen lleno real y cortes de energía en dispositivos de bloque reales.
2. **Matriz de sistemas de archivos reales en Linux:** ejecución sobre ext4, xfs y btrfs (además de tmpfs), y verificación explícita del fallo controlado en sistemas sin hardlinks o con disco lleno (`ENOSPC`).
3. **Contención superior a 2 escritores:** pruebas con múltiples procesos concurrentes combinando `proponer`, `leer`, `auditar` y `publicar` para medir tiempos de espera y comportamiento ante `sqlite3.OperationalError: database is locked`.
4. **Fuzzing y entradas malformadas:** pruebas sistemáticas sobre JSON límite, UTF-8 inválido en límites de búfer, nombres de archivo inesperados y corrupción deliberada de tablas/triggers SQLite.
5. **Retención y limpieza de vistas:** `limpiar-vistas` cubre la limpieza segura de generaciones antiguas, pero falta validar el crecimiento en disco tras múltiples publicaciones consecutivas y definir si se desea una política automática de retención.
6. **Empaquetado estándar alternativo (si se decide):** pruebas de construcción e instalación en entornos aislados únicamente si en el futuro se incorpora `pyproject.toml` con un backend de construcción disponible.

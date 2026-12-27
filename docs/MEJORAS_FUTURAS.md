# Mejoras futuras

Lista de mejoras técnicas reales derivadas directamente del diseño actual y de las limitaciones registradas en `docs/LIMITACIONES.md`. Se presenta **sin calendario ni promesas de entrega**.

1. **Durabilidad avanzada ante fallos de hardware y disco lleno real:**
   - Ya incorporados `os.fsync` en evidencias, vistas y directorios padre junto con pruebas de `ENOSPC` simulado y `SIGKILL` en subprocesos.
   - Pendiente: validar comportamiento ante agotamiento real de espacio en disco, cortes físicos de alimentación y fallos de E/S en sistemas de archivos reales.

2. **Endurecimiento de acceso al sistema de archivos:**
   - Incorporado en `0.1.0-beta.3`: la importación y `Registro.evidence()` usan `os.O_NOFOLLOW` y validan el descriptor abierto. La lectura queda acotada por `MAX_EVIDENCE`.
   - Pendiente: extender las aperturas endurecidas al resto de rutas y usar operaciones relativas a un descriptor de directorio donde corresponda.

3. **Gestión de retención de generaciones en `vistas/`:**
   - Incorporado en `0.1.0-beta.5`: subcomando `limpiar-vistas [--mantener N]` y `Registro.prune_views(keep=2)` eliminan generaciones antiguas sin tocar el destino de `vistas/actual`, enlaces simbólicos ni las últimas `N` generaciones.
   - Pendiente: evaluar una política automática opcional (por antigüedad o espacio) y validar el comportamiento con lectores concurrentes durante la limpieza.

4. **Modelo explícito de resolución humana de conflictos:**
   - Diseñar una operación adicional en un esquema futuro (manteniendo inmutabilidad append-only) que permita registrar la decisión humana que resuelve un par en conflicto y reflejar su estado en `estado.md` y `conflictos.md`.

5. **Evaluación de concurrencia y SQLite bajo carga:**
   - Medir contención con más de 2 procesos concurrentes y evaluar si conviene exponer configuración de `timeout` o estudiar impacto de modo journal (DELETE frente a WAL) sin romper el requisito de portabilidad de solo lectura.

6. **Empaquetado estándar PEP 440 opcional:**
   - Incorporar `pyproject.toml` únicamente cuando se defina un backend de construcción disponible en el entorno de publicación, alineando la versión a formato PEP 440 (p. ej. `0.1.0b1`) y manteniendo el `zipapp` offline como ruta sin dependencias.

7. **Clarificación de portabilidad:**
   - Incorporado en `0.1.0-beta.6`: `check_platform_support()` comprueba al arrancar la CLI la presencia de `fcntl`, `os.link`, `os.symlink`, `os.O_NOFOLLOW` y `os.O_NONBLOCK`, con mensaje diagnóstico claro y código de salida `2` si falta alguno.
   - Pendiente: evaluar pruebas reales en otros sistemas POSIX si se decide ampliar soporte más allá de Linux y validar capacidades efectivas de sistemas de archivos concretos (hardlinks, symlinks, `flock`, `rename(2)`).

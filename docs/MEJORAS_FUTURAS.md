# Mejoras futuras

Lista de mejoras técnicas reales derivadas directamente del diseño actual y de las limitaciones registradas en `docs/LIMITACIONES.md`. Se presenta **sin calendario ni promesas de entrega**.

1. **Durabilidad y pruebas de interrupción controlada:**
   - Añadir sincronización explícita (`os.fsync`) al escribir evidencias, generar archivos de vistas y actualizar directorios padre tras `os.link` y `Path.replace`.
   - Incorporar un arnés de inyección de fallos en pruebas para verificar recuperación determinista ante cortes previos al commit SQLite y durante la rotación de `vistas/actual`.

2. **Endurecimiento de acceso al sistema de archivos:**
   - Sustituir comprobaciones basadas solo en ruta (`is_symlink()`) por aperturas endurecidas (`os.O_NOFOLLOW`, validación de descriptor y operaciones relativas a descriptor de directorio donde corresponda) para reducir ventanas TOCTOU.
   - Aplicar un límite explícito de lectura en `Registro.evidence()` coherente con `MAX_EVIDENCE` al auditar o insertar eventos.

3. **Gestión de retención de generaciones en `vistas/`:**
   - Definir un subcomando o política segura de limpieza de directorios `vistas/revision-*` obsoletos sin interferir con lectores activos ni con el objetivo de `vistas/actual`.

4. **Modelo explícito de resolución humana de conflictos:**
   - Diseñar una operación adicional en un esquema futuro (manteniendo inmutabilidad append-only) que permita registrar la decisión humana que resuelve un par en conflicto y reflejar su estado en `estado.md` y `conflictos.md`.

5. **Evaluación de concurrencia y SQLite bajo carga:**
   - Medir contención con más de 2 procesos concurrentes y evaluar si conviene exponer configuración de `timeout` o estudiar impacto de modo journal (DELETE frente a WAL) sin romper el requisito de portabilidad de solo lectura.

6. **Empaquetado estándar PEP 440 opcional:**
   - Incorporar `pyproject.toml` únicamente cuando se defina un backend de construcción disponible en el entorno de publicación, alineando la versión a formato PEP 440 (p. ej. `0.1.0b1`) y manteniendo el `zipapp` offline como ruta sin dependencias.

7. **Clarificación de portabilidad:**
   - Detectar de forma temprana plataformas no compatibles (p. ej. ausencia de `fcntl` o sistema de archivos sin soporte de `os.link`/symlinks) con mensajes diagnósticos claros, y evaluar pruebas reales en otros sistemas POSIX si se decide ampliar soporte más allá de Linux.

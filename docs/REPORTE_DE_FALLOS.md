# Reporte de fallos e incidencias de integridad

> **Nota previa a publicación:** este repositorio se encuentra en preparación local (`0.1.0-beta.1`). Los canales públicos definitivos (rastreador de incidencias y contacto para reportes sensibles) serán definidos por el titular antes de abrir el repositorio. No se inventan cuentas ni direcciones en este documento.

## 1. Qué incluir en un reporte de fallo funcional

Para que un fallo pueda reproducirse offline, incluye:

1. **Versión exacta:** salida de `registro --version` (indicando si se ejecutó como módulo `python3 -m registro` o como `registro.pyz`).
2. **Entorno:** versión de Python (`python3 --version`), núcleo Linux (`uname -sr`) y tipo de sistema de archivos donde reside el directorio del registro (`df -T <ruta>`).
3. **Secuencia mínima reproducible:** comandos exactos (`init`, `evidencia`, `proponer`, `leer`, `auditar`, `publicar`) usando únicamente **datos sintéticos**.
4. **Resultado esperado frente al obtenido:** código de salida (`0`, `1`, `2`), salida estándar (`stdout`) y error estándar (`stderr`).
5. **Estado del árbol de trabajo:** si el fallo implica vistas o evidencias, indica qué archivos existían en `evidencia/` y hacia dónde apuntaba `vistas/actual`.

## 2. Regla estricta sobre datos privados

- **Nunca** incluyas datos reales, secretos, credenciales, rutas personales ni documentos confidenciales en un reporte de fallo.
- Reemplaza cualquier texto de evidencia o nota por contenido sintético mínimo que reproduzca el mismo tamaño o patrón de fallo.

## 3. Incidencias de integridad o seguridad

Si encuentras un problema que afecte a:

- bypass de inmutabilidad en SQLite o de verificación SHA-256,
- aceptación de eventos malformados o mutación silenciosa bajo el mismo `id`,
- sustitución de vistas ante evidencias corruptas/faltantes, o
- manipulación indebida de enlaces simbólicos o rutas fuera del directorio del registro,

documenta un caso mínimo reproducible con datos sintéticos y remítelo por el canal privado que habilite el titular una vez publicado el repositorio. No publiques exploits ni datos reales en canales abiertos antes de coordinar la revisión.

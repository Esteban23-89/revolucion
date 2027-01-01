# Instrucciones de release (preparación local)

Este documento describe los pasos técnicos para verificar y empaquetar una beta local reproducible. **No** sustituye la revisión legal ni autoriza publicación: antes de publicar o abrir cualquier repositorio remoto, completa primero `docs/LICENCIA_Y_TITULARIDAD_CHECKLIST.md` y obtén aprobación explícita del titular.

## 1. Convención de versión

- Versión actual en preparación: **`0.1.0-beta.7`** (definida en `src/registro/__init__.py` como `__version__`).
- Formato elegido: SemVer para distribución fuente / `zipapp` offline.
- **Alcance de la beta:** los triggers protegen el historial frente a cambios accidentales. El acceso directo de escritura al archivo SQLite permite alterarlo o borrarlo. La auditoría señala triggers ausentes sin actualizar registros previos.
- **Nota sobre `pyproject.toml` y PEP 440:** esta beta no incluye `pyproject.toml` para no inventar ni exigir un backend de construcción externo no disponible offline. Si en una versión futura se adopta distribución Python estándar (wheel/sdist), la sintaxis PEP 440 equivalente a `0.1.0-beta.7` es `0.1.0b7`.

## 2. Comprobaciones locales previas a release (offline)

Ejecutar desde la raíz del repositorio en un entorno Linux limpio, con `TMPDIR` apuntando a un directorio temporal dedicado (por ejemplo, un tmpfs de 16 MiB) y sin acceso a red:

### Paso 1: suite completa contra el paquete fuente

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest discover -s tests -p "test_*.py" -v
```

Criterio: salida `0`, tiempo total inferior a 15 s, salida compacta (< 64 KiB) y sin archivos residuales en el repositorio.

### Paso 2: construcción offline del `zipapp` y verificación de huella

```bash
TMP_DIST="${TMPDIR:-/tmp}/registro-release-check"
mkdir -p "$TMP_DIST"
python3 -B scripts/build_zipapp.py --output "$TMP_DIST/registro.pyz"
sha256sum "$TMP_DIST/registro.pyz" > "$TMP_DIST/SHA256SUMS"
cat "$TMP_DIST/SHA256SUMS"
```

### Paso 3: pruebas de integración y demostración contra el `zipapp`

```bash
python3 -B "$TMP_DIST/registro.pyz" --version
REGISTRO_CLI_PYZ="$TMP_DIST/registro.pyz" PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest discover -s tests -p "test_cli_e2e.py" -v
python3 -B examples/demo.py --escenario obra --pyz "$TMP_DIST/registro.pyz"
python3 -B examples/demo.py --escenario pagos --pyz "$TMP_DIST/registro.pyz"
rm -rf "$TMP_DIST"
```

Criterio: todos los comandos terminan con código `0`, `--version` muestra `registro 0.1.0-beta.7`, y las pruebas de integración acreditan códigos de salida `0`, `1`, `2` y `3` sobre el `.pyz`.

## 3. Verificaciones documentales y de higiene antes de empaquetar

- [ ] `src/registro/__init__.py` (`__version__`), `README.md`, `CHANGELOG.md` y `docs/CONTRATO.md` coinciden en `0.1.0-beta.7`.
- [ ] `CHANGELOG.md` describe exclusivamente cambios reales presentes en el árbol.
- [ ] `docs/LIMITACIONES.md` enumera dependencias de Linux/filesystem, pruebas pendientes, portabilidad e interrupción no acreditadas.
- [ ] No existen archivos temporales, `__pycache__/`, `*.pyc`, `dist/`, bases `.sqlite3` ni datos privados en el árbol fuente.
- [ ] Se completó `docs/LICENCIA_Y_TITULARIDAD_CHECKLIST.md` y el titular añadió explícitamente el archivo `LICENSE` elegido antes de cualquier publicación pública.

## 4. Publicación (solo tras aprobación explícita del titular)

Esta carpeta **no** configura remotos Git, etiquetas ni publicaciones automáticas. Cuando el titular apruebe publicar:

1. Inicializar o preparar el repositorio limpio con historial real (sin commits simulados).
2. Incorporar el archivo `LICENSE` decidido por el titular y completar los canales públicos reales en `docs/REPORTE_DE_FALLOS.md`.
3. Adjuntar en el lanzamiento únicamente el artefacto verificado (`registro.pyz`) junto con su `SHA256SUMS` y notas basadas en `CHANGELOG.md`, manteniendo la etiqueta de pre-lanzamiento (`0.1.0-beta.7`) sin prometer compatibilidad estable ni adopción.

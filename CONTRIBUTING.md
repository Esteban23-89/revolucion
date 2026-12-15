# Guía de contribución y mantenimiento

## Estado de mantenimiento

Este proyecto se encuentra en **beta inicial (`0.1.0-beta.1`)**, en preparación local previa a una eventual publicación abierta.

- No existe acuerdo de nivel de servicio (SLA), calendario fijo de lanzamientos ni compromiso de compatibilidad hacia atrás durante la etapa beta.
- El mantenimiento prioriza correcciones de integridad, fidelidad al contrato documentado, claridad operativa y reproducibilidad offline.
- Este proyecto se distribuye bajo licencia **MIT** ([`LICENSE`](LICENSE), `Copyright (c) 2026 Esteban23-89`). Las contribuciones enviadas se entienden sujetas a la misma licencia.

## Principios técnicos para cambios

1. **Cero dependencias externas en tiempo de ejecución y pruebas:** el núcleo, la CLI, el constructor `zipapp` y la suite de pruebas deben funcionar únicamente con la biblioteca estándar de Python 3 en Linux.
2. **Semántica intacta salvo cambio explícito de contrato:** no alteres la inmutabilidad del historial, la idempotencia por `id`, la verificación SHA-256, la regla de detección de conflictos ni la reconstrucción determinista sin actualizar `docs/CONTRATO.md`, las pruebas y `CHANGELOG.md`.
3. **Sin datos privados ni secretos:** usa exclusivamente datos sintéticos y ficticios en ejemplos, fixtures y pruebas.
4. **Pruebas acotadas y offline:** cualquier prueba añadida debe ejecutarse sin acceso a red, escribir únicamente bajo `TMPDIR` (limpiando temporales al terminar), y mantener la suite completa dentro de 16 MiB en tmpfs, 15 segundos por corrida y menos de 64 KiB de salida estándar.

## Flujo sugerido de cambio local

1. Reproduce el problema o verifica el comportamiento actual con la suite:
   ```bash
   PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest discover -s tests -p "test_*.py" -v
   ```
2. Realiza el cambio mínimo necesario y añade pruebas unitarias o de extremo a extremo que cubran el comportamiento y los códigos de salida (`0`, `1`, `2`).
3. Comprueba también el empaquetado `zipapp` en un directorio temporal:
   ```bash
   TMP_PYZ=$(mktemp -u /tmp/registro-XXXXXX.pyz)
   python3 -B scripts/build_zipapp.py --output "$TMP_PYZ"
   REGISTRO_CLI_PYZ="$TMP_PYZ" PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest discover -s tests -p "test_cli_e2e.py" -v
   rm -f "$TMP_PYZ"
   ```
   *(En entornos con `TMPDIR` controlado, crea el `.pyz` bajo `$TMPDIR` en lugar de `/tmp`.)*
4. Actualiza la documentación afectada (`docs/CONTRATO.md`, `docs/LIMITACIONES.md`, `CHANGELOG.md`) y verifica que no queden archivos temporales ni `__pycache__` en el árbol de trabajo.

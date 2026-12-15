# Checklist de revisión de licencia y titularidad (previo a publicación)

Este checklist está separado deliberadamente de `docs/RELEASE.md`. Su resolución corresponde al **titular del proyecto** antes de hacer público el repositorio o distribuir artefactos.

> **Estado actual:** el fundador confirmó **MIT** y el titular **`Esteban23-89`**. Se incorporó [`LICENSE`](../LICENSE) en la raíz del repositorio y se actualizaron `README.md`, `CONTRIBUTING.md` y `CHANGELOG.md`. Siguen pendientes la revisión de procedencia/higiene y la aprobación final para crear el repositorio público.

## 1. Decisión de licencia

- [x] El fundador eligió MIT para la beta.
- [x] Se ha añadido el archivo `LICENSE` oficial en la raíz del repositorio con el texto íntegro y el aviso de titularidad/año correctos (`Copyright (c) 2026 Esteban23-89`).
- [x] Se ha actualizado la sección **Licencia y titularidad** en `README.md` y la nota correspondiente en `CONTRIBUTING.md` y `CHANGELOG.md` para reflejar la licencia elegida.
- [ ] Si se añaden metadatos futuros (p. ej. `pyproject.toml`), el identificador SPDX coincide exactamente con el archivo `LICENSE`.

## 2. Titularidad y procedencia del código

- [ ] Se ha verificado que el titular posee derechos suficientes sobre todos los archivos de `src/`, `scripts/`, `examples/`, `tests/` y `docs/`.
- [ ] Se ha confirmado que no se copiaron fragmentos de terceros sujetos a licencias o restricciones no documentadas.
- [ ] Se ha confirmado que las dependencias de tiempo de ejecución, construcción y pruebas son únicamente la biblioteca estándar de Python (cero paquetes externos empaquetados o vendidos).

## 3. Higiene de privacidad y separación de contexto interno

- [ ] Revisar todo el repositorio para confirmar ausencia de nombres internos de organización, proyectos privados, expedientes reales o rutas locales del equipo de desarrollo.
- [ ] Confirmar ausencia de cuentas personales, correos inventados, tokens, claves, historiales internos o volcados SQLite reales.
- [ ] Confirmar que `examples/fixtures.json` y `tests/` contienen únicamente escenarios y datos ficticios/sintéticos.
- [ ] Configurar, solo al momento de publicar, las URLs reales del repositorio y los canales reales de reporte de fallos/seguridad en `docs/REPORTE_DE_FALLOS.md`.

## 4. Aprobación final antes de abrir

- [ ] Revisión humana completada por el titular sobre el código final y la documentación de limitaciones (`docs/LIMITACIONES.md`).
- [ ] Aprobación explícita registrada para crear el repositorio público y publicar la beta `0.1.0-beta.1`.

# eWoodX Design-to-Projection & Mosaic Middleware

Interfaz intermedia dentro de `circuloos_eWoodX` que conecta:

```text
Input JSON de Visión (Sensing)          Interfaz Intermedia (este módulo)          Salida de Proyección
──────────────────────────────          ─────────────────────────────────          ────────────────────
• timber_*_measurement.json     ──►  • Importar DXF (escala 1:1 fija)        ──►  • Ventana Proyector (/projector)
• Stream ewoodx.measurement          • Importar PDF / Imagen (escalable)          • Stream live ewoodx.projector
• Escenarios de prueba JSON          • Pan 2D, rotación y "Fijar a tabla"         • Exportación JSON eWoodX
                                     • Modo Mosaico (tiling tipo póster)
                                       con solapamiento y marcas de registro
```

## Ejecución rápida en Windows (`.bat`)

Desde la raíz del repositorio:

- **`launch_design_projector.bat`** — Arranca la interfaz en `http://127.0.0.1:8765` y abre el navegador automáticamente.
- **`launch_design_projector_test.bat`** — Arranca directamente con el **escenario de prueba Mosaico 2×2** (tabla `1,20 × 0,80 m` + diseño DXF 1:1 de `2,20 × 1,30 m`) para evaluar la interfaz sin cámara ni proyector conectados.

También puedes arrancarlo desde terminal:

```bash
python -m projects.ewoodx.entrypoints.design_projector_entrypoint
python -m projects.ewoodx.entrypoints.design_projector_entrypoint --test-scenario mosaic_2x2
```

## Capacidades principales

1. **Input de tabla (JSON eWoodX):**
   - Compatible con el formato nativo de `timber_geometry.py` (tabla simple `contour_mm`/`corners_mm` y formato multi-tabla `timbers[]`), con `projector_runtime/timber_*_measurement.json`, con el stream `ewoodx.measurement` y con JSONs simplificados de medidas (ej. `{"width_m": 1.2, "height_m": 0.8}`).
2. **Importación de diseños:**
   - **DXF (recomendado):** importa entidades CAD (`LINE`, `LWPOLYLINE`, `POLYLINE`, `CIRCLE`, `ARC`, `ELLIPSE`, `SPLINE`, `INSERT`, `POINT`, `TEXT/MTEXT`) con **escala 1:1 bloqueada** (solo permite declarar la unidad CAD de origen `mm/cm/m/in` si el DXF no incluye `$INSUNITS`).
   - **PDF:** extrae tanto vectores como imagen y solicita el factor de escala o el ancho real en mm al importar.
   - **Imágenes (`PNG/JPG/BMP/WEBP/TIF`):** solicita la escala física en mm, ofrece modo alto contraste invertido para proyección sobre madera y permite vectorizar contornos (OpenCV) para transmitirlos por `ewoodx.projector`.
3. **Colocación 2D y Fijación a tabla:**
   - Arrastra el diseño sobre la mesa con el ratón, gira o alinea al ángulo de la tabla detectada y pulsa **Fijar diseño a la tabla** para bloquear su posición respecto a la madera.
4. **Mosaico / Tiling (tipo impresión en póster):**
   - Cuando el diseño supera el tamaño de la tabla o el área proyectable, divide automáticamente el diseño en baldosas (`F1C1`, `F1C2`, ...) con **solapamiento configurable** (`overlap_mm`).
   - Genera **marcas de registro compartidas** (`V1-F1A/B`, `H1-C1A/B`) en coordenadas físicas idénticas entre baldosas adyacentes para realinear la madera o el diseño con precisión milimétrica.
5. **Integración con `circuloos_eWoodX`:**
   - Puede conectarse en directo a `EWoodXStreamHost` (`127.0.0.1:6203`) para recibir `ewoodx.measurement` y publicar `ewoodx.projector` hacia `EWoodXProjectorComposer`.
   - Incluye ventana independiente `/projector` lista para pantalla completa en el proyector como segundo monitor.

## Archivos de prueba locales

En `test_assets/` se incluyen archivos reales listos para arrastrar y soltar en la interfaz:
- `board_1200x800.json`
- `panel_960x620_1to1.dxf`
- `mesa_mosaico_2200x1300_1to1.dxf`
- `plano_1a5.pdf`

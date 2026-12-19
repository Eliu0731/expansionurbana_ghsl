# Crecimiento urbano 1975–2020 · provincias de República Dominicana

[![Abrir en Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/Eliu0731/expansionurbana_ghsl/blob/main/colab_crecimiento_urbano_provincias_rd.ipynb)

Pósters y videos de «luces» que muestran cómo creció la superficie construida de cada provincia de RD entre 1975 y 2020, con datos GHS-BUILT-S del JRC.

## Uso rápido

1. Pulsa **Abrir en Colab**.
2. *Entorno de ejecución → Ejecutar todo*. Se abre un solo panel.
3. Elige la provincia (o Gran Santo Domingo), la salida, las capas y los textos.
4. Pulsa **Generar**. La barra muestra el avance y el archivo se descarga solo al terminar.

No hace falta GPU. La primera vez baja unos 100 MB de GHSL; después usa la caché de la sesión.

## Qué ofrece el panel

| Pestaña | Opciones |
|---|---|
| Provincia y salida | 31 provincias + Distrito Nacional + Gran Santo Domingo · póster PNG, video MP4 o ambos · proyección 2025 y 2030 · cuántos municipios rotular |
| Capas | Pueblos, picos, montañas y ríos, cada uno con su cantidad |
| Títulos | Encabezado, título, subtítulo y alcance |
| Leyendas y datos | Leyendas, sufijos, marca de proyección, norte y unidad de escala |
| Créditos | Dos líneas editables (por defecto con @elisaurysuárez) |

Al cambiar de provincia o activar la proyección, el encabezado y los textos propios de esa unidad se actualizan solos, salvo los que hayas editado a mano.

## Salidas

- Póster PNG 1080×1350 (4:5) con el último año.
- Video MP4 1975→2020 (32 s) o 1975→2030 (38 s), 30 fps, sin audio.
- CSV con la superficie construida por unidad y época, y por municipio en 2020, en `/content/ciudades_rd/salidas`.

## Datos y método

- **Superficie construida:** GHS-BUILT-S R2023A (JRC, 100 m; CC BY 4.0). Es una reconstrucción satelital modelada, no un catastro. Los años intermedios del video se interpolan entre épocas. 2025 y 2030 son proyecciones del JRC, y el mapa las marca como tales.
- **Límites:** geoBoundaries DOM ADM0/ADM2 (CC BY 4.0), agrupados por provincia con los atributos de GADM 4.1; Haití como contexto oeste.
- **Pueblos, picos y montañas:** nombres y posiciones de GeoNames. La altura de cada pico sale del DEM Terrarium (AWS Open Data): el punto más alto a menos de 1 km. Nunca se usa la altura de GeoNames.
- **Ríos:** trazos de OpenStreetMap (ODbL) vía Overpass.
- Si una fuente de las capas no responde, el mapa sale sin esa capa y el panel lo avisa.

## Archivos

- `colab_crecimiento_urbano_provincias_rd.ipynb`: cuaderno de Colab (instalar y abrir el panel).
- `panel_crecimiento.py`: el panel.
- `crecimiento_urbano.py`: descarga, estadísticas y render.
- `capas_rd.py`: pueblos, picos, montañas, ríos y alturas del DEM.

Uso sin panel:

```python
import crecimiento_urbano as cu
cu.generar_salida("Santiago", "posters", capas={"pueblos": 8, "picos": 4}, proyeccion=False)
```

@elisaurysuárez | Inspirado en Milos Popovic

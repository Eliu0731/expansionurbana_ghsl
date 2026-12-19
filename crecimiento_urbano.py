"""Motor de los pósters y videos de crecimiento urbano por provincia de RD.

Superficie construida GHS-BUILT-S R2023A (JRC, 100 m), épocas 1975–2020 y,
si se pide, la proyección del JRC para 2025 y 2030.

Uso típico (lo hace el panel):
    import crecimiento_urbano as cu
    cu.preparar()                                    # descarga y estadísticas
    rutas = cu.generar_salida("Santiago", "posters")
"""
from __future__ import annotations

import csv
import gc
import json
import math
import os
import shutil
import subprocess
import time
import unicodedata
import urllib.request
import warnings
import zipfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from scipy.ndimage import gaussian_filter

import rasterio
from rasterio.enums import Resampling
from rasterio.features import rasterize
from rasterio.transform import from_origin
from rasterio.warp import reproject, transform_bounds
from rasterio.windows import Window, from_bounds

from shapely import transform as shp_transform
from shapely.geometry import Point, box, shape
from shapely.ops import unary_union
from shapely.prepared import prep
from pyproj import Transformer

import capas_rd

warnings.filterwarnings("ignore", category=DeprecationWarning)

# ============================================================
# 1) Configuración
# ============================================================
# En Colab: /content/ciudades_rd. Localmente se puede cambiar con RD_CIUDADES_DIR.
BASE = Path(os.environ.get("RD_CIUDADES_DIR", "/content/ciudades_rd")).expanduser()
CACHE = BASE / "cache"
OUT = BASE / "salidas"
GHSL_DIR = CACHE / "ghsl"
GEOB_DIR = CACHE / "geoboundaries"
GADM_DIR = CACHE / "gadm"
FONTS_DIR = CACHE / "fonts"
CAPAS_DIR = CACHE / "capas"

INCLUIR_GRAN_SANTO_DOMINGO = True

# --- Textos por defecto (todos se pueden cambiar en el panel) ---
TITULO_DEFECTO = "Medio siglo de concreto"
TITULO_DEFECTO_PROY = "Concreto hacia 2030"
SUBTITULO_DEFECTO = "Cómo creció la superficie construida"
SUBTITULO_DEFECTO_PROY = "Cómo creció la superficie construida y cómo podría crecer"
LEYENDA_SUPERFICIE = "superficie construida"
SUFIJO_AREA = "km² construidos"
SUFIJO_CRECIMIENTO = "desde 1975"
ETIQUETA_NORTE = "N"
UNIDAD_ESCALA = "km"
ETIQUETA_PROYECCION = "proyección JRC"
AUTOR = "@elisaurysuárez"
CREDITO_1 = (
    "Datos: JRC GHS-BUILT-S R2023A (CC BY 4.0) · Límites: geoBoundaries DOM "
    "(CC BY 4.0) y © OpenStreetMap contributors (ODbL) para Haití"
)
CREDITO_2 = (
    f"{AUTOR} | Inspirado en Milos Popovic · Proyección UTM 19N · "
    "Interpolación lineal entre épocas"
)
CREDITO_CAPAS = {
    "pueblos": ["GeoNames (CC BY 4.0)"],
    "picos": ["GeoNames (CC BY 4.0)", "alturas del DEM Terrarium (AWS)"],
    "montanas": ["GeoNames (CC BY 4.0)"],
    "rios": ["ríos © OpenStreetMap (ODbL)"],
}

# --- Video (los pósters siempre son el fotograma final) ---
VIDEO_FPS = 30
VIDEO_DURACION = 32.0       # segundos con 1975–2020
VIDEO_DURACION_PROY = 38.0  # segundos con 1975–2030
VIDEO_CRF = 14              # calidad H.264 (menor = más calidad)
MAX_ETIQUETAS = 6           # municipios etiquetados por provincia
MAX_ETIQUETAS_GRAN_SD = 8   # para Gran Santo Domingo

# --- Capas opcionales (cantidad de etiquetas por defecto) ---
CAPAS_DEFECTO = {"pueblos": 8, "picos": 4, "montanas": 4, "rios": 4}

# --- Datos ---
ANIOS_HIST = list(range(1975, 2021, 5))
ANIOS_PROY = [2025, 2030]
ANIO_INICIAL, ANIO_ULTIMO_REAL = 1975, 2020
TILES = ("R7_C11", "R7_C12")   # juntas cubren RD y el contexto oeste
TILE_RD = "R7_C12"             # toda RD cae en esta tesela
CRS_NATIVO = "ESRI:54009"
CRS_MAPA = "EPSG:32619"

GHSL_URL = (
    "https://jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/GHSL/"
    "GHS_BUILT_S_GLOBE_R2023A/GHS_BUILT_S_E{year}_GLOBE_R2023A_54009_100/"
    "V1-0/tiles/GHS_BUILT_S_E{year}_GLOBE_R2023A_54009_100_V1_0_{tile}.zip"
)
GB_SNAPSHOT = (
    "https://www.geoboundaries.org/data/snapshots/"
    "1c423398df24ddf6e730b116567d2181c9782778d0459c3f3b76ca2f9f12b6bc/gbOpen/DOM/"
)
GEO_ADM0_URL = GB_SNAPSHOT + "ADM0/geoBoundaries-DOM-ADM0.geojson"
GEO_ADM2_URL = GB_SNAPSHOT + "ADM2/geoBoundaries-DOM-ADM2.geojson"
GEO_HTI_ADM0_URL = GB_SNAPSHOT.replace("/DOM/", "/HTI/") + "ADM0/geoBoundaries-HTI-ADM0.geojson"
GADM_DOM2_URL = "https://geodata.ucdavis.edu/gadm/gadm4.1/json/gadm41_DOM_2.json.zip"
FONT_URLS = {
    "playfair.ttf": "https://raw.githubusercontent.com/google/fonts/main/ofl/playfairdisplay/PlayfairDisplay%5Bwght%5D.ttf",
    "playfair-italic.ttf": "https://raw.githubusercontent.com/google/fonts/main/ofl/playfairdisplay/PlayfairDisplay-Italic%5Bwght%5D.ttf",
    "inter.ttf": "https://raw.githubusercontent.com/google/fonts/main/ofl/inter/Inter%5Bopsz%2Cwght%5D.ttf",
    "inter-italic.ttf": "https://raw.githubusercontent.com/google/fonts/main/ofl/inter/Inter-Italic%5Bopsz%2Cwght%5D.ttf",
}
GEO_ADM0 = GEOB_DIR / "geoBoundaries-DOM-ADM0.geojson"
GEO_ADM2 = GEOB_DIR / "geoBoundaries-DOM-ADM2.geojson"
GEO_HTI_ADM0 = GEOB_DIR / "geoBoundaries-HTI-ADM0.geojson"
GADM_DOM2 = GADM_DIR / "gadm41_DOM_2.json"
FONT_PLAYFAIR = FONTS_DIR / "playfair.ttf"
FONT_PLAYFAIR_ITAL = FONTS_DIR / "playfair-italic.ttf"
FONT_INTER = FONTS_DIR / "inter.ttf"
FONT_INTER_ITAL = FONTS_DIR / "inter-italic.ttf"

# --- Nombres de provincias ---
# Clave = NAME_1 en GADM 4.1 (sin espacios); valor = nombre para mostrar.
PROVINCIAS_GADM = {
    "Azua": "Azua",
    "Bahoruco": "Bahoruco",
    "Barahona": "Barahona",
    "Dajabón": "Dajabón",
    "DistritoNacional": "Distrito Nacional",
    "Duarte": "Duarte",
    "ElSeybo": "El Seibo",
    "Espaillat": "Espaillat",
    "HatoMayor": "Hato Mayor",
    "Independencia": "Independencia",
    "LaAltagracia": "La Altagracia",
    "LaEstrelleta": "Elías Piña",
    "LaRomana": "La Romana",
    "LaVega": "La Vega",
    "MaríaTrinidadSánchez": "María Trinidad Sánchez",
    "MonseñorNouel": "Monseñor Nouel",
    "MonteCristi": "Monte Cristi",
    "MontePlata": "Monte Plata",
    "Pedernales": "Pedernales",
    "Peravia": "Peravia",
    "PuertoPlata": "Puerto Plata",
    "Salcedo": "Hermanas Mirabal",
    "Samaná": "Samaná",
    "SanCristóbal": "San Cristóbal",
    "SanJosédeOcoa": "San José de Ocoa",
    "SanJuan": "San Juan",
    "SanPedrodeMacorís": "San Pedro de Macorís",
    "SánchezRamírez": "Sánchez Ramírez",
    "Santiago": "Santiago",
    "SantiagoRodríguez": "Santiago Rodríguez",
    "SantoDomingo": "Santo Domingo",
    "Valverde": "Valverde",
}
GRAN_SD = "Gran Santo Domingo"
GRAN_SD_KEYS = ("DistritoNacional", "SantoDomingo")
ALIAS_MUNICIPIO = {"Guerra": "San Antonio de Guerra"}

# --- Estilo del mapa ---
W, H = 1080, 1350
OUTSIDE_WEIGHT = 0.28
C_OCEAN = np.array([9, 21, 39], np.float32) / 255
C_LAND_OUT = np.array([3, 8, 15], np.float32) / 255
C_LAND_IN = np.array([5, 11, 19], np.float32) / 255
C_RIO = np.array([58, 104, 150], np.float32) / 255
COL_TITLE = (237, 236, 229)
COL_SUB = (166, 179, 194)
COL_HEAD = (197, 190, 173)
COL_YEAR = (241, 238, 229)
COL_AREA = (231, 226, 212)
COL_GOLD = (233, 185, 105)
COL_LABEL = (239, 239, 233)
COL_LABEL_2 = (214, 214, 206)
COL_MONTE = (196, 186, 160)
COL_RIO_TXT = (132, 178, 222)
COL_HALO = (3, 8, 15, 238)
COL_CREDIT = (104, 122, 143)
COL_CONTOUR_STUDY = (246, 233, 200)

LIGHT_STOPS = np.array([0.0, 0.06, 0.15, 0.28, 0.45, 0.64, 0.82, 0.94, 1.0])
LIGHT_COLS = np.array(
    [
        [0.000, 0.000, 0.000],
        [0.020, 0.014, 0.007],
        [0.085, 0.060, 0.030],
        [0.215, 0.165, 0.090],
        [0.470, 0.365, 0.205],
        [0.730, 0.585, 0.355],
        [0.900, 0.785, 0.530],
        [0.972, 0.900, 0.720],
        [1.000, 0.970, 0.870],
    ],
    dtype=np.float32,
)

# --- Layout del póster / video ---
FIT_X0, FIT_X1, FIT_Y0, FIT_Y1 = 60.0, 1020.0, 620.0, 1140.0
FIT_CX, FIT_CY = 540.0, 880.0
MIN_MAP_WIDTH_M = 70_000.0
GRID_SCALE = 2  # la rejilla UTM se renderiza al doble para suavizar
SAFE_LABEL_TOP, SAFE_LABEL_BOTTOM = 580.0, 1228.0
SAFE_LABEL_LEFT, SAFE_LABEL_RIGHT = 40.0, 1040.0
ANIM_START = 1.2
FINAL_HOLD = 2.6


def _nada(_f, _t=""):
    return None


# ============================================================
# 2) Unidades (sin datos: el panel las lista antes de descargar)
# ============================================================
def normalizar(texto: str) -> str:
    t = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode("ascii")
    return "".join(c for c in t.lower() if c.isalnum())


def slugificar(texto: str) -> str:
    t = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode("ascii")
    t = "".join(c if c.isalnum() else "_" for c in t.lower())
    return "_".join(x for x in t.split("_") if x)


def info_unidad(nombre: str) -> dict:
    """Tipo, alcance y leyenda de una unidad, sin geometría."""
    if nombre == GRAN_SD:
        return {"nombre": nombre, "tipo": "custom", "keys": GRAN_SD_KEYS,
                "scope": "Distrito Nacional + provincia de Santo Domingo",
                "leyenda_limite": "límite de Gran Santo Domingo"}
    key = next(k for k, v in PROVINCIAS_GADM.items() if v == nombre)
    if nombre == "Distrito Nacional":
        return {"nombre": nombre, "tipo": "distrito", "keys": (key,),
                "scope": "Distrito Nacional", "leyenda_limite": "límite del Distrito Nacional"}
    return {"nombre": nombre, "tipo": "provincia", "keys": (key,),
            "scope": f"Provincia de {nombre}", "leyenda_limite": "límite de la provincia"}


def nombres_unidades() -> list[str]:
    nombres = sorted(PROVINCIAS_GADM.values())
    if INCLUIR_GRAN_SANTO_DOMINGO:
        nombres.append(GRAN_SD)
    return sorted(nombres)


def anio_final(proyeccion: bool) -> int:
    return ANIOS_PROY[-1] if proyeccion else ANIO_ULTIMO_REAL


def anios_serie(proyeccion: bool) -> list[int]:
    return ANIOS_HIST + (ANIOS_PROY if proyeccion else [])


def textos_por_defecto(nombre_o_unidad, proyeccion: bool = False) -> dict:
    nombre = nombre_o_unidad if isinstance(nombre_o_unidad, str) else nombre_o_unidad["nombre"]
    info = info_unidad(nombre)
    fin = anio_final(proyeccion)
    return {
        "header": f"{nombre.upper()} · {ANIO_INICIAL}–{fin}",
        "title": TITULO_DEFECTO_PROY if proyeccion else TITULO_DEFECTO,
        "subtitle": SUBTITULO_DEFECTO_PROY if proyeccion else SUBTITULO_DEFECTO,
        "scope": info["scope"],
        "legend_layer": LEYENDA_SUPERFICIE,
        "legend_boundary": info["leyenda_limite"],
        "area_suffix": SUFIJO_AREA,
        "growth_suffix": SUFIJO_CRECIMIENTO,
        "projection_tag": ETIQUETA_PROYECCION,
        "credit1": CREDITO_1,
        "credit2": CREDITO_2,
        "north": ETIQUETA_NORTE,
        "scale_unit": UNIDAD_ESCALA,
    }


def max_etiquetas_por_defecto(nombre: str) -> int:
    return MAX_ETIQUETAS_GRAN_SD if nombre == GRAN_SD else MAX_ETIQUETAS


# ============================================================
# 3) Descarga de datos (con caché)
# ============================================================
def descargar(url: str, destino: Path, timeout: int = 180) -> Path:
    """Descarga un archivo a destino; si ya existe, no lo vuelve a bajar."""
    destino = Path(destino)
    destino.parent.mkdir(parents=True, exist_ok=True)
    if destino.exists() and destino.stat().st_size > 0:
        return destino
    tmp = destino.with_suffix(destino.suffix + ".part")
    for intento in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (ciudades-rd-colab)"})
            with urllib.request.urlopen(req, timeout=timeout) as resp, open(tmp, "wb") as fh:
                shutil.copyfileobj(resp, fh)
            os.replace(tmp, destino)
            return destino
        except Exception:
            if intento == 2:
                raise
            time.sleep(2 * (intento + 1))
    raise RuntimeError(f"No se pudo descargar {url}")


def ruta_tesela(year: int, tile: str) -> Path:
    return GHSL_DIR / f"{year}_{tile}" / f"GHS_BUILT_S_E{year}_GLOBE_R2023A_54009_100_V1_0_{tile}.tif"


def _descargar_base(progreso=_nada) -> None:
    for d in (CACHE, OUT, GHSL_DIR, GEOB_DIR, GADM_DIR, FONTS_DIR, CAPAS_DIR):
        d.mkdir(parents=True, exist_ok=True)
    progreso(0.0, "Límites (geoBoundaries)")
    descargar(GEO_ADM0_URL, GEO_ADM0)
    descargar(GEO_ADM2_URL, GEO_ADM2)
    descargar(GEO_HTI_ADM0_URL, GEO_HTI_ADM0)
    progreso(0.4, "Provincias (GADM)")
    if not GADM_DOM2.exists():
        zpath = descargar(GADM_DOM2_URL, GADM_DIR / "gadm41_DOM_2.json.zip")
        with zipfile.ZipFile(zpath) as zf:
            zf.extractall(GADM_DIR)
    progreso(0.7, "Tipografías")
    for nombre, url in FONT_URLS.items():
        descargar(url, FONTS_DIR / nombre)
    progreso(1.0, "Base lista")


def _descargar_ghsl(anios, progreso=_nada) -> None:
    pendientes = [(y, t) for y in anios for t in TILES if not ruta_tesela(y, t).exists()]
    for i, (year, tile) in enumerate(pendientes):
        progreso(i / max(1, len(pendientes)), f"GHSL {year} · {tile} ({i + 1}/{len(pendientes)})")
        zpath = GHSL_DIR / f"{year}_{tile}.zip"
        descargar(GHSL_URL.format(year=year, tile=tile), zpath)
        with zipfile.ZipFile(zpath) as zf:
            zf.extractall(GHSL_DIR / f"{year}_{tile}")
        if not ruta_tesela(year, tile).exists():
            raise FileNotFoundError(f"No apareció {ruta_tesela(year, tile)} tras descomprimir {zpath}")
        zpath.unlink(missing_ok=True)  # el .zip ya no hace falta
    progreso(1.0, "GHSL listo")


# ============================================================
# 4) Límites, municipios y unidades territoriales
# ============================================================
MUNICIPIOS: list[dict] = []
UNIDADES_BASE: list[dict] = []
UNIDADES: list[dict] = []
UNIDADES_POR_NOMBRE: dict[str, dict] = {}
STATS: dict[str, dict[int, float]] = {}   # unidad -> {año: km²}
DOM0_UTM = HTI0_UTM = None
COSTA_RINGS_UTM: list = []
_UTM_TR = Transformer.from_crs("EPSG:4326", CRS_MAPA, always_xy=True)
_UTM_INV = Transformer.from_crs(CRS_MAPA, "EPSG:4326", always_xy=True)
_MOLL_TR = Transformer.from_crs("EPSG:4326", CRS_NATIVO, always_xy=True)


def transformar_geometria(geometria, transformer):
    def f(coords):
        x, y = transformer.transform(coords[:, 0], coords[:, 1])
        return np.column_stack([x, y])

    g = shp_transform(geometria, f)
    if not g.is_valid:
        g = g.buffer(0)
    return g


def anillos_de_geometria(geom) -> list[list[list[float]]]:
    """Todos los anillos (exteriores e interiores) de una geometría."""
    if geom is None or geom.is_empty:
        return []
    if geom.geom_type == "Polygon":
        polys = [geom]
    elif geom.geom_type == "MultiPolygon":
        polys = list(geom.geoms)
    elif geom.geom_type == "GeometryCollection":
        out = []
        for part in geom.geoms:
            out.extend(anillos_de_geometria(part))
        return out
    else:
        return []
    out = []
    for poly in polys:
        for ring in [poly.exterior, *poly.interiors]:
            out.append([[float(x), float(y)] for x, y in ring.coords])
    return out


def _crear_unidad(nombre, keys, munis_por_key) -> dict:
    info = info_unidad(nombre)
    munis = []
    for k in keys:
        munis.extend(munis_por_key.get(k, []))
    if not munis:
        raise ValueError(f"Sin municipios para {nombre} ({keys})")
    g_utm = unary_union([m["geom_utm"] for m in munis])
    g_moll = unary_union([m["geom_moll"] for m in munis])
    return {
        **info,
        "slug": slugificar(nombre),
        "keys": tuple(keys),
        "municipios": sorted(munis, key=lambda m: m["nombre"]),
        "geom_utm": g_utm,
        "geom_moll": g_moll,
        "rings_utm": anillos_de_geometria(g_utm),
        "bbox_utm": tuple(g_utm.bounds),
    }


def _cargar_limites() -> None:
    global DOM0_UTM, HTI0_UTM, COSTA_RINGS_UTM
    geo0 = json.loads(GEO_ADM0.read_text(encoding="utf-8"))
    DOM0_UTM = transformar_geometria(shape(geo0["features"][0]["geometry"]), _UTM_TR)
    geo_hti = json.loads(GEO_HTI_ADM0.read_text(encoding="utf-8"))
    HTI0_UTM = transformar_geometria(shape(geo_hti["features"][0]["geometry"]), _UTM_TR)
    COSTA_RINGS_UTM = anillos_de_geometria(DOM0_UTM) + anillos_de_geometria(HTI0_UTM)

    # Geometría de municipios: geoBoundaries ADM2; provincia: atributos GADM 4.1.
    gadm = json.loads(GADM_DOM2.read_text(encoding="utf-8"))
    prov_of = {normalizar(f["properties"]["NAME_2"].strip()): f["properties"]["NAME_1"].strip()
               for f in gadm["features"]}
    geo2 = json.loads(GEO_ADM2.read_text(encoding="utf-8"))
    MUNICIPIOS.clear()
    munis_por_key: dict[str, list[dict]] = {k: [] for k in PROVINCIAS_GADM}
    for i, f in enumerate(geo2["features"]):
        original = f["properties"]["shapeName"].strip()
        key = prov_of.get(normalizar(original))
        if key is None or key not in PROVINCIAS_GADM:
            raise ValueError(f"Municipio sin provincia GADM: {original}")
        g_wgs = shape(f["geometry"])
        g_utm = transformar_geometria(g_wgs, _UTM_TR)
        rec = {
            "id": i,
            "nombre": ALIAS_MUNICIPIO.get(original, original),
            "prov_key": key,
            "geom_utm": g_utm,
            "geom_moll": transformar_geometria(g_wgs, _MOLL_TR),
            "rings_utm": anillos_de_geometria(g_utm),
        }
        MUNICIPIOS.append(rec)
        munis_por_key[key].append(rec)
    if len({m["prov_key"] for m in MUNICIPIOS}) != 32:
        raise ValueError("Se esperaban 32 provincias en los municipios")

    UNIDADES_BASE.clear()
    for key, nombre in sorted(PROVINCIAS_GADM.items(), key=lambda kv: kv[1]):
        UNIDADES_BASE.append(_crear_unidad(nombre, [key], munis_por_key))
    UNIDADES.clear()
    UNIDADES.extend(UNIDADES_BASE)
    if INCLUIR_GRAN_SANTO_DOMINGO:
        UNIDADES.append(_crear_unidad(GRAN_SD, list(GRAN_SD_KEYS), munis_por_key))
    UNIDADES_POR_NOMBRE.clear()
    UNIDADES_POR_NOMBRE.update({u["nombre"]: u for u in UNIDADES})
    UNIDADES_POR_NOMBRE.update({normalizar(u["nombre"]): u for u in UNIDADES})


def unidad(nombre_o_unidad) -> dict:
    if isinstance(nombre_o_unidad, dict):
        return nombre_o_unidad
    u = UNIDADES_POR_NOMBRE.get(nombre_o_unidad) or UNIDADES_POR_NOMBRE.get(normalizar(nombre_o_unidad))
    if u is None:
        raise ValueError(f"Unidad desconocida: {nombre_o_unidad!r}. Opciones: {', '.join(nombres_unidades())}")
    return u


# ============================================================
# 5) Superficie construida por unidad (rejilla nativa Mollweide, 100 m)
# ============================================================
# GHS-BUILT-S guarda m² construidos por celda; la suma / 1e6 da km².
_RASTERS: dict = {}


def _rasters_de_etiquetas():
    if _RASTERS:
        return _RASTERS
    with rasterio.open(ruta_tesela(ANIO_ULTIMO_REAL, TILE_RD)) as ds:
        vals = [u["geom_moll"].bounds for u in UNIDADES]
        win = from_bounds(min(b[0] for b in vals) - 500, min(b[1] for b in vals) - 500,
                          max(b[2] for b in vals) + 500, max(b[3] for b in vals) + 500, ds.transform)
        win = win.round_offsets().round_lengths().intersection(Window(0, 0, ds.width, ds.height))
        tr = ds.window_transform(win)
    shp = (int(win.height), int(win.width))
    _RASTERS["win"] = win
    _RASTERS["base"] = rasterize([(u["geom_moll"], i + 1) for i, u in enumerate(UNIDADES_BASE)],
                                 out_shape=shp, transform=tr, fill=0, dtype="uint8")
    _RASTERS["gran_sd"] = None
    if GRAN_SD in UNIDADES_POR_NOMBRE:
        _RASTERS["gran_sd"] = rasterize([(UNIDADES_POR_NOMBRE[GRAN_SD]["geom_moll"], 1)],
                                        out_shape=shp, transform=tr, fill=0, dtype="uint8")
    _RASTERS["muni"] = rasterize([(m["geom_moll"], m["id"] + 1) for m in MUNICIPIOS],
                                 out_shape=shp, transform=tr, fill=0, dtype="uint16")
    return _RASTERS


def _calcular_stats(anios, progreso=_nada) -> None:
    faltan = [y for y in anios if any(y not in STATS.get(u["nombre"], {}) for u in UNIDADES)]
    if not faltan:
        return
    r = _rasters_de_etiquetas()
    for u in UNIDADES:
        STATS.setdefault(u["nombre"], {})
    for i, year in enumerate(faltan):
        progreso(i / len(faltan), f"Superficie construida {year}")
        with rasterio.open(ruta_tesela(year, TILE_RD)) as ds:
            raw = ds.read(1, window=r["win"])
            nod = ds.nodata if ds.nodata is not None else 65535
        data = np.where(raw == nod, 0, raw).astype(np.float64)
        sumas = np.bincount(r["base"].ravel(), weights=data.ravel(), minlength=len(UNIDADES_BASE) + 1)
        for j, u in enumerate(UNIDADES_BASE):
            STATS[u["nombre"]][year] = sumas[j + 1] / 1e6
        if r["gran_sd"] is not None:
            STATS[GRAN_SD][year] = float(data[r["gran_sd"] > 0].sum()) / 1e6
        if year == ANIO_ULTIMO_REAL:
            msum = np.bincount(r["muni"].ravel(), weights=data.ravel(), minlength=len(MUNICIPIOS) + 1)
            for m in MUNICIPIOS:
                m["area_2020"] = float(msum[m["id"] + 1]) / 1e6
    _escribir_csv()
    progreso(1.0, "Estadísticas listas")


def _escribir_csv() -> None:
    anios = sorted({y for d in STATS.values() for y in d})
    ruta = OUT / "superficie_construida_por_unidad.csv"
    with ruta.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["unidad"] + [f"{y}{' (proy.)' if y > ANIO_ULTIMO_REAL else ''}" for y in anios]
                   + ["crecimiento_1975_2020_pct"])
        for u in UNIDADES:
            d = STATS[u["nombre"]]
            v0, v1 = d.get(ANIO_INICIAL, 0), d.get(ANIO_ULTIMO_REAL, 0)
            g = (v1 / v0 - 1) * 100 if v0 > 0 else float("nan")
            w.writerow([u["nombre"]] + [f"{d.get(y, float('nan')):.2f}" for y in anios] + [f"{g:.1f}"])
    if any("area_2020" in m for m in MUNICIPIOS):
        with (OUT / "municipios_superficie_construida_2020.csv").open("w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh)
            w.writerow(["provincia", "municipio", "superficie_construida_2020_km2"])
            for m in sorted(MUNICIPIOS, key=lambda x: (PROVINCIAS_GADM[x["prov_key"]], x["nombre"])):
                w.writerow([PROVINCIAS_GADM[m["prov_key"]], m["nombre"], f"{m.get('area_2020', 0):.2f}"])


def preparar(proyeccion: bool = False, progreso=_nada) -> None:
    """Descarga lo necesario, carga límites y calcula estadísticas. Idempotente."""
    anios = anios_serie(proyeccion)
    _descargar_base(lambda f, t: progreso(0.05 * f, t))
    _descargar_ghsl(anios, lambda f, t: progreso(0.05 + 0.65 * f, t))
    if not UNIDADES:
        progreso(0.72, "Cargando límites y municipios")
        _cargar_limites()
    _calcular_stats(anios, lambda f, t: progreso(0.80 + 0.20 * f, t))
    progreso(1.0, "Datos listos")


# ============================================================
# 6) Render
# ============================================================
try:
    from imageio_ffmpeg import get_ffmpeg_exe as _get_ffmpeg_exe
except Exception:  # noqa: BLE001
    _get_ffmpeg_exe = None


def ffmpeg_exe() -> str:
    env = os.environ.get("FFMPEG_BIN")
    if env and Path(env).exists():
        return env
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    if _get_ffmpeg_exe is not None:
        return _get_ffmpeg_exe()
    raise RuntimeError("No se encontró ffmpeg; instala imageio-ffmpeg o apt-get install ffmpeg.")


_FUENTES: dict = {}


def fuente(tipo: str, size: int, weight: int = 400) -> ImageFont.FreeTypeFont:
    k = (tipo, size, weight)
    if k in _FUENTES:
        return _FUENTES[k]
    if tipo in ("serif", "serifitalic"):
        f = ImageFont.truetype(str(FONT_PLAYFAIR if tipo == "serif" else FONT_PLAYFAIR_ITAL), size)
        f.set_variation_by_axes([weight])
    else:
        ruta = FONT_INTER_ITAL if (tipo == "sansitalic" and FONT_INTER_ITAL.exists()) else FONT_INTER
        f = ImageFont.truetype(str(ruta), size)
        f.set_variation_by_axes([32 if size >= 28 else 18, weight])
    _FUENTES[k] = f
    return f


def espaciado(draw, x, y, texto, fnt, fill, spacing=0.0, anchor="l",
              stroke_width=0, stroke_fill=None) -> float:
    anchos = [fnt.getlength(ch) for ch in texto]
    total = sum(anchos) + spacing * (len(texto) - 1)
    if anchor == "c":
        x -= total / 2
    elif anchor == "r":
        x -= total
    for ch, ancho in zip(texto, anchos):
        draw.text((x, y), ch, font=fnt, fill=fill, anchor="ls",
                  stroke_width=stroke_width, stroke_fill=stroke_fill)
        x += ancho + spacing
    return total


def _a_pantalla(arr: np.ndarray, size=(W, H)) -> np.ndarray:
    im = Image.fromarray(arr.astype(np.float32), "F").resize(size, Image.LANCZOS)
    return np.asarray(im, dtype=np.float32)


def _leer_ghsl_nativo(year: int, bounds, tiles=TILES):
    """Mosaico GHS-BUILT-S en la rejilla nativa (m² por celda; 0 fuera)."""
    res = 100.0
    x0 = math.floor(bounds[0] / res) * res
    y0 = math.floor(bounds[1] / res) * res
    x1 = math.ceil(bounds[2] / res) * res
    y1 = math.ceil(bounds[3] / res) * res
    gw, gh = int(round((x1 - x0) / res)), int(round((y1 - y0) / res))
    datos = np.zeros((max(gh, 0), max(gw, 0)), np.float32)
    if gw <= 0 or gh <= 0:
        return datos, from_origin(x0, y1, res, res)
    for tile in tiles:
        path = ruta_tesela(year, tile)
        if not path.exists():
            continue
        with rasterio.open(path) as ds:
            ix0, ix1 = max(x0, ds.bounds.left), min(x1, ds.bounds.right)
            iy0, iy1 = max(y0, ds.bounds.bottom), min(y1, ds.bounds.top)
            if ix1 <= ix0 or iy1 <= iy0:
                continue
            win = from_bounds(ix0, iy0, ix1, iy1, ds.transform)
            win = win.round_offsets().round_lengths().intersection(Window(0, 0, ds.width, ds.height))
            if win.width <= 0 or win.height <= 0:
                continue
            arr = ds.read(1, window=win)
            wtr = ds.window_transform(win)
            col = int(round((wtr.c - x0) / res))
            row = int(round((y1 - wtr.f) / res))
            rr, cc = min(arr.shape[0], gh - row), min(arr.shape[1], gw - col)
            if rr <= 0 or cc <= 0:
                continue
            datos[row:row + rr, col:col + cc] = arr[:rr, :cc]
    datos[datos == 65535] = 0
    return datos, from_origin(x0, y1, res, res)


def extension_de_la_unidad(unit):
    """Escala y extensión UTM (4:5) para que la unidad quede en la caja FIT."""
    x0, y0, x1, y1 = unit["bbox_utm"]
    bw, bh = max(x1 - x0, 1.0), max(y1 - y0, 1.0)
    escala = min((FIT_X1 - FIT_X0) / bw, (FIT_Y1 - FIT_Y0) / bh)  # píxeles por metro
    escala = min(escala, W / MIN_MAP_WIDTH_M)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    minx = cx - FIT_CX / escala
    maxy = cy + FIT_CY / escala
    return escala, (minx, maxy - H / escala, minx + W / escala, maxy)


def _luz_desde_fraccion(f_s, land_s, study_s):
    peso = OUTSIDE_WEIGHT + (1.0 - OUTSIDE_WEIGHT) * np.clip(study_s, 0, 1)
    fw = np.clip(f_s, 0, 1) * np.clip(land_s, 0, 1) * peso
    energia = (
        0.95 * np.power(fw, 1.15)
        + 0.15 * gaussian_filter(fw, 1.5)
        + 0.10 * gaussian_filter(fw, 5.0)
        + 0.07 * gaussian_filter(fw, 16.0)
        + 0.04 * gaussian_filter(fw, 36.0)
    )
    e = 1.0 - np.exp(-2.9 * energia)
    rgb = np.stack([np.interp(e, LIGHT_STOPS, LIGHT_COLS[:, c]) for c in range(3)], axis=-1)
    return rgb.astype(np.float32)


def _base_rgb(land_s, study_s):
    land = np.clip(land_s, 0, 1)
    study = np.clip(study_s, 0, 1)
    base = np.zeros((H, W, 3), np.float32)
    base += C_OCEAN[None, None, :] * (1 - land[..., None])
    base += (C_LAND_OUT[None, None, :] * (1 - study[..., None])
             + C_LAND_IN[None, None, :] * study[..., None]) * land[..., None]
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    mar = np.clip(yy / H, 0, 1) * 0.018
    base[..., 2] += mar * (1 - land)
    base[..., 1] += mar * 0.55 * (1 - land)
    r = np.sqrt(((xx - W * 0.5) / (W * 0.62)) ** 2 + ((yy - H * 0.52) / (H * 0.62)) ** 2)
    base *= (1.0 - 0.22 * np.clip((r - 0.55) / 0.45, 0, 1))[..., None]
    return base


# ------------------------------------------------------------
# Colocación de etiquetas (sin choques entre ninguna capa)
# ------------------------------------------------------------
CAND_LADO = [
    (0, -34, "c"), (0, 44, "c"), (18, 0, "l"), (-18, 0, "r"),
    (22, -30, "l"), (-22, -30, "r"), (22, 38, "l"), (-22, 38, "r"),
    (0, -64, "c"), (0, 74, "c"), (44, -10, "l"), (-44, -10, "r"),
    (40, -52, "l"), (-40, -52, "r"), (40, 58, "l"), (-40, 58, "r"),
    (0, -96, "c"), (0, 106, "c"), (70, -10, "l"), (-70, -10, "r"),
]
CAND_CERCA = [(0, -12, "c"), (0, 22, "c"), (10, 5, "l"), (-10, 5, "r"),
              (12, -10, "l"), (-12, -10, "r"), (12, 20, "l"), (-12, 20, "r")]
CAND_SOBRE = [(0, 6, "c"), (0, -10, "c"), (0, 22, "c"), (16, 6, "l"), (-16, 6, "r")]


class Colocador:
    """Coloca etiquetas evitando otras etiquetas, puntos y los bordes del póster."""

    def __init__(self):
        self.cajas: list[tuple] = []
        self.fijos: list[tuple] = []   # puntos de etiquetas ya colocadas (todas las capas)

    def colocar(self, anclas, fnt, spacing=0.4, cand=CAND_LADO, sobre_punto=False, margen_punto=12):
        alto = fnt.size + 2
        puntos = self.fijos + [(a["ax"], a["ay"]) for a in anclas]
        out = []
        for a in anclas:
            ancho = fnt.getlength(a["texto"]) + spacing * (len(a["texto"]) - 1)
            elegido = None
            for dx, dy, anc in cand:
                tx, by = a["ax"] + dx, a["ay"] + dy
                x0 = tx - ancho / 2 if anc == "c" else (tx if anc == "l" else tx - ancho)
                x1 = x0 + ancho
                y0, y1 = by - alto, by + 5
                if x0 < SAFE_LABEL_LEFT or x1 > SAFE_LABEL_RIGHT or y0 < SAFE_LABEL_TOP or y1 > SAFE_LABEL_BOTTOM:
                    continue
                if not sobre_punto and x0 <= a["ax"] <= x1 and y0 <= a["ay"] <= y1:
                    continue
                if any(x0 - margen_punto <= px <= x1 + margen_punto and y0 - margen_punto <= py <= y1 + margen_punto
                       for px, py in puntos if abs(px - a["ax"]) + abs(py - a["ay"]) > 1):
                    continue
                if any(not (x1 + 8 < c[0] or x0 - 8 > c[2] or y1 + 8 < c[1] or y0 - 8 > c[3]) for c in self.cajas):
                    continue
                elegido = (tx, by, anc, (x0, y0, x1, y1))
                break
            if elegido is None:
                continue
            tx, by, anc, caja = elegido
            self.cajas.append(caja)
            out.append({**a, "tx": tx, "by": by, "anc": anc, "box": caja})
        if not sobre_punto:  # rótulos sin símbolo (ríos, montañas) no reservan punto
            self.fijos += [(o["ax"], o["ay"]) for o in out]
        return out


def _anclas_municipios(unit, f2020_2x, grid_transform, n_max):
    munis = sorted(unit["municipios"], key=lambda m: m.get("area_2020", 0.0), reverse=True)[:n_max]
    gh, gw = f2020_2x.shape
    anclas = []
    for m in munis:
        mask = rasterize([(m["geom_utm"], 1)], out_shape=(gh, gw), transform=grid_transform,
                         fill=0, dtype="uint8")
        ys, xs = np.nonzero(mask)
        if len(xs) == 0:
            continue
        w = f2020_2x[ys, xs].astype(np.float64)
        if w.sum() > 0:
            cx, cy = float((xs * w).sum() / w.sum()), float((ys * w).sum() / w.sum())
        else:
            cx, cy = float(xs.mean()), float(ys.mean())
        anclas.append({"ax": (cx + 0.5) / GRID_SCALE, "ay": (cy + 0.5) / GRID_SCALE,
                       "texto": m["nombre"], "tipo": "municipio"})
    return anclas


def _punto_mas_cercano_caja(ax, ay, x0, y0, x1, y1):
    return min(max(ax, x0), x1), min(max(ay, y0), y1)


def _texto_limpio(valor) -> str:
    return str(valor or "").replace("\r", " ").replace("\n", " ").strip()


def _ancho_espaciado(fnt, texto: str, spacing: float) -> float:
    if not texto:
        return 0.0
    return sum(fnt.getlength(ch) for ch in texto) + spacing * (len(texto) - 1)


def _textos_estaticos(layer, unit, escala, textos):
    d = ImageDraw.Draw(layer)

    header = _texto_limpio(textos.get("header"))
    if header:
        hsize = 20
        while True:
            f_head = fuente("sans", hsize, 600)
            if _ancho_espaciado(f_head, header, 2.2) <= 968 or hsize <= 11:
                break
            hsize -= 1
        espaciado(d, 56, 58, header, f_head, (*COL_HEAD, 255), spacing=2.2)

    titulo = _texto_limpio(textos.get("title"))
    if titulo:
        tsize = 72
        while True:
            f_tit = fuente("serifitalic", tsize, 600)
            if d.textlength(titulo, font=f_tit) <= 900 or tsize <= 30:
                break
            tsize -= 2
        d.text((54, 146), titulo, font=f_tit, fill=(*COL_TITLE, 255), anchor="ls")

    subtitulo = _texto_limpio(textos.get("subtitle"))
    if subtitulo:
        ssize = 26
        while True:
            f_sub = fuente("sans", ssize, 400)
            if d.textlength(subtitulo, font=f_sub) <= 960 or ssize <= 14:
                break
            ssize -= 1
        d.text((56, 188), subtitulo, font=f_sub, fill=(*COL_SUB, 255), anchor="ls")

    scope = _texto_limpio(textos.get("scope"))
    if scope:
        ssize = 18
        while True:
            f_scope = fuente("sans", ssize, 400)
            if _ancho_espaciado(f_scope, scope, 0.8) <= 960 or ssize <= 11:
                break
            ssize -= 1
        espaciado(d, 56, 218, scope, f_scope, (145, 160, 176, 255), spacing=0.8)

    # Leyendas: luces y límite.
    dot_x, dot_y = 64, 508
    d.ellipse([dot_x - 6, dot_y - 6, dot_x + 6, dot_y + 6], fill=(255, 219, 153, 255))
    leyenda1 = _texto_limpio(textos.get("legend_layer"))
    if leyenda1:
        f_leg = fuente("sans", 20, 400)
        while _ancho_espaciado(f_leg, leyenda1, 0.4) > 950 and f_leg.size > 12:
            f_leg = fuente("sans", f_leg.size - 1, 400)
        espaciado(d, 80, dot_y + 7, leyenda1, f_leg, (217, 213, 201, 255), spacing=0.4)
    d.line([(56, 543), (86, 543)], fill=(238, 228, 204, 160), width=2)
    leyenda2 = _texto_limpio(textos.get("legend_boundary"))
    if leyenda2:
        f_leg2 = fuente("sans", 20, 400)
        while _ancho_espaciado(f_leg2, leyenda2, 0.4) > 944 and f_leg2.size > 12:
            f_leg2 = fuente("sans", f_leg2.size - 1, 400)
        espaciado(d, 96, 549, leyenda2, f_leg2, (205, 205, 197, 255), spacing=0.4)

    # Norte.
    nx, ny0, ny1 = 1002, 112, 76
    d.line([(nx, ny0), (nx, ny1 + 8)], fill=(187, 202, 219, 170), width=2)
    d.polygon([(nx, ny1), (nx - 7, ny1 + 14), (nx, ny1 + 9), (nx + 7, ny1 + 14)], fill=(187, 202, 219, 185))
    norte = _texto_limpio(textos.get("north"))
    if norte:
        d.text((nx, ny1 - 8), norte, font=fuente("sans", 16, 600), fill=(199, 211, 223, 190), anchor="ms")

    # Escala gráfica adaptativa (aprox. 125 px).
    km = min([1, 2, 5, 10, 20, 25, 50, 100], key=lambda c: abs(c * 1000 * escala - 125.0))
    km10 = km * 1000 * escala
    sx0, sy, seg = 56.0, 1252.0, km10 / 2
    col = (184, 199, 216, 175)
    d.line([(sx0, sy), (sx0 + km10, sy)], fill=col, width=2)
    for k in range(3):
        d.line([(sx0 + k * seg, sy - 4), (sx0 + k * seg, sy + 4)], fill=col, width=2)
    d.rectangle([sx0, sy - 2, sx0 + seg, sy + 2], fill=(184, 199, 216, 120))
    f_sb = fuente("sans", 14, 400)
    d.text((sx0, sy - 9), "0", font=f_sb, fill=(170, 186, 204, 220), anchor="ls")
    if km10 >= 120:
        d.text((sx0 + seg, sy - 9), f"{km / 2:g}", font=f_sb, fill=(170, 186, 204, 220), anchor="ms")
    fin = f"{km:g} {_texto_limpio(textos.get('scale_unit'))}".strip()
    d.text((sx0 + km10, sy - 9), fin, font=f_sb, fill=(170, 186, 204, 220), anchor="rs")

    # Créditos.
    lineas = [(_texto_limpio(textos.get(k)), y) for k, y in
              (("credit_capas", 1288), ("credit1", 1310), ("credit2", 1332))]
    lineas = [(t, y) for t, y in lineas if t]
    if lineas:
        f_cr = fuente("sans", 12, 400)
        while f_cr.size > 8 and max(d.textlength(t, font=f_cr) for t, _ in lineas) > 968:
            f_cr = fuente("sans", f_cr.size - 1, 400)
        for t, y in lineas:
            d.text((56, y), t, font=f_cr, fill=(*COL_CREDIT, 255), anchor="ls")


def _dibujar_limites(layer, unit, px, map_box):
    S = GRID_SCALE
    cap = Image.new("RGBA", (W * S, H * S), (0, 0, 0, 0))
    d = ImageDraw.Draw(cap)

    def line(ring, fill, width):
        pts = [px(x, y) for x, y in ring]
        if len(pts) > 1:
            d.line([(a * S, b * S) for a, b in pts], fill=fill, width=width, joint="curve")

    for ring in COSTA_RINGS_UTM:
        line(ring, (158, 188, 218, 62), 2)
    focus_keys = set(unit["keys"])
    focus_ids = {m["id"] for m in unit["municipios"]}
    for m in MUNICIPIOS:
        if m["id"] not in focus_ids and m["geom_utm"].intersects(map_box):
            for ring in m["rings_utm"]:
                line(ring, (143, 164, 188, 24), 1)
    for u in UNIDADES_BASE:
        if not (set(u["keys"]) & focus_keys) and u["geom_utm"].intersects(map_box):
            for ring in u["rings_utm"]:
                line(ring, (150, 172, 197, 54), 2)
    for m in unit["municipios"]:
        for ring in m["rings_utm"]:
            line(ring, (2, 6, 12, 138), 4)
    for ring in unit["rings_utm"]:
        line(ring, (2, 6, 12, 170), 5)
    for m in unit["municipios"]:
        for ring in m["rings_utm"]:
            line(ring, (*COL_CONTOUR_STUDY, 165), 2)
    for ring in unit["rings_utm"]:
        line(ring, (*COL_CONTOUR_STUDY, 220), 3)
    layer.alpha_composite(cap.resize((W, H), Image.LANCZOS))


def _rios_en_base(base, rios_px, study_s):
    """Pinta los ríos sobre el fondo (debajo de las luces)."""
    S = GRID_SCALE
    cap = Image.new("L", (W * S, H * S), 0)
    d = ImageDraw.Draw(cap)
    for r in rios_px:
        pts = [(x * S, y * S) for x, y in r["pts"]]
        if len(pts) > 1:
            d.line(pts, fill=255, width=3 if r["nombre"] else 2, joint="curve")
    a = np.asarray(cap.resize((W, H), Image.LANCZOS), np.float32) / 255.0
    a *= 0.30 + 0.40 * np.clip(study_s, 0, 1)
    return base * (1 - a[..., None]) + C_RIO[None, None, :] * a[..., None]


def _capas(unit, map_bounds, px, capas: dict, avisar=print):
    """Lee las capas pedidas. Devuelve {'pueblos': [...], 'picos': [...], ...} en píxeles."""
    out = {"pueblos": [], "picos": [], "montanas": [], "rios": [], "rios_lineas": [], "creditos": []}
    if not capas:
        return out
    geom = prep(unit["geom_utm"])

    def dentro(lon, lat):
        x, y = _UTM_TR.transform(lon, lat)
        return geom.contains(Point(x, y))

    def a_px(lon, lat):
        x, y = _UTM_TR.transform(lon, lat)
        return px(x, y)

    if any(capas.get(k) for k in ("pueblos", "picos", "montanas")):
        try:
            reg = capas_rd.geonames_rd(CAPAS_DIR)
        except Exception as e:  # noqa: BLE001
            avisar(f"  Aviso: GeoNames no respondió; sin pueblos/picos/montañas ({e})")
            reg = None
        if reg is not None:
            excluir = [m["nombre"] for m in unit["municipios"]]
            if capas.get("pueblos"):
                out["pueblos"] = capas_rd.pueblos(reg, dentro, int(capas["pueblos"]), excluir)
            dem = capas_rd.DEM(CAPAS_DIR / "terrarium")
            for k, fn in (("picos", capas_rd.picos), ("montanas", capas_rd.montanas)):
                if capas.get(k):
                    try:
                        out[k] = fn(reg, dentro, dem, int(capas[k]))
                    except Exception as e:  # noqa: BLE001
                        avisar(f"  Aviso: sin {k} (no respondió el DEM: {e})")
            for k in ("pueblos", "picos", "montanas"):
                if out[k]:
                    out["creditos"].extend(CREDITO_CAPAS[k])
            for k in ("pueblos", "picos", "montanas"):
                for r in out[k]:
                    r["ax"], r["ay"] = a_px(r["lon"], r["lat"])

    if capas.get("rios"):
        bb = transform_bounds(CRS_MAPA, "EPSG:4326", *map_bounds, densify_pts=21)
        try:
            lineas = capas_rd.rios_osm(bb, CAPAS_DIR)
            if lineas:
                out["creditos"].extend(CREDITO_CAPAS["rios"])
        except Exception as e:  # noqa: BLE001
            avisar(f"  Aviso: OpenStreetMap no respondió; sin ríos ({e})")
            lineas = []
        largo_por_nombre: dict[str, float] = {}
        mejor_tramo: dict[str, dict] = {}
        for ln in lineas:
            pts = [a_px(lo, la) for lo, la in ln["coords"]]
            out["rios_lineas"].append({"nombre": ln["nombre"], "pts": pts})
            if not ln["nombre"]:
                continue
            dentro_pts = [p for p, (lo, la) in zip(pts, ln["coords"]) if dentro(lo, la)]
            if len(dentro_pts) < 2:
                continue
            largo = sum(math.dist(dentro_pts[i], dentro_pts[i + 1]) for i in range(len(dentro_pts) - 1))
            k = capas_rd._norm(ln["nombre"])
            largo_por_nombre[k] = largo_por_nombre.get(k, 0) + largo
            if largo > mejor_tramo.get(k, {}).get("largo", 0):
                mejor_tramo[k] = {"nombre": ln["nombre"], "pts": dentro_pts, "largo": largo}
        top = sorted(largo_por_nombre, key=lambda k: -largo_por_nombre[k])[: int(capas["rios"])]
        for k in top:
            t = mejor_tramo[k]
            # Punto del tramo más cercano a su mitad, dentro del área segura.
            medio = len(t["pts"]) // 2
            orden = sorted(range(len(t["pts"])), key=lambda i: abs(i - medio))
            for i in orden:
                x, y = t["pts"][i]
                if SAFE_LABEL_LEFT + 60 < x < SAFE_LABEL_RIGHT - 60 and SAFE_LABEL_TOP + 20 < y < SAFE_LABEL_BOTTOM - 20:
                    out["rios"].append({"nombre": t["nombre"], "ax": x, "ay": y, "tipo": "rio"})
                    break
    return out


def _miles(v: float) -> str:
    return f"{int(round(v)):,}".replace(",", " ")


def _crear_fondo(layer, unit, map_bounds, escala, f2020_2x, grid_transform, max_etiquetas, capas_px):
    """Dibuja límites, etiquetas y símbolos sobre una capa RGBA (1080x1350)."""
    S = GRID_SCALE
    minx, miny, maxx, maxy = map_bounds

    def px(x, y):
        return ((x - minx) * escala, (maxy - y) * escala)

    _dibujar_limites(layer, unit, px, box(minx, miny, maxx, maxy))

    col = Colocador()
    f_mun = fuente("sans", 18, 500)
    f_pue = fuente("sans", 15, 400)
    f_pic = fuente("sans", 15, 500)
    f_mon = fuente("sansitalic", 15, 400)
    f_rio = fuente("sansitalic", 15, 400)

    mun = col.colocar(_anclas_municipios(unit, f2020_2x, grid_transform, max_etiquetas), f_mun)
    pic = col.colocar([{**p, "texto": f"{p['nombre']} {_miles(p['altura'])} m"} for p in capas_px["picos"]],
                      f_pic, cand=CAND_CERCA, margen_punto=6)
    pue = col.colocar([{**p, "texto": p["nombre"]} for p in capas_px["pueblos"]],
                      f_pue, cand=CAND_CERCA, margen_punto=6)
    mon = col.colocar([{**p, "texto": p["nombre"]} for p in capas_px["montanas"]],
                      f_mon, cand=CAND_SOBRE, sobre_punto=True, margen_punto=4)
    rio = col.colocar([{**p, "texto": p["nombre"]} for p in capas_px["rios"]],
                      f_rio, cand=CAND_SOBRE, sobre_punto=True, margen_punto=4)

    # Líneas de llamada de los municipios (a 2x).
    leaders = Image.new("RGBA", (W * S, H * S), (0, 0, 0, 0))
    ld = ImageDraw.Draw(leaders)
    for lab in mun:
        ex, ey = _punto_mas_cercano_caja(lab["ax"], lab["ay"], *lab["box"])
        if math.hypot(ex - lab["ax"], ey - lab["ay"]) > 6:
            ld.line([(lab["ax"] * S, lab["ay"] * S), (ex * S, ey * S)], fill=(221, 211, 189, 130), width=2)
    layer.alpha_composite(leaders.resize((W, H), Image.LANCZOS))

    d = ImageDraw.Draw(layer)
    for grupo, fnt, color in ((rio, f_rio, COL_RIO_TXT), (mon, f_mon, COL_MONTE),
                              (pue, f_pue, COL_LABEL_2), (pic, f_pic, COL_LABEL_2), (mun, f_mun, COL_LABEL)):
        for lab in grupo:
            espaciado(d, lab["tx"], lab["by"], lab["texto"], fnt, (*color, 255),
                      spacing=0.4, anchor=lab["anc"], stroke_width=2, stroke_fill=COL_HALO)
    # Símbolos después del texto para que ningún halo los muerda.
    for lab in pue:
        ax, ay = lab["ax"], lab["ay"]
        d.ellipse([ax - 3, ay - 3, ax + 3, ay + 3], fill=(226, 222, 208, 255), outline=(3, 8, 14, 255), width=1)
    for lab in pic:
        ax, ay = lab["ax"], lab["ay"]
        d.polygon([(ax, ay - 6), (ax - 6, ay + 4), (ax + 6, ay + 4)], fill=(236, 214, 170, 255),
                  outline=(3, 8, 14, 255))
    for lab in mun:
        ax, ay = lab["ax"], lab["ay"]
        d.ellipse([ax - 5.2, ay - 5.2, ax + 5.2, ay + 5.2], fill=(252, 240, 211, 255),
                  outline=(3, 8, 14, 255), width=2)


def _scrim():
    ys = np.arange(H, dtype=np.float32)
    top = np.clip((600 - ys) / 600.0, 0, 1) ** 1.35 * 0.86
    bottom = np.clip((ys - 1160) / (H - 1160), 0, 1) * 0.42
    alpha = np.clip(np.maximum(top, bottom), 0, 1)
    rgba = np.zeros((H, W, 4), np.uint8)
    rgba[..., :3] = (2, 5, 10)
    rgba[..., 3] = (alpha[:, None] * 255).astype(np.uint8)
    return Image.fromarray(rgba, "RGBA")


def preparar_unidad(unit, anios_luz, proyeccion=False, textos=None, max_etiquetas=None,
                    capas=None, progreso=_nada, avisar=print) -> dict:
    """Construye fondo, luces de cada año y capa estática de una unidad."""
    unit = unidad(unit)
    fin = anio_final(proyeccion)
    textos_finales = textos_por_defecto(unit, proyeccion)
    for k, v in (textos or {}).items():
        if v is not None:
            textos_finales[k] = v
    if max_etiquetas is None:
        max_etiquetas = max_etiquetas_por_defecto(unit["nombre"])
    anios_luz = sorted(set(anios_luz) | {fin})

    escala, map_bounds = extension_de_la_unidad(unit)
    minx, miny, maxx, maxy = map_bounds
    GW, GH = W * GRID_SCALE, H * GRID_SCALE
    gtransform = from_origin(minx, maxy, 1.0 / (escala * GRID_SCALE), 1.0 / (escala * GRID_SCALE))

    # Máscaras vectoriales (las teselas GHSL no marcan el mar de forma homogénea).
    def mask(g):
        return rasterize([(g, 1)], out_shape=(GH, GW), transform=gtransform, fill=0, dtype="uint8")

    study_s = np.clip(_a_pantalla(mask(unit["geom_utm"]).astype(np.float32)), 0, 1)
    land2 = np.maximum(mask(DOM0_UTM), mask(HTI0_UTM)).astype(np.float32)
    land_s = np.clip(_a_pantalla(land2), 0, 1)

    nb = transform_bounds(CRS_MAPA, CRS_NATIVO, minx, miny, maxx, maxy, densify_pts=21)
    nb = (nb[0] - 300, nb[1] - 300, nb[2] + 300, nb[3] + 300)

    def leer_fraccion(year):
        datos, src_tr = _leer_ghsl_nativo(year, nb)
        dst = np.zeros((GH, GW), np.float32)
        reproject(source=datos, destination=dst, src_transform=src_tr, src_crs=CRS_NATIVO,
                  dst_transform=gtransform, dst_crs=CRS_MAPA, src_nodata=None, dst_nodata=None,
                  resampling=Resampling.bilinear, num_threads=2)
        return np.clip(dst / 10000.0, 0, 1)

    # 2020 (último año real) siempre: sitúa las etiquetas de municipios.
    f2020_2x = leer_fraccion(ANIO_ULTIMO_REAL)
    luces = {}
    for i, year in enumerate(anios_luz):
        progreso(0.6 * i / len(anios_luz), f"Luces {year}")
        f2 = f2020_2x if year == ANIO_ULTIMO_REAL else leer_fraccion(year)
        luces[year] = _luz_desde_fraccion(np.clip(_a_pantalla(f2), 0, 1), land_s, study_s)

    progreso(0.62, "Capas del mapa")

    def px(x, y):
        return ((x - minx) * escala, (maxy - y) * escala)

    capas_px = _capas(unit, map_bounds, px, {k: v for k, v in (capas or {}).items() if v}, avisar)

    base = _base_rgb(land_s, study_s)
    if capas_px["rios_lineas"]:
        base = _rios_en_base(base, capas_px["rios_lineas"], study_s)

    # Créditos de las capas añadidas: van en una línea propia sobre los otros dos.
    if capas_px["creditos"]:
        textos_finales["credit_capas"] = "Capas: " + " · ".join(dict.fromkeys(capas_px["creditos"]))

    progreso(0.8, "Etiquetas y textos")
    fg = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    fg.alpha_composite(_scrim())
    _crear_fondo(fg, unit, map_bounds, escala, f2020_2x, gtransform, max_etiquetas, capas_px)
    _textos_estaticos(fg, unit, escala, textos_finales)
    progreso(1.0, "Mapa preparado")
    serie = anios_serie(proyeccion)
    return {
        "unit": unit,
        "anios": sorted(luces),
        "luces": luces,
        "base": base,
        "fg": fg,
        "serie_anios": serie,
        "serie_km2": np.array([STATS[unit["nombre"]][y] for y in serie], np.float64),
        "anio_final": fin,
        "duracion": VIDEO_DURACION_PROY if proyeccion else VIDEO_DURACION,
        "escala": escala,
        "map_bounds": map_bounds,
        "textos": textos_finales,
    }


def _luz_en(ctx, year_f):
    yy = ctx["anios"]
    if len(yy) == 1 or year_f <= yy[0]:
        return ctx["luces"][yy[0]]
    if year_f >= yy[-1]:
        return ctx["luces"][yy[-1]]
    i = int(np.searchsorted(yy, year_f) - 1)
    f = (year_f - yy[i]) / (yy[i + 1] - yy[i])
    return ctx["luces"][yy[i]] * (1 - f) + ctx["luces"][yy[i + 1]] * f


def _texto_dinamico(img, ctx, year):
    d = ImageDraw.Draw(img)
    textos = ctx["textos"]
    f_year = fuente("sans", 152, 200)
    d.text((50, 398), str(year), font=f_year, fill=(*COL_YEAR, 255), anchor="ls")
    if year > ANIO_ULTIMO_REAL:
        tag = _texto_limpio(textos.get("projection_tag"))
        if tag:
            x = 50 + d.textlength(str(year), font=f_year) + 18
            espaciado(d, x, 300, tag.upper(), fuente("sans", 18, 600), (*COL_GOLD, 255), spacing=1.6)
    area = float(np.interp(year, ctx["serie_anios"], ctx["serie_km2"]))
    area0 = float(ctx["serie_km2"][0])
    pct = (area / area0 - 1) * 100 if area0 > 0 else 0.0
    sufijo_area = _texto_limpio(textos.get("area_suffix"))
    sufijo_crec = _texto_limpio(textos.get("growth_suffix"))
    f_num, f_suf = fuente("sans", 34, 600), fuente("sans", 27, 400)
    num = f"{int(round(area))}"
    while True:
        ancho = d.textlength(num, font=f_num) + (9 + d.textlength(sufijo_area, font=f_suf) if sufijo_area else 0)
        if ancho <= 968 or f_num.size <= 18:
            break
        f_num = fuente("sans", f_num.size - 1, 600)
        f_suf = fuente("sans", max(12, f_suf.size - 1), 400)
    d.text((56, 436), num, font=f_num, fill=(*COL_AREA, 255), anchor="ls")
    if sufijo_area:
        d.text((56 + d.textlength(num, font=f_num) + 9, 436), sufijo_area, font=f_suf,
               fill=(*COL_AREA, 255), anchor="ls")
    linea = f"+{int(round(pct))} %" + (f" {sufijo_crec}" if sufijo_crec else "")
    f_pct = fuente("sans", 26, 500)
    while d.textlength(linea, font=f_pct) > 968 and f_pct.size > 14:
        f_pct = fuente("sans", f_pct.size - 1, 500)
    d.text((56, 474), linea, font=f_pct, fill=(*COL_GOLD, 255), anchor="ls")


def _frame(ctx, t):
    duracion, fin = ctx["duracion"], ctx["anio_final"]
    anim_end = max(ANIM_START + 1.0, duracion - FINAL_HOLD)
    if t <= ANIM_START:
        yf = float(ANIO_INICIAL)
    elif t >= anim_end:
        yf = float(fin)
    else:
        yf = ANIO_INICIAL + (fin - ANIO_INICIAL) * (t - ANIM_START) / (anim_end - ANIM_START)
    year = min(fin, int(math.floor(yf + 1e-9)))
    rgb = np.clip(ctx["base"] + _luz_en(ctx, yf), 0, 1)
    img = Image.fromarray((rgb * 255 + 0.5).astype(np.uint8), "RGB")
    img.paste(ctx["fg"], (0, 0), ctx["fg"])
    _texto_dinamico(img, ctx, year)
    return img


def guardar_poster(ctx, ruta: Path) -> Path:
    ruta = Path(ruta)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    _frame(ctx, ctx["duracion"]).save(ruta, "PNG")
    return ruta


def guardar_video(ctx, ruta: Path, fps=None, crf=None, progreso=_nada) -> Path:
    """Escribe el MP4 mandando los fotogramas directo a ffmpeg (sin PNG temporales)."""
    ruta = Path(ruta)
    fps, crf = int(fps or VIDEO_FPS), int(crf or VIDEO_CRF)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    n = int(round(ctx["duracion"] * fps))
    cmd = [
        ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "error",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(fps), "-i", "-",
        "-c:v", "libx264", "-preset", "slow", "-crf", str(crf),
        "-x264-params", "aq-mode=3:aq-strength=1.0",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart",
        "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
        str(ruta),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        for i in range(n):
            proc.stdin.write(_frame(ctx, i / fps).tobytes())
            if i % 15 == 0:
                progreso(i / n, f"Video: fotograma {i}/{n}")
        proc.stdin.close()
        err = proc.stderr.read().decode(errors="ignore")
        if proc.wait() != 0:
            raise RuntimeError(f"ffmpeg falló: {err[-500:]}")
    except BaseException:
        proc.kill()
        raise
    progreso(1.0, "Video listo")
    return ruta


def generar_salida(nombre_unidad, salida: str = "posters", textos=None, max_etiquetas=None,
                   capas=None, proyeccion: bool = False, progreso=_nada, avisar=print) -> dict:
    """Genera póster, video o ambos para una unidad y devuelve las rutas.

    capas: p. ej. {"pueblos": 8, "picos": 4, "montanas": 0, "rios": 4} (0 = no).
    """
    if salida not in ("posters", "videos", "ambos"):
        raise ValueError("salida debe ser 'posters', 'videos' o 'ambos'")
    con_video = salida in ("videos", "ambos")
    # Reparto de la barra: datos 0–35 %, mapa 35–60 % (o 35–90 % sin video), video 60–100 %.
    preparar(proyeccion, lambda f, t: progreso(0.35 * f, t))
    unit = unidad(nombre_unidad)
    fin = anio_final(proyeccion)
    tope = 0.60 if con_video else 0.92
    ctx = preparar_unidad(unit, anios_serie(proyeccion) if con_video else [fin], proyeccion,
                          textos, max_etiquetas, capas,
                          lambda f, t: progreso(0.35 + (tope - 0.35) * f, t), avisar)
    sufijo = f"{unit['slug']}_{ANIO_INICIAL}_{fin}"
    rutas = {}
    progreso(tope, "Guardando póster")
    if salida in ("posters", "ambos"):
        rutas["poster"] = guardar_poster(ctx, OUT / "posters" / f"{sufijo}.png")
    else:
        rutas["preview"] = guardar_poster(ctx, CACHE / "previews" / f"{sufijo}.png")
    if con_video:
        rutas["video"] = guardar_video(ctx, OUT / "videos" / f"{sufijo}.mp4",
                                       progreso=lambda f, t: progreso(0.62 + 0.38 * f, t))
    del ctx
    gc.collect()
    progreso(1.0, "Listo")
    return rutas

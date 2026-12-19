"""Capas opcionales del mapa: pueblos, picos, montañas y ríos.

- Pueblos, picos y montañas: nombres y posiciones de GeoNames (DO.zip).
- Alturas de los picos: SIEMPRE del DEM (Terrarium, AWS Open Data), tomando el
  punto más alto a menos de 1 km del punto de GeoNames. De GeoNames solo se usan
  el nombre y la posición.
- Ríos: trazos waterway=river de OpenStreetMap (Overpass).

Si una fuente no responde, la capa se omite con un aviso y el mapa sigue.
"""
from __future__ import annotations

import io
import json
import math
import time
import unicodedata
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

import numpy as np
from PIL import Image

GEONAMES_URL = "https://download.geonames.org/export/dump/DO.zip"
TERRARIUM_URL = "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png"
OVERPASS_URLS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
)
UA = {"User-Agent": "Mozilla/5.0 (expansionurbana-ghsl-colab)"}

CODIGOS_PUEBLOS = {"PPLC": 0, "PPLA": 1, "PPLA2": 2, "PPLA3": 3, "PPL": 4, "PPLL": 5, "PPLX": 6}
CODIGOS_PICOS = {"PK", "PKS"}
CODIGOS_MONTANAS = {"MT", "MTS", "HLL", "HLLS", "RDG", "RDGE", "MESA", "UPLD"}

DEM_ZOOM = 12          # ~36 m por píxel en RD
RADIO_CIMA_M = 1000.0  # el pico se busca a menos de 1 km del punto de GeoNames


def _norm(texto: str) -> str:
    t = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode("ascii")
    return "".join(c for c in t.lower() if c.isalnum())


def _bajar(url: str, timeout: int = 90, data: bytes | None = None) -> bytes:
    ultimo = None
    for intento in range(3):
        try:
            req = urllib.request.Request(url, data=data, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001
            ultimo = e
            time.sleep(2 * (intento + 1))
    raise RuntimeError(f"No respondió {url}: {ultimo}")


# ------------------------------------------------------------------
# GeoNames
# ------------------------------------------------------------------
def geonames_rd(cache_dir: Path) -> list[dict]:
    """Lee (y guarda en caché) el volcado de GeoNames de República Dominicana."""
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    txt = cache_dir / "DO.txt"
    if not txt.exists() or txt.stat().st_size == 0:
        raw = _bajar(GEONAMES_URL, timeout=120)
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            txt.write_bytes(zf.read("DO.txt"))
    out = []
    for linea in txt.read_text(encoding="utf-8").splitlines():
        p = linea.split("\t")
        if len(p) < 15:
            continue
        try:
            out.append({
                "nombre": p[1].strip(),
                "lat": float(p[4]),
                "lon": float(p[5]),
                "clase": p[6],
                "codigo": p[7],
                "poblacion": int(p[14] or 0),
            })
        except ValueError:
            continue
    return out


# ------------------------------------------------------------------
# DEM Terrarium (alturas)
# ------------------------------------------------------------------
class DEM:
    """Lee alturas de las teselas Terrarium con caché en disco y en memoria."""

    def __init__(self, cache_dir: Path, z: int = DEM_ZOOM):
        self.dir = Path(cache_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.z = z
        self._mem: dict[tuple[int, int], np.ndarray] = {}

    def _tesela(self, x: int, y: int) -> np.ndarray:
        k = (x, y)
        if k in self._mem:
            return self._mem[k]
        ruta = self.dir / f"{self.z}_{x}_{y}.png"
        if not ruta.exists():
            ruta.write_bytes(_bajar(TERRARIUM_URL.format(z=self.z, x=x, y=y)))
        rgb = np.asarray(Image.open(ruta).convert("RGB"), dtype=np.float32)
        h = rgb[..., 0] * 256 + rgb[..., 1] + rgb[..., 2] / 256 - 32768
        h[h < -500] = np.nan  # huecos del mosaico en la costa
        self._mem[k] = h
        return h

    def _pix(self, lon: float, lat: float) -> tuple[float, float]:
        n = 2 ** self.z
        x = (lon + 180.0) / 360.0 * n * 256
        lr = math.radians(lat)
        y = (1 - math.log(math.tan(lr) + 1 / math.cos(lr)) / math.pi) / 2 * n * 256
        return x, y

    def _lonlat(self, px: float, py: float) -> tuple[float, float]:
        n = 2 ** self.z
        lon = px / (n * 256) * 360.0 - 180.0
        lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * py / (n * 256)))))
        return lon, lat

    def cima(self, lon: float, lat: float, radio_m: float = RADIO_CIMA_M):
        """Punto más alto del DEM a menos de radio_m. Devuelve (lon, lat, altura)."""
        cx, cy = self._pix(lon, lat)
        m_por_px = 156543.03392 * math.cos(math.radians(lat)) / (2 ** self.z)
        r = radio_m / m_por_px
        x0, x1 = int(math.floor(cx - r)), int(math.ceil(cx + r))
        y0, y1 = int(math.floor(cy - r)), int(math.ceil(cy + r))
        mejor = (-1e9, None, None)
        for ty in range(y0 // 256, y1 // 256 + 1):
            for tx in range(x0 // 256, x1 // 256 + 1):
                h = self._tesela(tx, ty)
                gx0, gy0 = tx * 256, ty * 256
                ys, xs = np.mgrid[0:256, 0:256]
                d2 = (xs + gx0 + 0.5 - cx) ** 2 + (ys + gy0 + 0.5 - cy) ** 2
                ok = (d2 <= r * r) & np.isfinite(h)
                if not ok.any():
                    continue
                hh = np.where(ok, h, -1e9)
                i = int(np.argmax(hh))
                if hh.flat[i] > mejor[0]:
                    yy, xx = divmod(i, 256)
                    mejor = (float(hh.flat[i]), gx0 + xx + 0.5, gy0 + yy + 0.5)
        if mejor[1] is None:
            return lon, lat, None
        lo, la = self._lonlat(mejor[1], mejor[2])
        return lo, la, mejor[0]


# ------------------------------------------------------------------
# Selección de rasgos dentro del mapa
# ------------------------------------------------------------------
def pueblos(registros, dentro, n: int, excluir=()) -> list[dict]:
    """Pueblos de GeoNames dentro de la unidad, por población e importancia."""
    excl = {_norm(e) for e in excluir}
    cand = [
        r for r in registros
        if r["clase"] == "P" and r["codigo"] in CODIGOS_PUEBLOS and dentro(r["lon"], r["lat"])
        and _norm(r["nombre"]) not in excl
    ]
    cand.sort(key=lambda r: (-r["poblacion"], CODIGOS_PUEBLOS[r["codigo"]], r["nombre"]))
    out, vistos = [], set()
    for r in cand:
        k = _norm(r["nombre"])
        if k in vistos:
            continue
        vistos.add(k)
        out.append({"nombre": r["nombre"], "lon": r["lon"], "lat": r["lat"], "tipo": "pueblo"})
        if len(out) >= n:
            break
    return out


def _cimas(registros, codigos, dentro, dem: DEM, n: int, tipo: str, con_altura: bool):
    cand = [r for r in registros if r["clase"] == "T" and r["codigo"] in codigos
            and dentro(r["lon"], r["lat"])]
    out = []
    for r in cand:
        lo, la, h = dem.cima(r["lon"], r["lat"])
        if h is None:
            continue
        out.append({"nombre": r["nombre"], "lon": lo, "lat": la, "altura": h,
                    "tipo": tipo, "con_altura": con_altura})
    # El más alto primero; quita repetidos (mismo nombre o misma cima a < 250 m).
    out.sort(key=lambda c: -c["altura"])
    final = []
    for c in out:
        dup = False
        for f in final:
            dkm = math.hypot((c["lon"] - f["lon"]) * 105.0, (c["lat"] - f["lat"]) * 111.0)
            if (_norm(c["nombre"]) == _norm(f["nombre"]) and dkm < 3.0) or dkm < 0.25:
                dup = True
                break
        if not dup:
            final.append(c)
        if len(final) >= n:
            break
    return final


def picos(registros, dentro, dem: DEM, n: int) -> list[dict]:
    """Picos (PK, PKS) con la altura del DEM."""
    return _cimas(registros, CODIGOS_PICOS, dentro, dem, n, "pico", True)


def montanas(registros, dentro, dem: DEM, n: int) -> list[dict]:
    """Montañas, lomas y sierras (sin altura en la etiqueta)."""
    return _cimas(registros, CODIGOS_MONTANAS, dentro, dem, n, "montana", False)


# ------------------------------------------------------------------
# Ríos (OpenStreetMap)
# ------------------------------------------------------------------
def rios_osm(bbox_wgs, cache_dir: Path) -> list[dict]:
    """Trazos waterway=river en el recuadro (oeste, sur, este, norte)."""
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    w, s, e, n = (round(v, 3) for v in bbox_wgs)
    ruta = cache_dir / f"rios_{w}_{s}_{e}_{n}.json"
    if ruta.exists() and ruta.stat().st_size > 0:
        data = json.loads(ruta.read_text(encoding="utf-8"))
    else:
        q = f'[out:json][timeout:120];way["waterway"="river"]({s},{w},{n},{e});out tags geom;'
        cuerpo = urllib.parse.urlencode({"data": q}).encode()
        data, ultimo = None, None
        for url in OVERPASS_URLS:
            try:
                data = json.loads(_bajar(url, timeout=150, data=cuerpo))
                break
            except Exception as ex:  # noqa: BLE001
                ultimo = ex
        if data is None:
            raise RuntimeError(f"Overpass no respondió: {ultimo}")
        ruta.write_text(json.dumps(data), encoding="utf-8")
    out = []
    for el in data.get("elements", []):
        geom = el.get("geometry") or []
        if len(geom) < 2:
            continue
        out.append({
            "nombre": (el.get("tags") or {}).get("name", "").strip(),
            "coords": [(g["lon"], g["lat"]) for g in geom],
        })
    return out

"""Panel de Colab: crecimiento urbano por provincia de RD (GHS-BUILT-S).

Un solo panel. El mapa se genera solo al pulsar «Generar» y se descarga solo
al terminar. Uso:
    from panel_crecimiento import mostrar
    mostrar()
"""
from __future__ import annotations

import time
import traceback
import zipfile
from pathlib import Path

import ipywidgets as widgets
from IPython.display import Image as IPyImage, clear_output, display

import crecimiento_urbano as cu

ANCHO = "560px"
ANCHO_TEXTO = "980px"
ESTILO = {"description_width": "initial"}


def _descargar_archivo(ruta: Path, salida) -> None:
    try:
        from google.colab import files  # type: ignore
        files.download(str(ruta))
    except ImportError:
        from IPython.display import FileLink
        with salida:
            display(FileLink(str(ruta)))


def mostrar():
    nombres = cu.nombres_unidades()
    inicial = cu.GRAN_SD if cu.GRAN_SD in nombres else nombres[0]
    ultimo = {"archivo": None}

    # ---------------- Provincia y salida ----------------
    sel = widgets.Dropdown(options=nombres, value=inicial, description="Provincia / grupo:",
                           layout=widgets.Layout(width=ANCHO), style=ESTILO)
    modo = widgets.Dropdown(
        options=[("Póster PNG (rápido)", "posters"), ("Video MP4 (lento)", "videos"),
                 ("Póster + video", "ambos")],
        value="posters", description="Salida:", layout=widgets.Layout(width=ANCHO), style=ESTILO)
    proy = widgets.Checkbox(value=False, indent=False,
                            description="Añadir la proyección del JRC para 2025 y 2030")
    max_etq = widgets.IntSlider(value=cu.max_etiquetas_por_defecto(inicial), min=0, max=12,
                                description="Etiquetas de municipios:",
                                layout=widgets.Layout(width=ANCHO), style=ESTILO)

    # ---------------- Capas ----------------
    def capa(nombre, defecto, maximo, desc):
        chk = widgets.Checkbox(value=False, indent=False, description=nombre,
                               layout=widgets.Layout(width="140px"))
        n = widgets.IntSlider(value=defecto, min=1, max=maximo, description="cantidad",
                              layout=widgets.Layout(width="340px"), style=ESTILO, disabled=True)
        chk.observe(lambda c: setattr(n, "disabled", not c["new"]), names="value")
        nota = widgets.HTML(f"<span style='color:#777;font-size:12px'>{desc}</span>")
        return chk, n, widgets.HBox([chk, n, nota])

    c_pue, n_pue, f_pue = capa("Pueblos", cu.CAPAS_DEFECTO["pueblos"], 30, "GeoNames")
    c_pic, n_pic, f_pic = capa("Picos", cu.CAPAS_DEFECTO["picos"], 15, "nombre de GeoNames; altura del DEM")
    c_mon, n_mon, f_mon = capa("Montañas", cu.CAPAS_DEFECTO["montanas"], 15, "lomas y sierras (GeoNames)")
    c_rio, n_rio, f_rio = capa("Ríos", cu.CAPAS_DEFECTO["rios"], 12, "trazos de OpenStreetMap; cantidad = nombres")

    # ---------------- Textos ----------------
    def campo(desc, valor, ancho=ANCHO_TEXTO):
        return widgets.Text(description=desc, value=valor, layout=widgets.Layout(width=ancho), style=ESTILO)

    d = cu.textos_por_defecto(inicial)
    campos = {
        "header": campo("Encabezado:", d["header"]),
        "title": campo("Título:", d["title"]),
        "subtitle": campo("Subtítulo:", d["subtitle"]),
        "scope": campo("Alcance:", d["scope"]),
        "legend_layer": campo("Leyenda 1 (luces):", d["legend_layer"]),
        "legend_boundary": campo("Leyenda 2 (límite):", d["legend_boundary"]),
        "area_suffix": campo("Sufijo de superficie:", d["area_suffix"]),
        "growth_suffix": campo("Sufijo de crecimiento:", d["growth_suffix"]),
        "projection_tag": campo("Marca de proyección:", d["projection_tag"], "520px"),
        "north": campo("Texto del norte:", d["north"], "420px"),
        "scale_unit": campo("Unidad de escala:", d["scale_unit"], "420px"),
        "credit1": campo("Crédito 1:", d["credit1"]),
        "credit2": campo("Crédito 2:", d["credit2"]),
    }
    # Campos que cambian solos con la provincia o la proyección (si no se editaron a mano).
    automaticos = ("header", "scope", "legend_boundary", "title", "subtitle")
    previos = {k: campos[k].value for k in automaticos}

    def refrescar_automaticos():
        nuevo = cu.textos_por_defecto(sel.value, proy.value)
        for k in automaticos:
            if campos[k].value == previos[k]:
                campos[k].value = nuevo[k]
            previos[k] = nuevo[k]

    # ---------------- Botones, barra y salida ----------------
    btn = widgets.Button(description="Generar", icon="play", button_style="success",
                         layout=widgets.Layout(width="170px"))
    btn_rest = widgets.Button(description="Restaurar textos", icon="undo",
                              layout=widgets.Layout(width="200px"))
    btn_desc = widgets.Button(description="Descargar de nuevo", icon="download", disabled=True,
                              layout=widgets.Layout(width="220px"))
    barra = widgets.FloatProgress(value=0, min=0, max=1, bar_style="info",
                                  layout=widgets.Layout(width="560px"))
    estado = widgets.HTML("Listo para generar.")
    salida = widgets.Output()

    def progreso(frac, texto=""):
        barra.value = max(barra.value, min(1.0, float(frac)))
        estado.value = f"<b>{int(round(barra.value * 100))} %</b> · {texto}"

    def capas_elegidas():
        return {
            "pueblos": n_pue.value if c_pue.value else 0,
            "picos": n_pic.value if c_pic.value else 0,
            "montanas": n_mon.value if c_mon.value else 0,
            "rios": n_rio.value if c_rio.value else 0,
        }

    def on_cambio_unidad(change):
        refrescar_automaticos()
        max_etq.value = cu.max_etiquetas_por_defecto(change["new"])

    sel.observe(on_cambio_unidad, names="value")
    proy.observe(lambda _c: refrescar_automaticos(), names="value")

    def on_restaurar(_):
        dd = cu.textos_por_defecto(sel.value, proy.value)
        for k, w in campos.items():
            w.value = dd[k]
        for k in automaticos:
            previos[k] = dd[k]
        max_etq.value = cu.max_etiquetas_por_defecto(sel.value)

    def on_generar(_):
        btn.disabled = True
        btn.description = "Generando..."
        btn_desc.disabled = True
        barra.value, barra.bar_style = 0, "info"
        estado.value = "Empezando…"
        with salida:
            clear_output(wait=True)
        t0 = time.time()
        try:
            with salida:
                etiqueta_modo = {v: k for k, v in modo.options}[modo.value]
                print(f"{sel.value} · {etiqueta_modo}" + (" · con proyección 2025–2030" if proy.value else ""),
                      flush=True)
            rutas = cu.generar_salida(
                sel.value, salida=modo.value, textos={k: w.value for k, w in campos.items()},
                max_etiquetas=int(max_etq.value), capas=capas_elegidas(), proyeccion=proy.value,
                progreso=progreso, avisar=lambda m: salida.append_stdout(m + "\n"),
            )
            poster, video = rutas.get("poster"), rutas.get("video")
            if poster and video:
                archivo = Path(poster).with_name(Path(poster).stem + "_poster_video.zip")
                archivo = cu.OUT / archivo.name
                with zipfile.ZipFile(archivo, "w", zipfile.ZIP_DEFLATED) as zf:
                    zf.write(poster, Path(poster).name)
                    zf.write(video, Path(video).name)
            else:
                archivo = poster or video
            ultimo["archivo"] = archivo
            barra.value, barra.bar_style = 1.0, "success"
            estado.value = f"<b>100 %</b> · Listo en {time.time() - t0:.0f} s · se descarga {Path(archivo).name}"
            with salida:
                vista = poster or rutas.get("preview")
                if vista:
                    display(IPyImage(filename=str(vista), width=480))
                print("Archivos en", cu.OUT)
            _descargar_archivo(Path(archivo), salida)
            btn_desc.disabled = False
        except Exception as e:  # noqa: BLE001
            barra.bar_style = "danger"
            estado.value = f"<b>Error:</b> {e}"
            with salida:
                traceback.print_exc()
        finally:
            btn.disabled = False
            btn.description = "Generar"

    def on_descargar(_):
        if ultimo["archivo"]:
            _descargar_archivo(Path(ultimo["archivo"]), salida)

    btn.on_click(on_generar)
    btn_rest.on_click(on_restaurar)
    btn_desc.on_click(on_descargar)

    tabs = widgets.Tab(children=[
        widgets.VBox([sel, modo, proy, max_etq,
                      widgets.HTML("<i>La primera vez baja ~100 MB de GHSL (más ~20 MB con la "
                                   "proyección); después usa la caché.</i>")]),
        widgets.VBox([f_pue, f_pic, f_mon, f_rio,
                      widgets.HTML("<i>Las alturas de los picos salen siempre del DEM, nunca de GeoNames.</i>")]),
        widgets.VBox([campos["header"], campos["title"], campos["subtitle"], campos["scope"]]),
        widgets.VBox([campos["legend_layer"], campos["legend_boundary"], campos["area_suffix"],
                      campos["growth_suffix"], campos["projection_tag"], campos["north"],
                      campos["scale_unit"]]),
        widgets.VBox([campos["credit1"], campos["credit2"]]),
    ])
    for i, t in enumerate(["Provincia y salida", "Capas", "Títulos", "Leyendas y datos", "Créditos"]):
        tabs.set_title(i, t)

    panel = widgets.VBox([
        widgets.HTML("<b>Crecimiento urbano 1975–2020 · República Dominicana.</b> "
                     "Elige la provincia, las capas y los textos, y pulsa <b>Generar</b>. "
                     "El archivo se descarga solo al terminar."),
        tabs,
        widgets.HBox([btn, btn_rest, btn_desc]),
        barra, estado, salida,
    ])
    display(panel)
    return panel

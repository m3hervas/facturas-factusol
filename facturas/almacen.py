"""Datos que el programa recuerda entre usos. Todo son JSON legibles en la carpeta Datos."""
import hashlib
import json
import os
import re
import shutil
import sys
from pathlib import Path

from .lectura import _filas, limpiar_nif, nif_espanol, normalizar, pais_ue

CONFIG = {
    "nif_propio": "",
    # columna A (tipo de documento) según el tipo fiscal
    "series": {"normal": 1, "isp": 2, "intracomunitaria": 3, "importacion": 4},
    "siguiente_numero": 900001,  # columna B
    "tipos_iva": ["21", "10", "4"],  # mismo orden que en FactuSOL
    "clave_isp": None,        # sin confirmar con DELSOL (en CONTASOL es 9)
    "tipo_retencion": 0,
}


def carpeta_base():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


class Almacen:
    def __init__(self, base=None):
        self.base = Path(base or carpeta_base())
        self.datos = self.base / "Datos"
        self.pendientes = self.base / "Facturas" / "Pendientes"
        self.procesadas = self.base / "Facturas" / "Procesadas"
        self.importar = self.base / "Para importar"
        for c in (self.datos, self.pendientes, self.procesadas, self.importar):
            c.mkdir(parents=True, exist_ok=True)
        self.config = CONFIG | self._leer("config", {})
        self.proveedores = self._leer("proveedores", {})      # código -> nombre, nif, tipo, alias, patrones
        self.articulos = self._leer("articulos", {})          # código -> descripción
        self.equivalencias = self._leer("equivalencias", {})  # "proveedor|ref" -> código ("" = sin artículo)
        self.historial = self._leer("historial", [])
        self.correcciones = self._leer("correcciones", {})    # huella del PDF -> cambios a mano

    def _leer(self, nombre, defecto):
        ruta = self.datos / f"{nombre}.json"
        return json.loads(ruta.read_text(encoding="utf-8")) if ruta.exists() else defecto

    def guardar(self, *nombres):
        for n in nombres:
            ruta = self.datos / f"{n}.json"
            tmp = ruta.with_suffix(".tmp")
            tmp.write_text(json.dumps(getattr(self, n), ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, ruta)

    @staticmethod
    def huella(ruta):
        return hashlib.sha256(Path(ruta).read_bytes()).hexdigest()

    def candidatos(self, nifs, texto):
        """Códigos de los proveedores que aparecen en la factura: por NIF o, si no, por su texto."""
        por_nif = [c for c, p in self.proveedores.items() if limpiar_nif(p.get("nif")) in nifs]
        if not por_nif:
            # NIF español de un proveedor conocido, aunque venga partido («A00 000 000»), pegado o en vertical
            junto = "\n".join(re.sub(r"[^A-Z0-9]", "", l) for l in texto.upper().splitlines())
            propio = limpiar_nif(self.config["nif_propio"])
            por_nif = [c for c, p in self.proveedores.items()
                       if (n := limpiar_nif(p.get("nif"))) and n != propio and nif_espanol(n) and n in junto]
        if not por_nif:
            # Un NIF extranjero o mal escrito en FactuSOL se busca tal cual, con o sin prefijo de país.
            # Solo si no hay ninguno exacto: un número suelto podría ser un teléfono o un pedido.
            t = texto.upper()
            raros = ((c, limpiar_nif(p.get("nif"))) for c, p in self.proveedores.items())
            por_nif = [c for c, n in raros
                       if len(n) >= 8 and not nif_espanol(n) and not pais_ue(n) and re.search(
                           r"(?<![A-Z0-9])(?:[A-Z]{2})?" + r"[\s.\-]?".join(map(re.escape, n)) + r"(?![A-Z0-9])", t)]
        if por_nif:
            return por_nif
        t = normalizar(texto)
        return [c for c, p in self.proveedores.items() if p.get("alias") and normalizar(p["alias"]) in t]

    def buscar_proveedor(self, nifs, texto):
        """El proveedor de la factura, o None si no hay ninguno o hay más de uno posible."""
        c = self.candidatos(nifs, texto)
        return c[0] if len(c) == 1 else None

    def asignar_proveedor(self, anterior, cod, nombre, nif, tipo, alias):
        """Guarda lo escrito en el diálogo. Al pasar de un proveedor a otro ya existente se conservan los
        datos de este: los del formulario son los del proveedor equivocado."""
        previo = self.proveedores.get(cod)
        if previo and cod != anterior:
            previo["nif"] = previo.get("nif") or ("" if anterior else nif)
            previo["tipo"] = previo.get("tipo") or tipo
            if alias and alias != self.proveedores.get(anterior, {}).get("alias"):
                previo["alias"] = alias
        else:
            self.proveedores[cod] = (previo or {}) | {"nombre": nombre, "nif": nif, "tipo": tipo, "alias": alias}

    @staticmethod
    def clave_articulo(proveedor, linea):
        return f"{proveedor}|{normalizar(linea.ref or linea.descripcion).strip()}"

    def articulo(self, proveedor, linea):
        """Código de artículo; '' si se marcó sin artículo; None si no se conoce."""
        clave = self.clave_articulo(proveedor, linea)
        if clave in self.equivalencias:
            return self.equivalencias[clave]
        # Mismo código que en FactuSOL, o su código de barras. Los códigos cortos podrían coincidir por azar.
        for posible in [linea.ref, *re.findall(r"(?<!\d)\d{12,13}(?!\d)", linea.descripcion)]:
            if len(posible) >= 5 and posible in self.articulos:
                return posible
        return None

    def ya_importada(self, proveedor, numero):
        n = normalizar(numero)
        return any(h["proveedor"] == proveedor and normalizar(h["numero"]) == n for h in self.historial)

    def deshacer_ultima_tanda(self):
        """Devuelve los PDF a Pendientes y olvida la tanda. No toca FactuSOL."""
        if not self.historial:
            return None
        tanda = self.historial[-1]["tanda"]
        for h in [h for h in self.historial if h["tanda"] == tanda]:
            origen = self.procesadas / tanda / h["pdf"]
            if origen.exists():
                shutil.move(origen, libre(self.pendientes / h["pdf"]))
        self.historial = [h for h in self.historial if h["tanda"] != tanda]
        self.guardar("historial")
        return tanda


def libre(ruta):
    """Una ruta que no pisa ningún fichero existente."""
    ruta, i = Path(ruta), 2
    r = ruta
    while r.exists():
        r = ruta.with_name(f"{ruta.stem} ({i}){ruta.suffix}")
        i += 1
    return r


def _proveedores_pdf(ruta):
    """Lee el «Listado de Proveedores» que FactuSOL genera en PDF, por la posición de sus columnas."""
    import pdfplumber
    salida = []
    with pdfplumber.open(ruta) as pdf:
        for pagina in pdf.pages:
            x = None
            for fila in _filas(pagina):
                t = [normalizar(w["text"]).replace(".", "") for w in fila]
                if t[0] == "cod" and "nombre" in t and "nif" in t:
                    x = {k: fila[t.index(k)]["x0"] for k in ("nombre", "nif")}
                    x["fin"] = fila[t.index("nombre") + 1]["x0"]
                elif x and fila[0]["text"].isdigit() and fila[0]["x1"] < x["nombre"]:
                    nombre = " ".join(w["text"] for w in fila if x["nombre"] - 2 <= w["x0"] < x["fin"] - 2)
                    nif = "".join(w["text"] for w in fila if w["x0"] >= x["nif"] - 8)
                    salida.append((str(int(fila[0]["text"])), nombre, limpiar_nif(nif)))
    if not salida:
        raise ValueError("No reconozco este PDF. Tiene que ser el listado de proveedores de FactuSOL, con Cód, Nombre y N.I.F.")
    return salida


def leer_listado(ruta):
    """Lee un Excel u ODS exportado de FactuSOL: [(código, nombre, nif)]. Detecta la fila de títulos."""
    ruta = Path(ruta)
    ext = ruta.suffix.lower()
    if ext == ".pdf":
        return _proveedores_pdf(ruta)
    if ext == ".xls":
        import xlrd
        h = xlrd.open_workbook(ruta).sheet_by_index(0)
        filas = [h.row_values(i) for i in range(h.nrows)]
    elif ext == ".xlsx":
        import openpyxl
        filas = [list(f) for f in openpyxl.load_workbook(ruta, read_only=True, data_only=True).active.values]
    else:
        raise ValueError("El listado tiene que ser .xls, .xlsx o el PDF de proveedores de FactuSOL.")

    def texto(v):
        if isinstance(v, float) and v.is_integer():
            v = int(v)
        return "" if v is None else str(v).strip()

    for i, fila in enumerate(filas):
        t = [normalizar(texto(c)).strip(".") for c in fila]
        cod = next((j for j, c in enumerate(t) if c in ("codigo", "cod", "cod. articulo", "articulo")), None)
        nom = next((j for j, c in enumerate(t) if c.startswith(("descripcion", "nombre", "denominacion"))), None)
        if cod is None or nom is None:
            continue
        nif = next((j for j, c in enumerate(t) if c.replace(".", "") in ("nif", "cif", "nif/cif")), None)
        return [(texto(f[cod]), texto(f[nom]), limpiar_nif(texto(f[nif])) if nif is not None else "")
                for f in filas[i + 1:] if len(f) > max(cod, nom) and texto(f[cod]) and texto(f[nom])]
    raise ValueError("No encuentro una fila de títulos con «Código» y «Descripción» o «Nombre».")

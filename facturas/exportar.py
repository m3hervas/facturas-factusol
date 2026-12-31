"""Genera FRE y LFR (.xlsx y .ods) para importarlos en FactuSOL como facturas recibidas.

Las líneas siguen la guía general (GIP.F.01.10). La de «Facturación de servicios» (GIP.F.06.03) tiene una
columna más, «Servicio», y con ella FactuSOL pierde la descripción. Sin fila de títulos: «Fila inicial» = 1.
FactuSOL abre los .xlsx con Excel y los .ods con OpenOffice.
"""
import re
import shutil
from datetime import date
from decimal import Decimal

from .almacen import libre
from .lectura import normalizar, redondear


def col(letras):
    n = 0
    for c in letras:
        n = n * 26 + ord(c) - 64
    return n - 1


ANCHO_FRE, ANCHO_LFR = col("CT") + 1, col("N") + 1
TIPO_IVA = {"normal": 0, "isp": 1, "intracomunitaria": 2, "importacion": 3}


def fila_fre(r, almacen, numero):
    f, cfg, p = r.factura, almacen.config, almacen.proveedores[r.proveedor]
    v = {
        "A": r.serie, "B": numero, "C": f.numero, "E": f.fecha, "F": int(r.proveedor), "G": 0,
        "I": p["nombre"][:50], "N": (p.get("nif") or "")[:18], "O": TIPO_IVA[r.tipo], "P": 0,
        "BJ": f.total, "BU": 0, "CJ": 0, "CO": 0, "CP": f.fecha, "CR": 0,
    }
    if r.tipo == "normal":
        for i, t in enumerate(cfg["tipos_iva"][:3]):
            base, cuota = f.bases.get(Decimal(t), (Decimal(0), Decimal(0)))
            v[("R", "S", "T")[i]] = v[("AS", "AT", "AU")[i]] = base
            v[("AV", "AW", "AX")[i]] = Decimal(t)
            v[("AY", "AZ", "BA")[i]] = cuota
    else:
        v["R"] = v["AS"] = f.base_sin_iva
        v["AV"] = v["AY"] = Decimal(0)
    if f.ret_importe:
        v |= {"BH": f.ret_pct, "BI": f.ret_importe, "CN": int(cfg["tipo_retencion"])}
    if r.tipo == "isp":
        v["CO"] = int(cfg["clave_isp"])
    elif f.total < 0 or re.search(r"rectificativa", normalizar(f.texto)):
        v["CO"] = 4
    if r.tipo == "intracomunitaria":
        v["CR"] = 1
    fila = [None] * ANCHO_FRE
    for k, x in v.items():
        fila[col(k)] = x
    return fila


def filas_lfr(r, almacen, numero):
    cfg, filas = almacen.config, []
    for i, (l, art) in enumerate(zip(r.factura.lineas, r.articulos), 1):
        if r.tipo != "normal":
            iva = 0
        else:
            iva = cfg["tipos_iva"].index(str(l.iva))
        v = {"A": r.serie, "B": numero, "C": i, "D": art or None, "E": l.descripcion or l.ref,
             "F": redondear(l.cantidad), "G": l.dto, "H": Decimal(0), "I": Decimal(0),
             "J": redondear(l.precio), "K": l.total, "N": iva}  # L y M: uso interno, van vacías
        fila = [None] * ANCHO_LFR
        for k, x in v.items():
            fila[col(k)] = x
        filas.append(fila)
    return filas


def escribir_ods(ruta, hoja, filas):
    from odf.number import DateStyle, Day, Month, Text, Year
    from odf.opendocument import OpenDocumentSpreadsheet
    from odf.style import Style
    from odf.table import Table, TableCell, TableRow
    from odf.text import P
    doc = OpenDocumentSpreadsheet()
    ds = DateStyle(name="F1")
    for x in (Day(style="long"), Text(text="/"), Month(style="long"), Text(text="/"), Year(style="long")):
        ds.addElement(x)
    doc.automaticstyles.addElement(ds)
    est = Style(name="fecha", family="table-cell", datastylename=ds)
    doc.automaticstyles.addElement(est)
    tabla = Table(name=hoja)
    for fila in filas:
        tr = TableRow()
        for x in fila:
            if x is None:
                c = TableCell()
            elif isinstance(x, date):
                c = TableCell(valuetype="date", datevalue=x.isoformat(), stylename=est)
                c.addElement(P(text=f"{x:%d/%m/%Y}"))
            elif isinstance(x, (int, Decimal)):
                c = TableCell(valuetype="float", value=str(x))
                c.addElement(P(text=str(x).replace(".", ",")))
            else:
                c = TableCell(valuetype="string")
                c.addElement(P(text=x))
            tr.addElement(c)
        tabla.addElement(tr)
    doc.spreadsheet.addElement(tabla)
    doc.save(str(ruta))


def escribir_xlsx(ruta, hoja, filas):
    import openpyxl
    libro = openpyxl.Workbook()
    h = libro.active
    h.title = hoja
    for i, fila in enumerate(filas, 1):
        for j, x in enumerate(fila, 1):
            if x is None:
                continue
            c = h.cell(i, j)
            if isinstance(x, str):
                c.value, c.data_type = x, "s"  # siempre texto, aunque empiece por «=»
            else:
                c.value = float(x) if isinstance(x, Decimal) else x
            if isinstance(x, date):
                c.number_format = "DD/MM/YYYY"
    libro.save(str(ruta))


def generar(aprobadas, almacen):
    """aprobadas: [(ruta_pdf, Revision)]. Devuelve la carpeta de la tanda.

    Primero escribe los ficheros; solo si salen bien mueve los PDF y anota el historial.
    """
    if not aprobadas or any(r.errores for _, r in aprobadas):
        raise ValueError("Solo se pueden exportar facturas aprobadas y sin errores.")
    cfg = almacen.config
    n = int(cfg["siguiente_numero"])
    if n + len(aprobadas) - 1 > 999999:
        raise ValueError("La numeración pasa de 999999, el máximo de FactuSOL. Cámbiala en Ajustes.")
    i = 1
    while (almacen.importar / f"{date.today()}_tanda{i}").exists() or \
            (almacen.procesadas / f"{date.today()}_tanda{i}").exists():
        i += 1
    tanda = f"{date.today()}_tanda{i}"
    fre, lfr, hist = [], [], []
    for k, (ruta, r) in enumerate(aprobadas):
        fre.append(fila_fre(r, almacen, n + k))
        lfr += filas_lfr(r, almacen, n + k)
        hist.append({"tanda": tanda, "proveedor": r.proveedor, "numero": r.factura.numero,
                     "serie": r.serie, "documento": n + k, "total": str(r.factura.total), "pdf": ruta.name})
    destino = almacen.importar / tanda
    destino.mkdir()
    for nombre, filas in (("FRE", fre), ("LFR", lfr)):
        escribir_ods(destino / f"{nombre}.ods", nombre, filas)
        escribir_xlsx(destino / f"{nombre}.xlsx", nombre, filas)
    cfg["siguiente_numero"] = n + len(aprobadas)
    almacen.historial += hist
    almacen.guardar("config", "historial")
    archivo = almacen.procesadas / tanda
    archivo.mkdir()
    for h, (ruta, _) in zip(hist, aprobadas):
        shutil.move(ruta, libre(archivo / ruta.name))
    return destino

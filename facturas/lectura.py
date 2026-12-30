"""Lectura de facturas en PDF digital: cabecera, líneas e importes.

No adivina: lo que no se encuentra queda vacío y lo señala la validación.
"""
import itertools
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

import pdfplumber

CENT = Decimal("0.01")
TOLERANCIA = Decimal("0.02")


@dataclass
class Linea:
    ref: str = ""
    descripcion: str = ""
    cantidad: Decimal | None = None
    precio: Decimal | None = None
    dto: Decimal = Decimal(0)
    iva: Decimal | None = None
    total: Decimal | None = None
    cod_iva: str = ""  # código propio del proveedor («TG», «ISP») en vez del porcentaje


@dataclass
class Factura:
    texto: str = ""
    leyenda_iva: str = ""  # qué significan los códigos de IVA que usan las líneas
    nifs: list = field(default_factory=list)
    numero: str = ""
    fecha: date | None = None
    lineas: list = field(default_factory=list)
    bases: dict = field(default_factory=dict)  # tipo de IVA -> (base, cuota)
    base_sin_iva: Decimal = Decimal(0)
    ret_pct: Decimal = Decimal(0)
    ret_importe: Decimal = Decimal(0)
    total: Decimal | None = None
    importes_ok: bool = False


def redondear(x):
    return x.quantize(CENT, ROUND_HALF_UP)


def normalizar(s):
    s = unicodedata.normalize("NFD", s.lower())
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


# --- números y fechas ------------------------------------------------------

_NUM = re.compile(r"^[-+]?\d[\d.,]*-?$")


def numero(s):
    """Convierte '1.234,56', '1,234.56' o '12' en Decimal; None si no es número."""
    s = s.strip().replace("€", "").replace("%", "").replace("−", "-")
    if s.startswith("(") and s.endswith(")"):
        s = "-" + s[1:-1]
    if not _NUM.match(s):
        return None
    if s.endswith("-"):
        s = "-" + s[:-1]
    if "," in s and "." in s:
        decimal = "," if s.rfind(",") > s.rfind(".") else "."
        s = s.replace("." if decimal == "," else ",", "").replace(decimal, ".")
    elif "," in s:
        s = s.replace(",", ".")
    elif re.match(r"^[-+]?\d{1,3}(\.\d{3})+$", s):
        s = s.replace(".", "")
    try:
        return Decimal(s)
    except InvalidOperation:
        return None


MESES = {m: i + 1 for i, m in enumerate(
    "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split())}
_FECHA = r"(\d{1,2})\s*[/.\-]\s*(\d{1,2})\s*[/.\-]\s*(\d{4}|\d{2})(?!\d)"
_FECHA_ISO = r"(\d{4})-(\d{2})-(\d{2})"
_FECHA_LARGA = r"(\d{1,2})\s+de\s+([a-z]+)\s+(?:de\s+|del\s+)?(\d{4})"


def leer_fecha(s):
    s = normalizar(s)
    try:
        if m := re.search(_FECHA_ISO, s):
            return date(int(m[1]), int(m[2]), int(m[3]))
        if m := re.search(_FECHA, s):
            anio = int(m[3])
            return date(anio + 2000 if anio < 100 else anio, int(m[2]), int(m[1]))
        if (m := re.search(_FECHA_LARGA, s)) and m[2] in MESES:
            return date(int(m[3]), MESES[m[2]], int(m[1]))
    except ValueError:
        pass
    return None


# --- NIF -------------------------------------------------------------------

_LETRAS = "TRWAGMYFPDXBNJZSQVHLCKE"
PAISES_UE = "AT BE BG CY CZ DE DK EE EL FI FR HR HU IE IT LT LU LV MT NL PL PT RO SE SI SK XI".split()
_UE = {
    "AT": r"U\d{8}", "BE": r"[01]\d{9}", "BG": r"\d{9,10}", "CY": r"\d{8}[A-Z]", "CZ": r"\d{8,10}",
    "DE": r"\d{9}", "DK": r"\d{8}", "EE": r"\d{9}", "EL": r"\d{9}", "FI": r"\d{8}",
    "FR": r"[A-Z0-9]{2}\d{9}", "HR": r"\d{11}", "HU": r"\d{8}", "IE": r"\d[A-Z0-9]\d{5}[A-Z]{1,2}",
    "IT": r"\d{11}", "LT": r"(?:\d{12}|\d{9})", "LU": r"\d{8}", "LV": r"\d{11}", "MT": r"\d{8}",
    "NL": r"\d{9}B\d{2}", "PL": r"\d{10}", "PT": r"\d{9}", "RO": r"\d{6,10}", "SE": r"\d{12}",
    "SI": r"\d{8}", "SK": r"\d{10}", "XI": r"\d{9}",
}


def limpiar_nif(s):
    s = re.sub(r"[\s.\-/]", "", (s or "").upper())
    return s[2:] if s.startswith("ES") and nif_espanol(s[2:]) else s


def nif_espanol(s):
    s = s.upper()
    if re.match(r"^\d{8}[A-Z]$", s):
        return _LETRAS[int(s[:8]) % 23] == s[8]
    if re.match(r"^[XYZ]\d{7}[A-Z]$", s):
        return _LETRAS[int(str("XYZ".index(s[0])) + s[1:8]) % 23] == s[8]
    if re.match(r"^[ABCDEFGHJNPQRSUVW]\d{7}[0-9A-J]$", s):
        d = [int(c) for c in s[1:8]]
        suma = sum(d[1::2]) + sum(sum(divmod(2 * x, 10)) for x in d[0::2])
        c = (10 - suma % 10) % 10
        return s[8] in (str(c), "JABCDEFGHI"[c])
    return False


def pais_ue(nif):
    """Código de país si parece un NIF-IVA de otro país de la UE."""
    p = nif[:2]
    return p if p in _UE and re.fullmatch(_UE[p], nif[2:]) else None


def buscar_nifs(texto):
    t = texto.upper()
    encontrados = []
    for m in re.finditer(r"(?<![A-Z0-9])(?:ES[\s\-]?)?([A-Z]?[\-\s.]?\d[\d.]{6,10}[\-\s]?[A-Z0-9]?)(?![A-Z0-9])", t):
        n = re.sub(r"[\s.\-]", "", m[1])
        if nif_espanol(n):
            encontrados.append((m.start(), n))
    for p, patron in _UE.items():
        for m in re.finditer(rf"(?<![A-Z0-9]){p}\s?({patron})(?![A-Z0-9])", t):
            encontrados.append((m.start(), p + m[1]))
    return list(dict.fromkeys(n for _, n in sorted(encontrados)))


# --- tabla de artículos ----------------------------------------------------

CABECERAS = {
    "ref": {"ref", "referencia", "codigo", "cod", "sku", "item", "code"},
    "desc": {"descripcion", "concepto", "detalle", "denominacion", "description", "producto"},
    "cant": {"cantidad", "cant", "uds", "unidades", "qty", "quantity", "ud"},
    "precio": {"precio", "pvp", "price", "p.unit", "p.u"},
    "dto": {"dto", "descuento", "dcto", "discount", "desc.%"},
    "iva": {"iva", "vat"},
    "total": {"importe", "amount", "neto", "total", "subtotal"},
}
UNIDADES = {"€", "%", "eur", "ud", "uds", "u", "kg", "m", "l", "und", "unid", "h", "caja", "cajas"}
FIN_TABLA = re.compile(
    r"^(base|sub-?total|total|suma|i\.?v\.?a\b|importe (neto|total|bruto)|neto|forma de pago|observac|"
    r"vencimiento|vat\b|net (amount|total)|payment|retencion|irpf|%)")


def _vertical(pagina):
    """Texto girado (el registro mercantil y el NIF suelen ir en el margen), leído en los dos sentidos."""
    columnas = {}
    for c in pagina.chars:
        if not c.get("upright", True):
            columnas.setdefault(round(c["x1"] / 3), []).append(c)
    lineas = ["".join(c["text"] for c in sorted(cs, key=lambda c: c["top"])) for cs in columnas.values()]
    return lineas + [l[::-1] for l in lineas]


def _filas(pagina):
    pagina = pagina.filter(lambda o: o.get("upright", True))
    filas = []
    for w in sorted(pagina.extract_words(keep_blank_chars=False, x_tolerance=1.5),
                    key=lambda w: (w["top"] + w["bottom"]) / 2):
        centro = (w["top"] + w["bottom"]) / 2
        if filas and abs(filas[-1][0] - centro) < 3:
            filas[-1][1].append(w)
        else:
            filas.append((centro, [w]))
    return [sorted(ws, key=lambda w: w["x0"]) for _, ws in filas]


def _cabecera(fila):
    cols, ultima = {}, None
    for w in fila:
        t = normalizar(w["text"]).strip(".:%()/€ ")
        clave = next((k for k, v in CABECERAS.items() if t in v), None)
        if t == "articulo":
            clave = "ref" if any(normalizar(x["text"]).strip(".:") in CABECERAS["desc"] for x in fila) else "desc"
        if clave and clave not in cols:
            cols[clave] = [w["x0"], w["x1"]]
            ultima = clave
        elif clave is None and ultima and w["x0"] - cols[ultima][1] < 6:
            cols[ultima][1] = w["x1"]
        else:
            ultima = None
    return cols if "desc" in cols and "total" in cols and ("cant" in cols or "precio" in cols) else None


def _distancia(w, col):
    return max(0, col[0] - w["x1"], w["x0"] - col[1])


def _asignar(palabras, cols, claves, valores):
    """Asigna números a columnas de derecha a izquierda. Devuelve las palabras sobrantes."""
    resto = list(palabras)
    while resto:
        w = resto[-1]
        # Solo se descarta la unidad que acompaña a un número; «1 L» en la descripción se conserva
        if normalizar(w["text"]).strip(".") in UNIDADES and min(_distancia(w, cols[k]) for k in claves) <= 30:
            resto.pop()
            continue
        n = numero(w["text"])
        libres = [k for k in claves if k not in valores]
        if n is None and "iva" in claves and not valores.keys() & {"iva", "cod_iva"} \
                and re.fullmatch(r"[A-Za-z]{1,4}\d?", w["text"]) and _distancia(w, cols["iva"]) <= 5:
            valores["cod_iva"] = w["text"]
            resto.pop()
            continue
        if n is None or not libres:
            break
        k = min(libres, key=lambda k: _distancia(w, cols[k]))
        if _distancia(w, cols[k]) > 30:
            break
        valores[k] = n
        resto.pop()
    return resto


def _leer_fila(fila, cols):
    x_desc = cols["desc"][0]
    izq = [w for w in fila if w["x1"] <= x_desc + 1]
    der = [w for w in fila if w["x1"] > x_desc + 1]
    num_der = [k for k in ("cant", "precio", "dto", "iva", "total") if k in cols and cols[k][0] > x_desc]
    num_izq = [k for k in ("cant",) if k in cols and cols[k][0] < x_desc]
    valores = {}
    desc = _asignar(der, cols, num_der, valores)
    ref = []
    for w in izq:
        candidatas = num_izq + (["ref"] if "ref" in cols else [])
        k = min(candidatas, key=lambda k: _distancia(w, cols[k])) if candidatas else None
        if k == "cant" and numero(w["text"]) is not None:
            valores["cant"] = numero(w["text"])
        elif normalizar(w["text"]).strip(".") not in UNIDADES or k == "ref":
            ref.append(w)
    # Referencias que invaden la columna de descripción no se cortan: se quedan en ella.
    return " ".join(w["text"] for w in ref), " ".join(w["text"] for w in desc), valores


def _leer_tabla(paginas):
    lineas, resto = [], []
    for filas in paginas:
        cols = None
        for fila in filas:
            texto = " ".join(w["text"] for w in fila)
            nueva = _cabecera(fila)
            if nueva:
                cols = nueva
                continue
            if cols is None:
                resto.append(texto)
                continue
            ref, desc, v = _leer_fila(fila, cols)
            if FIN_TABLA.match(normalizar(texto)) and not ("cant" in v and "precio" in v and "total" in v):
                cols = None
                resto.append(texto)
                continue
            if "total" in v:
                lineas.append(Linea(ref, desc, v.get("cant"), v.get("precio"), v.get("dto", Decimal(0)),
                                    v.get("iva"), v["total"], v.get("cod_iva", "")))
            elif lineas and desc and not v and not ref:
                lineas[-1].descripcion += " " + desc
            else:
                resto.append(texto)
    return lineas, resto


# --- cabecera e importes ---------------------------------------------------

_NUM_FACTURA = re.compile(
    r"(?:factura|fra|invoice|abono)\b\.?[ \t]*(?:rectificativa|simplificada)?[ \t]*"
    r"(?:n[ºo°]\.?|n[uú]m(?:ero|\.)?|no\.|number|#)?[ \t]*[:#]?[ \t]*([A-Z0-9][A-Z0-9/\-_.]*)", re.I)
_NUM_SUELTO = re.compile(r"(?:n[ºo°]\.?|n[uú]m(?:ero|\.)?)[ \t]*(?:de[ \t]+)?(?:factura|fra\.?|documento)?"
                         r"[ \t]*[:#]?[ \t]*([A-Z0-9][A-Z0-9/\-_.]*)", re.I)


# Lo que va detrás de estas palabras no es el número de la factura
_OTRO_NUMERO = re.compile(r"(total|importe|base|albaran|pedido|cliente|cuenta|telefono|tel|registro)\W*(de\s+)?$")


def _debajo(paginas, etiqueta, valido):
    """Valor situado justo debajo de una etiqueta (cabeceras en forma de tabla)."""
    for filas in paginas:
        for fila, siguiente in zip(filas, filas[1:]):
            for w in fila:
                if etiqueta(normalizar(w["text"]).strip(".:")):
                    for s in siguiente:
                        if s["x0"] < w["x1"] + 40 and s["x1"] > w["x0"] - 5 and valido(s["text"]):
                            return s["text"]
    return ""


def _es_numero_factura(s):
    return bool(re.search(r"\d", s)) and leer_fecha(s) is None and not nif_espanol(limpiar_nif(s))


def buscar_numero(texto, paginas, patron=None):
    if patron:
        m = re.search(patron, texto, re.I)
        return m[1].strip() if m else ""
    def en_linea(rx):
        for linea in texto.splitlines():
            for m in rx.finditer(linea):
                s = m[1].rstrip(".-/_")
                if _es_numero_factura(s) and not _OTRO_NUMERO.search(normalizar(linea[:m.start()])):
                    return s
        return ""

    return (en_linea(_NUM_FACTURA)
            or _debajo(paginas, lambda t: t in ("factura", "numero", "no", "num", "nº"), _es_numero_factura)
            or en_linea(_NUM_SUELTO))


def buscar_fecha(texto, paginas, patron=None):
    if patron:
        m = re.search(patron, texto, re.I)
        return leer_fecha(m[1]) if m else None
    candidatas = []
    for linea in texto.splitlines():
        n = normalizar(linea)
        for m in re.finditer(rf"{_FECHA_ISO}|{_FECHA}|{_FECHA_LARGA}", n):
            f = leer_fecha(m[0])
            if f is None:
                continue
            antes = n[:m.start()][-30:]
            if re.search(r"venc|due|entrega|pedido|albaran", antes):
                continue
            candidatas.append((0 if re.search(r"fecha|date|emision", antes) else 1, len(candidatas), f))
    if candidatas and min(candidatas)[0] == 0:
        return min(candidatas)[2]
    bajo = _debajo(paginas, lambda t: t in ("fecha", "date"), lambda s: leer_fecha(s) is not None)
    return leer_fecha(bajo) if bajo else (min(candidatas)[2] if candidatas else None)


def _numeros(s):
    return [n for n in (numero(t) for t in re.findall(r"\(?[-−+]?\d[\d.,]*\)?-?", s.replace("€", " "))) if n is not None]


def aplicar_codigos_iva(f, resto):
    """Traduce los códigos de IVA de las líneas con el cuadro del pie («TG  IVA 21%»)."""
    leyendas = {}
    for l in f.lineas:
        fila = next((r for r in resto if l.cod_iva and r.split()[:1] == [l.cod_iva] and "%" in r), None)
        if fila and (m := re.search(r"(\d+(?:[.,]\d+)?)\s*%", fila)):
            l.iva = numero(m[1])
            leyendas[l.cod_iva] = fila
    f.leyenda_iva = "\n".join(leyendas.values())


_TOTAL = re.compile(r"(sub-?\s?)?\btotal\b([a-z .]*):?\s*([-−]?\d[\d.,]*)")


def calcular_importes(f, resto):
    """Busca la única combinación base + IVA − retención que da el total impreso."""
    numeros = list(dict.fromkeys(n for l in resto for n in _numeros(l)))
    texto = "\n".join(resto)
    tipos = [t for t in map(Decimal, ("21", "10", "4"))
             if re.search(rf"(?<![\d.,]){t}(?:[.,]0+)?\s*%", texto) or
             (re.search(r"%", texto) and t in numeros)]

    totales = []
    for i, l in enumerate(resto):
        n = normalizar(l)
        if en_linea := _TOTAL.findall(n):  # puede haber varios: «Total base: … Total IVA: … Total factura: …»
            for sub, nombre, valor in en_linea:
                if not sub and not re.search(r"base|imponible|iva|cuota|bruto|neto", nombre):
                    totales.append((not re.search(r"factura|pagar", nombre), -i, numero(valor.rstrip(".,"))))
            continue
        if "total" not in n or re.search(r"sub-?total|total (base|iva|bruto|neto)", n):
            continue
        valores = _numeros(l) or (_numeros(resto[i + 1]) if i + 1 < len(resto) else [])
        if valores:
            fuerte = bool(re.search(r"total\s+(factura|a pagar)|importe total|invoice total", n))
            totales.append((not fuerte, -i, valores[-1]))
    totales = list(dict.fromkeys(t for _, _, t in sorted(totales)))

    rets = [(Decimal(0), Decimal(0))]
    for l in resto:
        if re.search(r"retenc|irpf", normalizar(l)):
            v = _numeros(l)
            rets = [(abs(p), abs(i)) for p in v for i in v if 0 < abs(p) <= 24 and p != i] + rets

    suma = sum((l.total for l in f.lineas), Decimal(0))
    pares = {t: [(b, c) for b in numeros for c in numeros
                 if b and b != c and abs(redondear(b * t / 100) - c) <= CENT] for t in tipos}
    pares = {t: p for t, p in pares.items() if p}
    soluciones = []
    for total in totales:
        for pct, ret in rets:
            for n in range(len(pares), 0, -1):
                for grupo in itertools.combinations(pares, n):
                    for combo in itertools.product(*(pares[t] for t in grupo)):
                        base = sum(b for b, _ in combo)
                        cuota = sum(c for _, c in combo)
                        exenta = total + ret - base - cuota
                        if abs(exenta) <= CENT:
                            exenta = Decimal(0)
                        elif exenta not in numeros:
                            continue
                        if ret and abs(redondear((base + exenta) * pct / 100) - ret) > CENT:
                            continue
                        soluciones.append((abs(base + exenta - suma) > TOLERANCIA, bool(exenta), not ret, -n,
                                           total, pct, ret, dict(zip(grupo, combo)), exenta))
            if not ret or abs(redondear((total + ret) * pct / 100) - ret) <= CENT:
                if abs(total + ret - suma) <= TOLERANCIA:
                    soluciones.append((False, False, not ret, 0, total, pct, ret, {}, total + ret))
    if soluciones:
        s = min(soluciones, key=lambda s: s[:4])
        f.total, f.ret_pct, f.ret_importe, f.bases, f.base_sin_iva = s[4:]
        f.importes_ok = True
    elif totales:
        f.total = totales[0]


def leer_pdf(ruta, patrones=None):
    """patrones: {'numero': regex, 'fecha': regex} propios de un proveedor (opcional)."""
    patrones = patrones or {}
    with pdfplumber.open(ruta) as pdf:
        paginas = [_filas(p) for p in pdf.pages]
        vertical = [l for p in pdf.pages for l in _vertical(p)]
    f = Factura()
    f.texto = "\n".join(" ".join(w["text"] for w in fila) for filas in paginas for fila in filas)
    f.nifs = buscar_nifs(f.texto)
    f.numero = buscar_numero(f.texto, paginas, patrones.get("numero"))
    f.fecha = buscar_fecha(f.texto, paginas, patrones.get("fecha"))
    f.lineas, resto = _leer_tabla(paginas)
    aplicar_codigos_iva(f, resto)
    calcular_importes(f, resto)
    f.texto = "\n".join([f.texto, *vertical])
    return f

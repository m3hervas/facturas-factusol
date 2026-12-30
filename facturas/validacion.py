"""Clasifica cada factura y decide si se puede exportar.

Los errores impiden aprobarla. Los avisos obligan a mirarla, pero permiten aprobarla.
"""
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from .lectura import (TOLERANCIA, Factura, _numeros, leer_fecha, limpiar_nif, nif_espanol, normalizar, pais_ue,
                      redondear)

TIPOS = {
    "normal": "Normal",
    "exenta": "Exenta o no sujeta",
    "intracomunitaria": "Intracomunitaria",
    "importacion": "Importación",
    "isp": "Inversión del sujeto pasivo",
}
IMPORTABLES = [n for t, n in TIPOS.items() if t != "exenta"]  # las exentas se registran a mano
_ISP = re.compile(r"inversion del? sujeto pasivo|reverse[ -]charge|autoliquidation|steuerschuldnerschaft")


@dataclass
class Revision:
    factura: Factura
    proveedor: str | None = None
    tipo: str | None = None
    serie: int | None = None
    articulos: list = field(default_factory=list)  # uno por línea: código, "" o None
    errores: list = field(default_factory=list)
    avisos: list = field(default_factory=list)


def clasificar(f, nif):
    """Tipo fiscal según NIF, IVA y menciones. None si no está claro."""
    # Hay facturas que imprimen siempre todas las menciones: si las líneas llevan código, manda su significado
    t = normalizar(f.leyenda_iva or f.texto)
    con_iva = bool(f.bases)
    if con_iva:
        return "normal"
    if nif and pais_ue(nif):
        return "intracomunitaria"
    if nif and nif_espanol(nif):
        if _ISP.search(t):
            return "isp"
        return "exenta" if re.search(r"\bexent[ao]|no sujeta", t) else None
    return None if nif else "importacion"


def revisar(f, almacen, correccion=None, vistas=()):
    c = correccion or {}
    if c.get("numero"):
        f.numero = c["numero"]
    if c.get("fecha"):
        f.fecha = leer_fecha(c["fecha"])
    r = Revision(f)
    e, a, cfg = r.errores.append, r.avisos.append, almacen.config

    if len(f.texto.strip()) < 30:
        e("El PDF no tiene texto: parece escaneado y este programa solo lee PDF digitales.")
        return r

    propio = limpiar_nif(cfg["nif_propio"])
    nifs = [n for n in f.nifs if limpiar_nif(n) != propio]
    if not propio:
        a("Falta el NIF de tu empresa en Ajustes: podría confundirse con el del proveedor.")
    r.proveedor = c.get("proveedor") or almacen.buscar_proveedor(nifs, f.texto)
    prov = almacen.proveedores.get(r.proveedor)
    if prov is None:
        r.proveedor = None
        varios = almacen.candidatos(nifs, f.texto)
        if len(varios) > 1:
            e("Puede ser más de un proveedor: " + "; ".join(
                f"{x} · {almacen.proveedores[x]['nombre']}" for x in varios[:5]) + ". Elige con «Proveedor».")
        else:
            e(f"Proveedor desconocido (NIF {', '.join(nifs) or 'no encontrado'}). Pulsa «Proveedor».")
    nif = limpiar_nif(prov["nif"]) if prov and prov.get("nif") else (nifs[0] if nifs and not prov else "")
    if nif and not nif_espanol(nif) and not pais_ue(nif):  # en FactuSOL puede faltar el prefijo de país
        nif = next((n for n in nifs if n.endswith(nif)), nif)

    # Cabecera
    if not f.numero:
        e("No encuentro el número de factura. Pulsa «Corregir datos».")
    elif len(f.numero) > 20:
        e("El número de factura pasa de 20 caracteres, el máximo de FactuSOL.")
    elif r.proveedor and (almacen.ya_importada(r.proveedor, f.numero) or
                          (r.proveedor, normalizar(f.numero)) in vistas):
        e("Factura duplicada: ese proveedor y número ya están registrados o en la lista.")
    if not f.fecha:
        e("No encuentro la fecha. Pulsa «Corregir datos».")
    elif f.fecha > date.today() + timedelta(days=1):
        e(f"La fecha {f.fecha:%d/%m/%Y} es futura.")
    elif f.fecha < date.today() - timedelta(days=365):
        a("La factura tiene más de un año.")

    # Tipo fiscal
    detectado = clasificar(f, nif)
    r.tipo = c.get("tipo") or detectado
    # La serie sale del tipo, salvo que se haya cambiado a mano en esta factura
    r.serie = int(c["serie"]) if c.get("serie") else cfg["series"].get(r.tipo)
    if r.tipo in cfg["series"] and r.serie != cfg["series"][r.tipo]:
        a(f"La serie {r.serie} se ha puesto a mano: a «{TIPOS[r.tipo]}» le toca la {cfg['series'][r.tipo]}.")
    if r.tipo is None:
        e("No tiene IVA y no sé por qué. Elige el tipo en «Corregir datos».")
    if r.tipo == "exenta":
        e("Exenta o no sujeta: no se importa con este programa. Regístrala a mano en FactuSOL. "
          "Si en realidad es otro tipo, cámbialo en «Corregir datos».")
    if r.tipo not in (None, "normal") and f.bases:
        e("Lleva IVA repercutido, pero está marcada como operación sin IVA.")
    if r.tipo == "normal" and not f.bases and f.importes_ok:
        e("Está marcada como normal, pero no lleva IVA.")
    if r.tipo == "normal" and nif and not nif_espanol(nif):
        a("Proveedor extranjero que cobra IVA español: compruébalo.")
    if prov and prov.get("tipo") and r.tipo and prov["tipo"] != r.tipo:
        a(f"Este proveedor suele ser «{TIPOS[prov['tipo']]}» y esta sale como «{TIPOS[r.tipo]}».")
    if r.tipo == "isp" and cfg["clave_isp"] is None:
        e("Falta confirmar con DELSOL la clave de operación de la ISP y ponerla en Ajustes.")
    if r.tipo == "importacion":
        a("Importación: el IVA suele venir en el DUA, no en esta factura. Consúltalo con tu asesoría.")
    if r.tipo not in (None, "normal", "exenta"):
        a(f"{TIPOS[r.tipo]}: la importación de este tipo no está probada en FactuSOL. "
          "Pruébala primero en una empresa ficticia.")

    # Importes
    t = normalizar(f.texto)
    if any(any(_numeros(l[m.start():])) for l in t.splitlines()
           if (m := re.search(r"recargo( de)? equivalencia|\br\.? ?e\.? *\d", l))):
        e("Parece llevar recargo de equivalencia, que este prototipo no trata.")
    if not f.importes_ok:
        e("Los importes no cuadran: base + IVA − retención no da el total impreso.")
    if f.bases and f.base_sin_iva:
        e("Tiene una parte sin IVA (exenta, no sujeta o suplidos): regístrala a mano en FactuSOL.")
    if f.ret_importe and not cfg["tipo_retencion"]:
        a("Lleva retención: indica su tipo en Ajustes o complétalo en FactuSOL.")
    if (f.total is not None and f.total < 0) or re.search(r"rectificativa|\babono\b", t):
        a("Parece rectificativa o abono: comprueba signos y stock.")
    fuera = [k for k in f.bases if str(k) not in cfg["tipos_iva"]]
    if fuera:
        e(f"Tipo de IVA no configurado: {', '.join(map(str, fuera))} %.")

    # Líneas
    if not f.lineas:
        e("No he podido leer los artículos de la tabla.")
    por_tipo = {}
    unico = next(iter(f.bases)) if len(f.bases) == 1 and not f.base_sin_iva else None
    for i, l in enumerate(f.lineas, 1):
        if l.iva is None:
            l.iva = unico if unico is not None else (Decimal(0) if not f.bases else None)
        if l.cantidad is None or l.precio is None:
            e(f"Línea {i}: falta la cantidad o el precio.")
        else:
            if abs(redondear(l.cantidad * l.precio * (1 - l.dto / 100)) - l.total) > TOLERANCIA:
                e(f"Línea {i}: cantidad × precio no da el total.")
            if redondear(l.precio) != l.precio or redondear(l.cantidad) != l.cantidad:
                a(f"Línea {i}: tiene más de 2 decimales y FactuSOL solo admite 2; se redondeará.")
        if l.iva is None:
            e(f"Línea {i}: no sé qué IVA lleva.")
        else:
            por_tipo[l.iva] = por_tipo.get(l.iva, Decimal(0)) + l.total
        art = almacen.articulo(r.proveedor, l) if r.proveedor else None
        if art and almacen.articulos and art not in almacen.articulos:
            e(f"Línea {i}: el artículo {art} no está en tu listado de FactuSOL.")
        if art is None and r.proveedor and almacen.articulos:
            a(f"Línea {i}: «{l.ref or l.descripcion[:40]}» no está registrado. Irá SIN artículo y NO sumará stock. "
              "Si es de los que llevas en stock (pilas, cintas…), haz doble clic y asígnalo.")
        elif art is None:
            e(f"Línea {i}: no sé qué artículo tuyo es «{l.ref or l.descripcion[:40]}». Haz doble clic en ella.")
        elif art == "":
            a(f"Línea {i}: irá sin artículo, no moverá stock.")
        r.articulos.append(art)
    if f.lineas and f.importes_ok and all(l.iva is not None for l in f.lineas):
        esperado = {k: b for k, (b, _) in f.bases.items()}
        if f.base_sin_iva:
            esperado[Decimal(0)] = f.base_sin_iva
        if any(abs(por_tipo.get(k, Decimal(0)) - esperado.get(k, Decimal(0))) > TOLERANCIA
               for k in por_tipo.keys() | esperado.keys()):
            e("La suma de las líneas no coincide con las bases (¿portes o descuento general?).")
    return r

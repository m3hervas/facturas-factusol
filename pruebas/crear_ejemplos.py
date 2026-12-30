"""Crea facturas inventadas con diseños distintos. Empresas y NIF ficticios."""
import sys
from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

CLIENTE = ["Cliente: Mi Empresa de Prueba, S.L.", "NIF: A00000000"]


def pdf(ruta, textos):
    """textos: [(x, y, texto, 'i'|'d')]; None salta de página."""
    c = canvas.Canvas(str(ruta), pagesize=A4)
    c.setFont("Helvetica", 9)
    for t in textos:
        if t is None:
            c.showPage()
            c.setFont("Helvetica", 9)
        else:
            (c.drawRightString if t[3] == "d" else c.drawString)(t[0], 842 - t[1], t[2])
    c.save()


def bloque(x, y, lineas, paso=14):
    return [(x, y + i * paso, l, "i") for i, l in enumerate(lineas)]


def tabla(y, columnas, filas, paso=16):
    """columnas: [(x, título, alineación)]"""
    out = [(x, y, t, a) for x, t, a in columnas]
    for i, fila in enumerate(filas, 1):
        out += [(x, y + i * paso, v, a) for (x, _, a), v in zip(columnas, fila) if v]
    return out


REF = [(40, "Ref.", "i"), (120, "Descripción", "i"), (380, "Cant.", "d"), (460, "Precio", "d"), (550, "Total", "d")]


def crear(d):
    d = Path(d)
    d.mkdir(parents=True, exist_ok=True)
    # 1. La del ejemplo explicado
    pdf(d / "1_normal.pdf", bloque(40, 50, ["Suministros Ejemplo, S.L.", "NIF B00000000", "Tel. 910 000 000"]) +
        bloque(330, 50, ["Factura A-2026/154", "Fecha: 15/12/2026", "Vencimiento: 15/01/2027"]) +
        bloque(330, 110, CLIENTE) +
        tabla(180, REF, [("TOR-M8", "Caja tornillos M8", "10", "8,20 €", "82,00 €"),
                         ("GUA-09", "Guantes talla 9", "20", "3,50 €", "70,00 €")]) +
        bloque(400, 300, ["Base imponible 152,00 €", "IVA 21 % 31,92 €", "TOTAL 183,92 €"]))
    # 2. Dos tipos de IVA, descuentos, cantidad a la izquierda, totales en tabla y descripción en dos renglones
    cols = [(40, "Código", "i"), (130, "Uds.", "d"), (150, "Concepto", "i"), (370, "Precio", "d"),
            (425, "Dto.", "d"), (475, "IVA", "d"), (550, "Importe", "d")]
    pdf(d / "2_dos_ivas.pdf", bloque(40, 50, ["DISTRIBUCIONES INVENTADAS SA", "C.I.F.: J-00000000"]) +
        bloque(40, 90, CLIENTE) + [(330, 50, "Nº Factura", "i"), (430, 50, "Fecha", "i"),
                                    (330, 64, "FV26-00891", "i"), (430, 64, "03-12-2026", "i")] +
        tabla(150, cols, [("1001", "100", "Aceite oliva 1 L", "5,00", "10%", "4%", "450,00"),
                          ("", "", "formato hostelería", "", "", "", ""),
                          ("2040", "1.250", "Servilletas 40x40", "0,80", "", "21%", "1.000,00")]) +
        tabla(280, [(200, "Base imponible", "d"), (270, "% IVA", "d"), (350, "Cuota IVA", "d")],
              [("450,00", "4,00", "18,00"), ("1.000,00", "21,00", "210,00")]) +
        [(400, 350, "Total factura:", "i"), (550, 350, "1.678,00 EUR", "d")])
    # 3. Intracomunitaria en inglés
    pdf(d / "3_intracomunitaria.pdf", bloque(40, 50, ["Muster Beispiel GmbH", "VAT ID: DE000000000"]) +
        bloque(330, 50, ["Invoice No: RE-88120", "Date: 2026-12-10", "Customer VAT: ESA00000000"]) +
        tabla(180, [(40, "Item", "i"), (120, "Description", "i"), (380, "Qty", "d"), (460, "Price", "d"),
                    (550, "Amount", "d")], [("X-77", "Hydraulic pump", "2", "1,250.00", "2,500.00")]) +
        bloque(40, 280, ["Intra-Community supply, VAT exempt. Reverse charge."]) +
        bloque(400, 260, ["Total 2,500.00 EUR"]))
    # 4. ISP nacional
    pdf(d / "4_isp.pdf", bloque(40, 50, ["Reformas Ficticias, S.L.", "NIF: U00000000"]) +
        bloque(330, 50, ["FACTURA Nº 2026-31", "Fecha de factura: 1 de diciembre de 2026"]) + bloque(330, 100, CLIENTE) +
        tabla(180, REF, [("OBR-1", "Ejecución de obra nave 3", "1", "4.000,00", "4.000,00")]) +
        bloque(40, 260, ["Operación con inversión del sujeto pasivo, art. 84 Ley 37/1992"]) +
        bloque(400, 290, ["Total factura 4.000,00 €"]))
    # 5. Importación, sin NIF de la UE
    pdf(d / "5_importacion.pdf", bloque(40, 50, ["Sample Trading Co Ltd", "Shenzhen, China"]) +
        bloque(330, 50, ["Invoice No. SZ20261201", "Date: 01/12/2026"]) + bloque(330, 100, CLIENTE) +
        tabla(180, [(40, "Item", "i"), (120, "Description", "i"), (380, "Qty", "d"), (460, "Price", "d"),
                    (550, "Amount", "d")], [("LED-5", "LED lamp", "500", "1.20", "600.00")]) +
        bloque(400, 260, ["Total 600.00 EUR"]))
    # 6. Con retención
    pdf(d / "6_retencion.pdf", bloque(40, 50, ["Persona Inventada", "NIF 00000000T"]) +
        bloque(330, 50, ["Factura: 27/2026", "Fecha 20/12/2026"]) + bloque(330, 100, CLIENTE) +
        tabla(180, REF, [("ASE", "Asesoría técnica", "4", "50,00", "200,00")]) +
        bloque(400, 260, ["Base imponible 200,00", "IVA 21% 42,00", "Retención IRPF 15% -30,00", "Total a pagar 212,00"]))
    # 7. Total impreso equivocado: tiene que detectarse
    pdf(d / "7_mal_sumada.pdf", bloque(40, 50, ["Suministros Ejemplo, S.L.", "NIF B00000000"]) +
        bloque(330, 50, ["Factura A-2026/160", "Fecha: 18/12/2026"]) + bloque(330, 100, CLIENTE) +
        tabla(180, REF, [("TOR-M8", "Caja tornillos M8", "10", "8,20", "82,00")]) +
        bloque(400, 260, ["Base imponible 82,00", "IVA 21 % 17,22", "TOTAL 109,22"]))
    # 8. Dos páginas
    f = [(f"P{i:03}", f"Pieza número {i}", "2", "1,50", "3,00") for i in range(1, 61)]
    pie = ["Suministros Ejemplo, S.L.", "NIF B00000000"]
    cab = bloque(330, 50, ["Factura A-2026/170", "Fecha: 19/12/2026"]) + bloque(330, 90, CLIENTE)
    pdf(d / "8_dos_paginas.pdf", bloque(40, 50, pie) + cab + tabla(150, REF, f[:38]) + [(550, 790, "Suma y sigue 114,00", "d")] +
        [None] + bloque(40, 50, pie) + cab + tabla(150, REF, f[38:]) +
        bloque(400, 600, ["Base imponible 180,00", "IVA 21 % 37,80", "TOTAL 217,80"]))
    # 9. Sin texto (como un escaneado)
    pdf(d / "9_escaneada.pdf", [])

    # 10. Exenta y 11. con una parte exenta: se registran a mano
    pdf(d / "10_exenta.pdf", bloque(40, 50, ["Suministros Ejemplo, S.L.", "NIF B00000000"]) +
        bloque(330, 50, ["Factura A-2026/180", "Fecha: 20/12/2026"]) + bloque(330, 100, CLIENTE) +
        tabla(180, REF, [("CUR", "Curso de formación", "1", "300,00", "300,00")]) +
        bloque(40, 260, ["Operación exenta de IVA, art. 20 Ley 37/1992"]) + bloque(400, 290, ["TOTAL 300,00"]))
    pdf(d / "11_parte_exenta.pdf", bloque(40, 50, ["Suministros Ejemplo, S.L.", "NIF B00000000"]) +
        bloque(330, 50, ["Factura A-2026/181", "Fecha: 20/12/2026"]) + bloque(330, 100, CLIENTE) +
        tabla(180, REF, [("TOR-M8", "Caja tornillos M8", "10", "8,20", "82,00"), ("SUP", "Suplido", "1", "15,00", "15,00")]) +
        bloque(400, 260, ["Base imponible 82,00", "IVA 21 % 17,22", "Suplidos 15,00", "TOTAL 114,22"]))

    # 12 y 13. IVA por códigos, tres totales en una línea y todas las menciones impresas aunque vayan a cero
    for nombre, cod, base, cuota, total in (("12_codigos_iva", "TG", "100,00", "21,00", "121,00"),
                                            ("13_codigos_isp", "ISP", "0,00", "0,00", "100,00")):
        pdf(d / f"{nombre}.pdf", bloque(330, 50, ["Facturado a: Mi Empresa de Prueba, S.L.", "CIF/NIF: A00000000"]) +
            bloque(33, 50, [f"Factura: VF{nombre[:2]}001", "Fecha: 15/12/2026", "Nº Cliente: CL001", "Nº Pedido: VP001"]) +
            tabla(200, [(32, "Nº", "i"), (100, "Descripcion", "i"), (366, "Cantidad", "d"), (384, "IVA", "i"),
                        (479, "Precio Venta", "d"), (549, "Importe", "d")],
                  [("MN001", 'MONITOR 24" IPS', "2", "", "50,00 €", "100,00 €"), ("", "S/N: 000AAA", "", "", "", "")]) +
            [(403, 216, cod, "i")] + bloque(33, 400, [
                "Códigos Descripción Base Imponible % IVA Importe IVA", f"TG IVA 21% {base} € 21% {cuota} €",
                "RE Recargo Equivalencia 0,00 €", "EX Exento / No sujeto 0,00 € 0%",
                f"ISP IVA Revendedor / Inversion del Sujeto Pasivo {'100,00' if cod == 'ISP' else '0,00'} € 0%",
                f"Total Base imponible: 100,00 € Total IVA: {cuota} € Total Factura: {total} €"]) +
            bloque(38, 760, ["Suministros Ejemplo S.A. CIF : B00000000"]))


if __name__ == "__main__":
    crear(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).parent / "ejemplos")

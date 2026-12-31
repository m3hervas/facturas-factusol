"""Pruebas de extremo a extremo con las facturas inventadas."""
import shutil
import sys
import tempfile
import unittest
from datetime import date
from decimal import Decimal as D
from pathlib import Path

sys.path[:0] = [str(Path(__file__).parent.parent), str(Path(__file__).parent)]
import openpyxl
from odf.opendocument import load
from odf.table import TableCell, TableRow

from crear_ejemplos import crear
from facturas.almacen import Almacen, leer_listado
from facturas.exportar import col, generar
from facturas.lectura import buscar_numero, leer_fecha, leer_pdf, nif_espanol, numero
from facturas.validacion import revisar


def abrir(ruta):
    """Las filas de un .xlsx, con "" en las celdas vacías."""
    return [["" if x is None else x for x in f] for f in openpyxl.load_workbook(ruta).active.values]


class Pruebas(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.a = a = Almacen(self.tmp)
        crear(a.pendientes)
        a.config["nif_propio"] = "A00000000"
        a.proveedores = {c: {"nombre": n, "nif": nif, "tipo": t, "alias": al} for c, n, nif, t, al in (
            ("12", "Suministros Ejemplo", "B00000000", "normal", ""), ("13", "Distribuciones", "J00000000", "normal", ""),
            ("14", "Muster", "DE000000000", "intracomunitaria", ""), ("15", "Reformas", "U00000000", "isp", ""),
            ("16", "Sample", "", "importacion", "Sample Trading Co"), ("17", "Persona", "00000000T", "normal", ""))}

    def rev(self, n, asignar=True):
        ruta = next(self.a.pendientes.glob(f"{n}_*.pdf"))
        r = revisar(leer_pdf(ruta), self.a)
        if asignar and r.proveedor:
            for i, l in enumerate(r.factura.lineas, 1):
                self.a.equivalencias.setdefault(self.a.clave_articulo(r.proveedor, l), f"ART{n}{i:03}")
            r = revisar(leer_pdf(ruta), self.a)
        return ruta, r

    def test_basicos(self):
        for s, v in {"1.234,56": "1234.56", "1,234.56": "1234.56", "12": "12", "8,20€": "8.20", "1.250": "1250",
                     "-3,5": "-3.5", "0.80": "0.80", "(5,00)": "-5.00"}.items():
            self.assertEqual(numero(s), D(v), s)
        self.assertIsNone(numero("M8"))
        self.assertIsNone(leer_fecha("31/02/2026"))
        self.assertTrue(nif_espanol("00000000T"))
        self.assertFalse(nif_espanol("B00000001"))

    def test_numero_no_confunde_otros(self):
        for t, v in {"Albarán nº 555": "", "Total factura: 1.678,00": "", "Pedido Nº 77\nFactura nº F-9": "F-9",
                     "Fecha factura: 01/12/2026": "", "Factura núm. 26/0045": "26/0045"}.items():
            self.assertEqual(buscar_numero(t, []), v, t)

    def test_1_normal(self):
        _, r = self.rev(1)
        f = r.factura
        self.assertEqual((r.errores, r.avisos), ([], []))
        self.assertEqual((r.proveedor, f.numero, f.fecha, r.tipo, f.total),
                         ("12", "A-2026/154", date(2026, 12, 15), "normal", D("183.92")))
        self.assertEqual([(l.ref, l.descripcion, l.cantidad, l.precio) for l in f.lineas],
                         [("TOR-M8", "Caja tornillos M8", 10, D("8.20")), ("GUA-09", "Guantes talla 9", 20, D("3.50"))])

    def test_articulo_desconocido_bloquea(self):
        self.assertEqual(sum("no sé qué artículo" in e for e in self.rev(1, asignar=False)[1].errores), 2)

    def test_2_dos_ivas(self):
        _, r = self.rev(2)
        f = r.factura
        self.assertEqual(r.errores, [])
        self.assertEqual((f.numero, f.fecha), ("FV26-00891", date(2026, 12, 3)))
        self.assertEqual(f.bases, {D(4): (D(450), D(18)), D(21): (D(1000), D(210))})
        self.assertEqual(f.lineas[0].descripcion, "Aceite oliva 1 L formato hostelería")
        self.assertEqual([(l.cantidad, l.dto, l.iva) for l in f.lineas], [(100, 10, 4), (1250, 0, 21)])

    def test_tipos_especiales(self):
        for n, tipo, num in ((3, "intracomunitaria", "RE-88120"), (4, "isp", "2026-31"), (5, "importacion", "SZ20261201")):
            _, r = self.rev(n)
            self.assertEqual((r.tipo, r.factura.numero), (tipo, num))
            self.assertTrue(any("no está probada" in a for a in r.avisos))
            self.assertEqual(len(r.errores), 1 if n == 4 else 0, r.errores)  # la ISP espera su clave

    def test_6_retencion(self):
        _, r = self.rev(6)
        self.assertEqual(r.errores, [])
        self.assertEqual((r.factura.ret_pct, r.factura.ret_importe, r.factura.total), (15, 30, 212))

    def test_7_y_9_se_bloquean(self):
        self.assertTrue(any("no cuadran" in e for e in self.rev(7)[1].errores))
        self.assertTrue(any("escaneado" in e for e in self.rev(9)[1].errores))

    def test_8_dos_paginas(self):
        _, r = self.rev(8)
        self.assertEqual((r.errores, len(r.factura.lineas), r.factura.total), ([], 60, D("217.80")))

    def test_tanda(self):
        self.a.config["clave_isp"] = 9
        lote = [self.rev(n) for n in (1, 2, 3, 4, 5, 6, 8)]
        destino = generar(lote, self.a)
        h = abrir(destino / "FRE.xlsx")
        g = lambda i, c: h[i][col(c)]
        self.assertEqual(len(h), 7)
        self.assertEqual([g(0, c) for c in ("A", "B", "C", "F", "O", "AS", "AV", "AY", "BJ")],
                         [1, 900001, "A-2026/154", 12, 0, 152, 21, 31.92, 183.92])
        self.assertEqual(g(0, "E").date(), date(2026, 12, 15))
        self.assertEqual([g(1, c) for c in ("AS", "AU", "AX", "BA")], [1000, 450, 4, 18])
        self.assertEqual([(g(i, "O"), g(i, "CO"), g(i, "CR")) for i in (2, 3, 4)], [(2, 0, 1), (1, 9, 0), (3, 0, 0)])
        self.assertEqual((g(5, "BH"), g(5, "BI")), (15, 30))
        l = abrir(destino / "LFR.xlsx")
        self.assertEqual(len(l), 2 + 2 + 1 + 1 + 1 + 1 + 60)
        self.assertEqual(l[0], [1, 900001, 1, "ART1001", "Caja tornillos M8", 10, 0, 0, 0, 8.2, 82, "", "", 0])
        self.assertEqual([l[i][col("N")] for i in (2, 3)], [2, 0])  # 4 % es el tercer tipo; 21 %, el primero
        for nombre, hoja in (("FRE", h), ("LFR", l)):  # el .ods lleva lo mismo que el .xlsx
            filas = load(destino / f"{nombre}.ods").getElementsByType(TableRow)
            self.assertEqual(len(filas), len(hoja))
            for i, fila in enumerate(filas):
                for j, c in enumerate(fila.getElementsByType(TableCell)[:len(hoja[i])]):
                    v = hoja[i][j]
                    if c.getAttribute("valuetype") == "float":
                        self.assertAlmostEqual(float(c.getAttribute("value")), v)
                    elif c.getAttribute("valuetype") == "string":
                        self.assertEqual(str(c), v)
        self.assertEqual(self.a.config["siguiente_numero"], 900008)
        self.assertEqual(len(list(self.a.pendientes.glob("*.pdf"))), 6)
        # repetida, tras reabrir el programa
        crear(self.a.pendientes)
        self.a.guardar("proveedores", "equivalencias")
        b = Almacen(self.tmp)
        b.config["nif_propio"] = "A00000000"
        r = revisar(leer_pdf(self.a.pendientes / "1_normal.pdf"), b)
        self.assertTrue(any("duplicada" in e for e in r.errores))
        b.deshacer_ultima_tanda()
        self.assertEqual(b.historial, [])

    def test_serie_segun_tipo(self):
        self.a.config["clave_isp"] = 9
        lote = [self.rev(n) for n in (1, 4, 3, 5)]        # nacional, ISP, intracomunitaria, importación
        ruta = self.rev(8)[0]
        lote.append((ruta, revisar(leer_pdf(ruta), self.a, {"serie": "7"})))  # cambiada a mano
        self.assertTrue(any("a mano" in x for x in lote[-1][1].avisos))
        destino = generar(lote, self.a)
        fre = abrir(destino / "FRE.xlsx")
        lfr = abrir(destino / "LFR.xlsx")
        claves = [tuple(f[:2]) for f in fre]
        self.assertEqual(claves, [(1, 900001), (2, 900002), (3, 900003), (4, 900004), (7, 900005)])
        self.assertEqual({tuple(f[:2]) for f in lfr}, set(claves))

    def test_serie_cambia_al_corregir_el_tipo(self):
        r = revisar(leer_pdf(self.a.pendientes / "4_isp.pdf"), self.a, {"tipo": "importacion", "serie": ""})
        self.assertEqual(r.serie, 4)

    def test_exentas_se_bloquean(self):
        for n, texto in ((10, "Exenta o no sujeta"), (11, "parte sin IVA")):
            lote = self.rev(n)
            self.assertTrue(any(texto in e for e in lote[1].errores), lote[1].errores)
            with self.assertRaises(ValueError):
                generar([lote], self.a)

    def test_isp_deducible(self):
        self.a.config["clave_isp"] = 9
        h = abrir(generar([self.rev(4)], self.a) / "FRE.xlsx")
        self.assertEqual([h[0][col(c)] for c in ("A", "O", "AS", "AY", "BU", "CO")], [2, 1, 4000, 0, 0, 9])

    def test_listado_proveedores_pdf(self):
        from crear_ejemplos import pdf
        cab = [(24, 80, "Cód", "i"), (44, 80, "Nombre", "i"), (178, 80, "Dirección", "i"), (459, 80, "Teléfono", "i"), (514, 80, "N.I.F.", "i")]
        pdf(self.tmp / "p.pdf", [(24, 40, "Listado de Proveedores", "i")] + cab + [
            (39, 95, "7", "d"), (44, 95, "Uno de Prueba SL", "i"), (178, 95, "C/ Falsa, 12", "i"), (514, 95, "B-00000000", "i"),
            None] + cab + [(39, 95, "1502", "d"), (44, 95, "Dos SA", "i"), (178, 95, "C/ Otra 3", "i")])
        self.assertEqual(leer_listado(self.tmp / "p.pdf"), [("7", "Uno de Prueba SL", "B00000000"), ("1502", "Dos SA", "")])

    def test_nif_repetido_pide_elegir(self):
        self.a.proveedores["99"] = {"nombre": "Repetido", "nif": "B00000000", "tipo": "", "alias": ""}
        r = self.rev(1)[1]
        self.assertIsNone(r.proveedor)
        self.assertTrue(any("más de un proveedor" in e for e in r.errores))

    def test_nif_ue_sin_prefijo(self):
        self.a.proveedores["14"]["nif"] = "000000000"     # en FactuSOL, sin el DE
        r = self.rev(3)[1]
        self.assertEqual((r.proveedor, r.tipo, r.serie), ("14", "intracomunitaria", 3))

    def test_buscar_articulo(self):
        from facturas.app import filtrar
        o = ["1 · Tornillo M8 inox", "2 · Batería móvil", "3 · Tornillo M6"]
        self.assertEqual(filtrar(o, "m8 torn"), o[:1])
        self.assertEqual(filtrar(o, "bateria"), o[1:2])

    def test_cambiar_de_proveedor_no_pisa_sus_datos(self):
        antes = dict(self.a.proveedores["13"])
        self.a.asignar_proveedor("12", "13", "Suministros Ejemplo", "B00000000", "normal", "")
        self.assertEqual(self.a.proveedores["13"], antes)
        self.a.asignar_proveedor(None, "50", "Nuevo", "U00000000", "normal", "")
        self.assertEqual(self.a.proveedores["50"]["nombre"], "Nuevo")

    def test_telefono_no_gana_al_nif(self):
        self.a.proveedores["98"] = {"nombre": "Extranjero", "nif": "910000000", "tipo": "", "alias": ""}
        self.assertEqual(self.a.buscar_proveedor(["B00000000"], "NIF B00000000 Tel 910000000"), "12")

    def test_nif_partido_o_vertical(self):
        for t in ("CIF B00 000 000", "C.I.F.B-00.000.000", "NIFB00000000"):
            self.assertEqual(self.a.buscar_proveedor([], t), "12", t)
        from reportlab.pdfgen import canvas
        for giro in (90, 270):
            ruta = self.tmp / f"v{giro}.pdf"
            c = canvas.Canvas(str(ruta))
            c.drawString(200, 700, "Factura V-1")
            c.saveState(); c.translate(20, 400); c.rotate(giro)
            c.drawString(0, 0, "Registro Mercantil de Madrid - CIF B-00000000"); c.restoreState()
            c.save()
            f = leer_pdf(ruta)
            self.assertEqual((f.numero, self.a.buscar_proveedor(f.nifs, f.texto)), ("V-1", "12"))

    def test_codigos_de_iva(self):
        r = self.rev(12)[1]
        self.assertEqual((r.errores, r.tipo, r.serie, r.factura.total), ([], "normal", 1, D(121)))
        l = r.factura.lineas[0]
        self.assertEqual((l.ref, l.cantidad, l.precio, l.iva, l.total), ("MN001", 2, 50, 21, 100))
        self.a.config["clave_isp"] = 9
        r = self.rev(13)[1]                      # el mismo diseño, pero ahora sí es ISP
        self.assertEqual((r.errores, r.tipo, r.serie, r.factura.total), ([], "isp", 2, D(100)))

    def test_recargo_de_verdad_se_bloquea(self):
        f = leer_pdf(next(self.a.pendientes.glob("12_*")))
        f.texto = f.texto.replace("Equivalencia 0,00", "Equivalencia 5,20")
        self.assertTrue(any("recargo" in e for e in revisar(f, self.a).errores))

    def test_solo_los_registrados_llevan_codigo(self):
        self.a.articulos = {"1001": "Tornillos", "GUA-09": "Guantes", "9": "Otro"}
        r = self.rev(1, asignar=False)[1]
        self.assertEqual((r.errores, r.articulos), ([], [None, "GUA-09"]))
        self.assertEqual(sum("NO sumará stock" in x for x in r.avisos), 1)
        l = abrir(generar([self.rev(1, asignar=False)], self.a) / "LFR.xlsx")
        self.assertEqual([l[i][col("D")] for i in (0, 1)], ["", "GUA-09"])
        self.assertEqual([l[i][col("E")] for i in (0, 1)], ["Caja tornillos M8", "Guantes talla 9"])

    def test_codigo_de_barras_y_codigos_cortos(self):
        from facturas.lectura import Linea
        self.a.articulos = {"8400000000000": "Pilas", "9": "Otro"}
        self.assertEqual(self.a.articulo("12", Linea("X1", "Pila AA EAN: 8400000000000")), "8400000000000")
        self.assertIsNone(self.a.articulo("12", Linea("9", "Cosa")))

    def test_no_exporta_con_errores(self):
        with self.assertRaises(ValueError):
            generar([self.rev(7)], self.a)
        self.assertEqual(list(self.a.importar.iterdir()), [])

    def test_listado(self):
        import openpyxl
        w = openpyxl.Workbook()
        for f in (["Listado de artículos"], [], ["Código", "Descripción", "Stock"], [1001, "Tornillos", 5]):
            w.active.append(f)
        w.save(self.tmp / "l.xlsx")
        self.assertEqual(leer_listado(self.tmp / "l.xlsx"), [("1001", "Tornillos", "")])


if __name__ == "__main__":
    unittest.main()

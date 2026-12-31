"""Maneja la ventana real con datos de prueba y guarda una captura (argumento 1)."""
import shutil, sys, tempfile, time
from pathlib import Path
sys.path[:0] = [str(Path(__file__).parent.parent), str(Path(__file__).parent)]
from PIL import ImageGrab
from crear_ejemplos import crear
from facturas import app as m
from facturas.almacen import Almacen

tmp = Path(tempfile.mkdtemp())
a = Almacen(tmp)
crear(a.pendientes)
a.config["nif_propio"] = "A00000000"
a.proveedores = {"12": {"nombre": "Suministros Ejemplo, S.L.", "nif": "B00000000", "tipo": "normal", "alias": ""}}
a.articulos = {"1001": "Tornillos M8", "1002": "Guantes T9"}
a.equivalencias = {"12|tor-m8": "1001"}
dichos = []
for n in ("showinfo", "showwarning", "showerror"):
    setattr(m.messagebox, n, lambda t, x="", **k: dichos.append(t))
m.messagebox.askyesno = lambda *x, **k: True
m.os.startfile = lambda *x: None
v = m.App(a)
fallos = []
v.report_callback_exception = lambda *e: fallos.append(e)


def esperar():
    fin = time.time() + 20
    while time.time() < fin:
        v.update(); time.sleep(.02)
        if not v.ocupado and v.facturas:
            return
    raise SystemExit("La lectura no termina")


time.sleep(.2); v.update(); esperar(); v.update()
k1 = next(k for k in v.facturas if "1_normal" in k)
v.lista.selection_set(k1); v.update()
assert any("GUA-09" in e and "NO sumará stock" in e for e in v.facturas[k1][0].avisos)
k7 = next(k for k in v.facturas if "7_mal" in k)
v.lista.selection_set(k7); v.aprobar(); assert k7 not in v.aprobadas   # con errores no se deja aprobar
v.lista.selection_set(k1); v.update()


class Form:                                         # responde al diálogo de artículo
    def __init__(self, *x): self.datos = {"codigo": "1002 · Guantes T9"}


m.Formulario = Form
v.lineas.selection_set("1"); v.asignar_articulo(); esperar(); v.update()
v.lista.selection_set(k1); v.aprobar(); v.update()
Form.__init__ = lambda s, *x: setattr(s, "datos", {"numero": "A-2026/154", "fecha": "15/12/2026", "tipo": "Normal", "serie": "4"})
v.corregir(); esperar(); v.update()
assert v.facturas[k1][0].serie == 4 and k1 not in v.aprobadas   # al corregir hay que volver a aprobar
v.lista.selection_set(k1); v.aprobar(); v.update()
assert k1 in v.aprobadas, v.facturas[k1][0].errores
v.lift(); v.update()
if len(sys.argv) > 1:
    ImageGrab.grab(window=v.winfo_id()).save(sys.argv[1])
v.exportar(); esperar(); v.update()
assert len(list(a.importar.glob("*/FRE.ods"))) == 1 and "Tanda generada" in dichos and k1 not in v.facturas
assert not fallos, fallos
v.destroy(); shutil.rmtree(tmp, True)
print("Ventana: bien")

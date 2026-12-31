"""Ventana de revisión de facturas."""
import os
import queue
import shutil
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .almacen import Almacen, leer_listado, libre
from .exportar import generar
from .lectura import leer_fecha, leer_pdf, limpiar_nif, normalizar
from .validacion import IMPORTABLES, TIPOS, revisar


ORDEN_SERIES = ("normal", "isp", "intracomunitaria", "importacion")


def euros(x):
    return "" if x is None else f"{x:,.2f} €".replace(",", "·").replace(".", ",").replace("·", ".")


def serie_valida(s):
    """Una cifra del 1 al 9, o vacío para que la decida el tipo."""
    if s == "" or (len(s) == 1 and s in "123456789"):
        return True
    messagebox.showerror("Serie", "La serie tiene que ser un número del 1 al 9.")
    return False


def filtrar(opciones, texto):
    """Opciones que contienen todas las palabras escritas, en cualquier orden y sin mirar tildes."""
    palabras = normalizar(texto).split()
    return [o for o in opciones if all(p in normalizar(o) for p in palabras)]


class Formulario(tk.Toplevel):
    """Diálogo sencillo. campos: [(clave, etiqueta, valor, opciones|None)]. Resultado en .datos."""

    def __init__(self, padre, titulo, campos, nota=""):
        super().__init__(padre)
        self.title(titulo)
        self.resizable(False, False)
        self.transient(padre)
        self.datos, self.vars = None, {}
        marco = ttk.Frame(self, padding=16)
        marco.pack()
        if nota:
            ttk.Label(marco, text=nota, wraplength=430).grid(columnspan=2, sticky="w", pady=(0, 10))
        for clave, etiqueta, valor, opciones in campos:
            f = marco.grid_size()[1]
            ttk.Label(marco, text=etiqueta).grid(row=f, column=0, sticky="w", padx=(0, 12), pady=4)
            v = self.vars[clave] = tk.StringVar(value=valor)
            if opciones is None:
                w = ttk.Entry(marco, textvariable=v, width=42)
            else:
                w = ttk.Combobox(marco, textvariable=v, values=opciones, width=60 if len(opciones) > 20 else 40)
                if len(opciones) > 20:
                    w.bind("<KeyRelease>", lambda _, w=w, o=opciones: w.config(values=filtrar(o, w.get())))
            w.grid(row=f, column=1, pady=4)
            if len(self.vars) == 1:
                w.focus_set()
        pie = ttk.Frame(marco)
        pie.grid(columnspan=2, sticky="e", pady=(12, 0))
        ttk.Button(pie, text="Cancelar", command=self.destroy).pack(side="right")
        ttk.Button(pie, text="Guardar", command=self._ok).pack(side="right", padx=8)
        self.bind("<Return>", lambda _: self._ok())
        self.bind("<Escape>", lambda _: self.destroy())
        self.grab_set()
        padre.wait_window(self)

    def _ok(self):
        self.datos = {k: v.get().strip() for k, v in self.vars.items()}
        self.destroy()


class App(tk.Tk):
    def __init__(self, almacen=None):
        super().__init__()
        self.alm = almacen or Almacen()
        self.title("Facturas de compra → FactuSOL")
        self.geometry("1180x720")
        self.facturas = {}   # ruta -> (Revision, huella)
        self.aprobadas = set()
        self.cola = queue.Queue()
        self.ocupado = False
        self._construir()
        self.after(100, self.actualizar)

    # --- ventana ---
    def _construir(self):
        ttk.Style(self).configure("Treeview", rowheight=25)
        barra = ttk.Frame(self, padding=8)
        barra.pack(fill="x")
        for texto, orden in (("Añadir PDF", self.anadir), ("Actualizar", self.actualizar),
                             ("Abrir PDF", self.abrir), ("Proveedor", self.editar_proveedor),
                             ("Corregir datos", self.corregir), ("Aprobar / quitar", self.aprobar)):
            ttk.Button(barra, text=texto, command=orden).pack(side="left", padx=3)
        ttk.Button(barra, text="GENERAR FICHEROS", command=self.exportar).pack(side="right", padx=3)
        menu = tk.Menu(self, tearoff=0)
        for texto, orden in (("Importar listado de proveedores…", lambda: self.listado("proveedores")),
                             ("Importar listado de artículos…", lambda: self.listado("articulos")),
                             ("Deshacer la última tanda…", self.deshacer), ("Ajustes…", self.ajustes)):
            menu.add_command(label=texto, command=orden)
        b = ttk.Menubutton(barra, text="Más", menu=menu)
        b.pack(side="right", padx=3)

        panel = ttk.PanedWindow(self, orient="vertical")
        panel.pack(fill="both", expand=True, padx=8)
        self.lista = self._tabla(panel, {"estado": ("Estado", 120), "serie": ("Serie", 50), "fecha": ("Fecha", 85),
                                         "prov": ("Proveedor", 240), "num": ("N.º factura", 130),
                                         "tipo": ("Tipo", 170), "total": ("Total", 100), "pdf": ("PDF", 220)}, 3)
        self.lista.bind("<<TreeviewSelect>>", lambda _: self.mostrar())
        self.lista.tag_configure("error", background="#fde2e0")
        self.lista.tag_configure("aviso", background="#fff3cd")
        self.lista.tag_configure("ok", background="#dff3e3")
        self.lineas = self._tabla(panel, {"ref": ("Ref. proveedor", 120), "desc": ("Descripción", 330),
                                          "cant": ("Cantidad", 80), "precio": ("Precio", 90), "dto": ("Dto. %", 60),
                                          "iva": ("IVA %", 60), "total": ("Total", 100),
                                          "art": ("Tu artículo (doble clic)", 230)}, 3)
        self.lineas.bind("<Double-1>", lambda _: self.asignar_articulo())
        marco = ttk.Frame(panel)
        self.notas = tk.Text(marco, height=7, wrap="word", state="disabled", relief="flat", padx=8, pady=6)
        self.notas.pack(fill="both", expand=True)
        self.notas.tag_configure("e", foreground="#a61b12")
        self.notas.tag_configure("a", foreground="#7a5600")
        panel.add(marco, weight=1)
        self.pie = ttk.Label(self, padding=8)
        self.pie.pack(fill="x")

    @staticmethod
    def _tabla(panel, columnas, peso):
        marco = ttk.Frame(panel)
        t = ttk.Treeview(marco, columns=list(columnas), show="headings", height=6)
        for c, (texto, ancho) in columnas.items():
            derecha = c in ("total", "cant", "precio", "dto", "iva")
            t.heading(c, text=texto)
            t.column(c, width=ancho, anchor="e" if derecha else "w")
        s = ttk.Scrollbar(marco, command=t.yview)
        t.configure(yscrollcommand=s.set)
        s.pack(side="right", fill="y")
        t.pack(fill="both", expand=True)
        panel.add(marco, weight=peso)
        return t

    # --- lectura (en segundo plano para no congelar la ventana) ---
    def actualizar(self):
        if self.ocupado:
            return
        self.ocupado = True
        self.pie.config(text="Leyendo facturas…")
        rutas = sorted(p for p in self.alm.pendientes.iterdir() if p.suffix.lower() == ".pdf")
        patrones = {c: p.get("patrones") for c, p in self.alm.proveedores.items() if p.get("patrones")}
        threading.Thread(target=self._leer, args=(rutas, patrones), daemon=True).start()
        self.after(100, self._esperar)

    def _leer(self, rutas, patrones):
        leidas = []
        for ruta in rutas:
            try:
                h = self.alm.huella(ruta)
                f = leer_pdf(ruta)
                prov = self.alm.correcciones.get(h, {}).get("proveedor") or \
                    self.alm.buscar_proveedor(f.nifs, f.texto)
                if prov in patrones:
                    f = leer_pdf(ruta, patrones[prov])
                leidas.append((ruta, f, h))
            except Exception as ex:  # un PDF dañado no debe impedir ver los demás
                leidas.append((ruta, ex, ""))
        self.cola.put(leidas)

    def _esperar(self):
        try:
            leidas = self.cola.get_nowait()
        except queue.Empty:
            self.after(100, self._esperar)
            return
        self.ocupado = False
        fallos = [f"{r.name}: {f}" for r, f, _ in leidas if isinstance(f, Exception)]
        self.facturas, vistas = {}, set()
        for ruta, f, h in leidas:
            if isinstance(f, Exception):
                continue
            r = revisar(f, self.alm, self.alm.correcciones.get(h), vistas)
            vistas.add((r.proveedor, normalizar(f.numero)))
            self.facturas[str(ruta)] = (r, h)
        self.aprobadas = {k for k in self.aprobadas if k in self.facturas and not self.facturas[k][0].errores}
        self.pintar()
        if fallos:
            messagebox.showwarning("PDF que no se pueden abrir", "\n".join(fallos))

    def pintar(self):
        elegida = self.elegida()
        self.lista.delete(*self.lista.get_children())
        for k, (r, _) in self.facturas.items():
            estado, tag = (("✔ Aprobada", "ok") if k in self.aprobadas else
                           ("✖ Con errores", "error") if r.errores else
                           ("! Revisar", "aviso") if r.avisos else ("Lista", ""))
            f, p = r.factura, self.alm.proveedores.get(r.proveedor)
            self.lista.insert("", "end", iid=k, tags=(tag,), values=(
                estado, r.serie or "?", f"{f.fecha:%d/%m/%Y}" if f.fecha else "?", f"{r.proveedor} · {p['nombre']}" if p else "?",
                f.numero or "?", TIPOS.get(r.tipo, "?"), euros(f.total), Path(k).name))
        if self.facturas:
            self.lista.selection_set(elegida if elegida in self.facturas else next(iter(self.facturas)))
        else:
            self.mostrar()
        self.pie.config(text=f"{len(self.facturas)} facturas pendientes · {len(self.aprobadas)} aprobadas · "
                             f"Carpeta: {self.alm.pendientes}")

    def elegida(self):
        s = self.lista.selection()
        return s[0] if s else None

    def mostrar(self):
        self.lineas.delete(*self.lineas.get_children())
        self.notas.config(state="normal")
        self.notas.delete("1.0", "end")
        k = self.elegida()
        if k in self.facturas:
            r = self.facturas[k][0]
            for i, l in enumerate(r.factura.lineas):
                art = r.articulos[i] if i < len(r.articulos) else None
                nombre = (("sin artículo · sin stock" if self.alm.articulos else "¿?") if art is None else "(sin artículo)" if art == "" else
                          f"{art} · {self.alm.articulos.get(art, '')}".rstrip(" ·"))
                self.lineas.insert("", "end", iid=str(i), values=(
                    l.ref, l.descripcion, l.cantidad if l.cantidad is not None else "?", euros(l.precio),
                    l.dto or "", "?" if l.iva is None else l.iva, euros(l.total), nombre))
            f = r.factura
            detalle = " + ".join(f"{euros(b)} al {t} % = {euros(c)}" for t, (b, c) in f.bases.items())
            self.notas.insert("end", f"Bases: {detalle or euros(f.base_sin_iva) + ' sin IVA'}"
                              + (f" · Retención {f.ret_pct} %: {euros(f.ret_importe)}" if f.ret_importe else "") + "\n")
            p = self.alm.proveedores.get(r.proveedor, {})
            self.notas.insert("end", f"NIF que aparecen en el PDF: {', '.join(f.nifs) or 'ninguno'}"
                              + (f" · NIF del proveedor elegido: {p.get('nif') or 'sin NIF'}" if p else "") + "\n")
            for x in r.errores:
                self.notas.insert("end", f"✖ {x}\n", "e")
            for x in r.avisos:
                self.notas.insert("end", f"! {x}\n", "a")
            if not r.errores and not r.avisos:
                self.notas.insert("end", "Todo cuadra.\n")
        self.notas.config(state="disabled")

    # --- acciones ---
    def anadir(self):
        for r in filedialog.askopenfilenames(filetypes=[("Facturas PDF", "*.pdf")]):
            shutil.copy2(r, libre(self.alm.pendientes / Path(r).name))
        self.actualizar()

    def abrir(self):
        if k := self.elegida():
            os.startfile(k)

    def editar_proveedor(self):
        k = self.elegida()
        if not k:
            return
        r, h = self.facturas[k]
        propio = limpiar_nif(self.alm.config["nif_propio"])
        actual = self.alm.proveedores.get(r.proveedor, {})
        nif = actual.get("nif") or next((n for n in r.factura.nifs if n != propio), "")
        d = Formulario(self, "Proveedor", [
            ("codigo", "Código en FactuSOL", r.proveedor or "", None),
            ("nombre", "Nombre", actual.get("nombre", ""), None),
            ("nif", "NIF o NIF-IVA", nif, None),
            ("tipo", "Tipo habitual", TIPOS[actual.get("tipo") or r.tipo or "normal"], IMPORTABLES),
            ("alias", "Texto que lo identifica", actual.get("alias", ""), None),
        ], "Si el proveedor es otro, cambia solo el código: el nombre y el NIF se cogen de tu listado. El texto identificativo solo hace falta si el proveedor "
           "no tiene NIF español ni de la UE: escribe su nombre tal como sale en el PDF.").datos
        if not d:
            return
        if not (d["codigo"].isdigit() and len(d["codigo"]) <= 5):
            messagebox.showerror("Proveedor", "El código tiene que ser un número de hasta 5 cifras.")
            return
        cod = str(int(d["codigo"]))
        tipo = next((t for t, n in TIPOS.items() if n == d["tipo"]), "normal")
        self.alm.asignar_proveedor(r.proveedor, cod, d["nombre"], limpiar_nif(d["nif"]), tipo, d["alias"])
        self.alm.correcciones.setdefault(h, {})["proveedor"] = cod
        self.alm.guardar("proveedores", "correcciones")
        self.aprobadas.discard(k)
        self.actualizar()

    def corregir(self):
        k = self.elegida()
        if not k:
            return
        r, h = self.facturas[k]
        f = r.factura
        d = Formulario(self, "Corregir datos", [
            ("numero", "N.º de factura", f.numero, None),
            ("fecha", "Fecha (dd/mm/aaaa)", f"{f.fecha:%d/%m/%Y}" if f.fecha else "", None),
            ("tipo", "Tipo", TIPOS.get(r.tipo, ""), IMPORTABLES),
            ("serie", "Serie (vacío = según el tipo)", self.alm.correcciones.get(h, {}).get("serie", ""), None),
        ], "Los importes no se corrigen a mano: si no cuadran, registra esa factura directamente en FactuSOL.").datos
        if not d:
            return
        if d["fecha"] and not leer_fecha(d["fecha"]):
            messagebox.showerror("Fecha", "Escribe la fecha así: 31/12/2026")
            return
        if not serie_valida(d["serie"]):
            return
        c = self.alm.correcciones.setdefault(h, {})
        c.update(serie=d["serie"], numero=d["numero"], fecha=d["fecha"])
        tipo = next((t for t, n in TIPOS.items() if n == d["tipo"]), None)
        if tipo != r.tipo:
            c["tipo"] = tipo
        self.alm.guardar("correcciones")
        self.aprobadas.discard(k)
        self.actualizar()

    def asignar_articulo(self):
        k, sel = self.elegida(), self.lineas.selection()
        if not k or not sel:
            return
        r = self.facturas[k][0]
        if not r.proveedor:
            messagebox.showinfo("Artículo", "Asigna primero el proveedor.")
            return
        l = r.factura.lineas[int(sel[0])]
        opciones = [f"{c} · {d}" for c, d in self.alm.articulos.items()]
        actual = self.alm.articulo(r.proveedor, l) or ""
        d = Formulario(self, "Artículo", [("codigo", "Tu código de artículo", actual, opciones)],
                       f"{l.ref}  {l.descripcion}\n\nSe recordará para las próximas facturas de este proveedor. "
                       "Escribe parte del nombre o del código y abre la flecha para ver solo los que coinciden. "
                       "Escribe un guion (-) si la línea no es un artículo de stock, como los portes.").datos
        if not d or not d["codigo"]:
            return
        cod = "" if d["codigo"] == "-" else d["codigo"].split(" · ")[0].strip()
        if cod and self.alm.articulos and cod not in self.alm.articulos:
            messagebox.showerror("Artículo", f"«{cod}» no está en tu listado. Elígelo en la flecha o escribe el código exacto.")
            return
        if len(cod) > 13:
            messagebox.showerror("Artículo", "FactuSOL admite como máximo 13 caracteres en el código.")
            return
        self.alm.equivalencias[self.alm.clave_articulo(r.proveedor, l)] = cod
        self.alm.guardar("equivalencias")
        self.aprobadas.discard(k)
        self.actualizar()

    def aprobar(self):
        k = self.elegida()
        if not k:
            return
        r = self.facturas[k][0]
        if k in self.aprobadas:
            self.aprobadas.discard(k)
        elif r.errores:
            messagebox.showwarning("No se puede aprobar", "\n\n".join(r.errores))
        elif not r.avisos or messagebox.askyesno("Aprobar con avisos",
                                                 "\n\n".join(r.avisos) + "\n\n¿La has comprobado y la apruebas?"):
            self.aprobadas.add(k)
        self.pintar()

    def exportar(self):
        if self.ocupado:
            return
        elegidas = [(Path(k), self.facturas[k][0]) for k in self.facturas if k in self.aprobadas]
        if not elegidas:
            messagebox.showinfo("Generar", "Aprueba antes al menos una factura.")
            return
        if not messagebox.askyesno("Generar", f"Se generará una tanda con {len(elegidas)} facturas. ¿Continuar?"):
            return
        try:
            destino = generar(elegidas, self.alm)
        except Exception as ex:
            messagebox.showerror("No se ha podido generar", str(ex))
            self.actualizar()
            return
        self.aprobadas.clear()
        messagebox.showinfo("Tanda generada", f"Carpeta:\n{destino}\n\nEn FactuSOL, haz antes una copia de seguridad y ve "
                            "a Utilidades > Importaciones > Ficheros .ODS. Elige esa carpeta, pon Fila inicial = 1 y "
                            "marca las facturas recibidas y sus líneas, sin «Chequeo de registros duplicados».")
        os.startfile(destino)
        self.actualizar()

    def listado(self, cual):
        ruta = filedialog.askopenfilename(filetypes=[("Listado de FactuSOL", "*.xls *.xlsx *.pdf")])
        if not ruta:
            return
        try:
            if cual == "articulos" and ruta.lower().endswith(".pdf"):
                raise ValueError("El listado de artículos tiene que ser un Excel.")
            filas = leer_listado(ruta)
        except Exception as ex:
            messagebox.showerror("Listado", str(ex))
            return
        if cual == "articulos":
            self.alm.articulos = {c: n for c, n, _ in filas}
        else:
            for c, n, nif in filas:
                p = self.alm.proveedores.setdefault(c, {"tipo": "", "alias": ""})
                p["nombre"], p["nif"] = n, nif or p.get("nif", "")
        self.alm.guardar(cual)
        messagebox.showinfo("Listado", f"{len(filas)} registros leídos.")
        self.actualizar()

    def deshacer(self):
        if self.alm.historial and messagebox.askyesno(
                "Deshacer", f"Las facturas de «{self.alm.historial[-1]['tanda']}» volverán a Pendientes.\n\n"
                "Si ya las importaste en FactuSOL, bórralas también allí o se duplicarán. ¿Continuar?"):
            self.alm.deshacer_ultima_tanda()
            self.actualizar()

    def ajustes(self):
        c = self.alm.config
        d = Formulario(self, "Ajustes", [
            ("nif_propio", "NIF de tu empresa", c["nif_propio"], None),
            ("series", "Series: nacional, ISP, intracom., importación",
             ", ".join(str(c["series"][t]) for t in ORDEN_SERIES), None),
            ("siguiente_numero", "Siguiente número", c["siguiente_numero"], None),
            ("tipos_iva", "Tipos de IVA, en el orden de FactuSOL", ", ".join(c["tipos_iva"]), None),
            ("clave_isp", "Clave de operación de la ISP", "" if c["clave_isp"] is None else c["clave_isp"], None),
            ("tipo_retencion", "Tipo de retención (0 a 12)", c["tipo_retencion"], None),
        ], "Clave ISP: en CONTASOL es el 9. Confírmala con DELSOL antes de ponerla; mientras esté vacía, esas "
           "facturas quedan bloqueadas.").datos
        if not d:
            return
        try:
            tipos = [str(int(x)) for x in d["tipos_iva"].replace(",", " ").split()]
            series = [int(x) for x in d["series"].replace(",", " ").split()]
            nuevo = {"nif_propio": limpiar_nif(d["nif_propio"]),
                     "siguiente_numero": int(d["siguiente_numero"]), "tipos_iva": tipos,
                     "clave_isp": int(d["clave_isp"]) if d["clave_isp"] else None,
                     "tipo_retencion": int(d["tipo_retencion"])}
            if not (len(tipos) == 3 and len(series) == 4 and all(0 < s <= 9 for s in series) and 0 < nuevo["siguiente_numero"] <= 999999
                    and 0 <= nuevo["tipo_retencion"] <= 12):
                raise ValueError
        except ValueError:
            messagebox.showerror("Ajustes", "Revisa los valores: hay alguno que no es un número válido.")
            return
        nuevo["series"] = dict(zip(ORDEN_SERIES, series))
        c.update(nuevo)
        self.alm.guardar("config")
        self.actualizar()


def main():
    App().mainloop()

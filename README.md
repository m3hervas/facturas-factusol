# Facturas de compra → FactuSOL

Programa de escritorio para Windows que lee facturas de proveedor en PDF, las comprueba y genera los ficheros `FRE` y `LFR` que FactuSOL importa como facturas recibidas. Evita teclearlas a mano.

## Cómo funciona

1. **Lectura:** saca del PDF el proveedor, el número, la fecha, las líneas y los importes.
2. **Validación:** comprueba que cuadran líneas, bases, IVA, retención y total. Si no cuadra, no deja aprobarla.
3. **Revisión:** la persona corrige lo que haga falta y aprueba cada factura.
4. **Exportación:** genera los ficheros de todas las facturas aprobadas.

La serie depende del tipo de operación: 1 nacional, 2 inversión del sujeto pasivo, 3 intracomunitaria y 4 importación.

## Estado

Prototipo. La estructura de los ficheros sigue la guía general de importación de FactuSOL. **La importación en FactuSOL 2026 solo está validada en parte** (entra la cabecera), así que debe probarse primero en una empresa ficticia.

No admite PDF escaneados, facturas exentas o no sujetas, ni recargo de equivalencia.

## Privacidad

Las facturas, los listados y los datos del programa están excluidos del repositorio. Los ejemplos y las pruebas usan empresas inventadas.

## Desarrollo

Python 3.14 en Windows:

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
```

Hecho con ayuda de Claude Code. El código se escribió el 30/12/2026 y se publicó por partes, en varios PR, para que se pueda revisar mejor.

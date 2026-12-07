#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Nombre del script: fusion_adif.py
Descripción:
    Fusionador de logs ADIF para libro de guardia de radioaficionado.

    - Botón 1: carga el primer fichero (.adi / .adif / .ide)
    - Botón 2: carga el segundo fichero
    - Botón 3: fusiona, elimina QSOs duplicados y guarda el fichero de salida

    Un QSO se considera duplicado si coinciden: indicativo (CALL), fecha (QSO_DATE),
    hora (TIME_ON, redondeada a minutos), banda (BAND) y modo (MODE).
    Si un duplicado aporta campos que el original no tiene, se completan.

Autor: EC3AJE Joan
Fecha: 2026-12-07
Versión: 0.1.0
Licencia: MIT (ver archivo LICENSE)
Asistencia IA: Generado con asistencia de IA; revisado y probado en entorno real
               con Linux por EC3AJE Joan.

Requisitos / Librerías:
    - Python 3.9+
    - Solo librería estándar (tkinter, re, datetime). No requiere instalaciones extra.

Notas de radioafición:
    - Formato: ADIF (.adi / .adif / .ide)
    - Aviso: Haz siempre una copia de seguridad de tus logs originales antes de
      fusionar o sobrescribir ficheros.
"""

import re
import tkinter as tk
from datetime import datetime, timezone
from tkinter import filedialog, messagebox, scrolledtext, ttk

PROGRAM_ID = "FusionAdif"
PROGRAM_VERSION = "1.0"

FIELD_RE = re.compile(r"<([A-Za-z0-9_]+):(\d+)(?::[A-Za-z])?>")
TAG_RE = re.compile(r"<([A-Za-z0-9_]+)>")

FILETYPES = [
    ("Ficheros ADIF", "*.adi *.adif *.ide"),
    ("Todos los ficheros", "*.*"),
]


# --------------------------------------------------------------------------
# Lectura / escritura ADIF
# --------------------------------------------------------------------------
def leer_fichero(ruta):
    """Lee un fichero conservando los bytes (latin-1) para que las
    longitudes de campo ADIF sigan siendo correctas."""
    with open(ruta, "rb") as f:
        return f.read().decode("latin-1")


def parsear_campos(texto):
    """Devuelve un dict {CAMPO: valor} a partir de un bloque de texto ADIF."""
    campos = {}
    pos = 0
    while True:
        m = FIELD_RE.search(texto, pos)
        if not m:
            break
        nombre = m.group(1).upper()
        longitud = int(m.group(2))
        inicio = m.end()
        campos[nombre] = texto[inicio:inicio + longitud]
        pos = inicio + longitud
    return campos


def parsear_adif(texto):
    """Devuelve (cabecera_dict, lista_de_qsos)."""
    m_eoh = re.search(r"<EOH>", texto, re.IGNORECASE)
    if m_eoh:
        cabecera = parsear_campos(texto[:m_eoh.start()])
        cuerpo = texto[m_eoh.end():]
    else:
        # Algunos ficheros no llevan cabecera
        cabecera = {}
        cuerpo = texto

    qsos = []
    for bloque in re.split(r"<EOR>", cuerpo, flags=re.IGNORECASE):
        if not bloque.strip():
            continue
        campos = parsear_campos(bloque)
        if campos.get("CALL"):
            qsos.append(campos)
    return cabecera, qsos


def clave_qso(q):
    """Clave que identifica un QSO para detectar duplicados."""
    call = (q.get("CALL") or "").strip().upper()
    fecha = (q.get("QSO_DATE") or "").strip()
    hora_min = (q.get("TIME_ON") or "").strip()[:4]
    banda = (q.get("BAND") or "").strip().upper()
    modo = (q.get("MODE") or "").strip().upper()
    return (call, fecha, hora_min, banda, modo)


def fusionar(lista_qsos):
    """Elimina duplicados completando campos vacíos.
    Devuelve (unicos, num_duplicados, lista_duplicados).
    """
    vistos = {}
    duplicados = 0
    detalle_duplicados = []

    for q in lista_qsos:
        k = clave_qso(q)
        if k in vistos:
            duplicados += 1
            original = vistos[k]
            detalle_duplicados.append(q)

            # Si el nuevo trae TIME_ON más detallado (p. ej. HHMMSS vs HHMM), lo conservamos
            hora_actual = (original.get("TIME_ON") or "").strip()
            hora_nueva = (q.get("TIME_ON") or "").strip()
            if len(hora_nueva) > len(hora_actual):
                original["TIME_ON"] = hora_nueva

            for campo, valor in q.items():
                if valor and valor.strip() and not (original.get(campo) or "").strip():
                    original[campo] = valor
        else:
            vistos[k] = dict(q)

    unicos = list(vistos.values())
    unicos.sort(
        key=lambda q: (
            (q.get("QSO_DATE") or "").strip(),
            (q.get("TIME_ON") or "").strip(),
        )
    )
    return unicos, duplicados, detalle_duplicados


def campo_adif(nombre, valor):
    return f"<{nombre}:{len(valor)}>{valor}"


def generar_adif(qsos):
    """Crea el texto ADIF completo (cabecera + registros)."""
    ahora = datetime.now(timezone.utc).strftime("%Y%m%d %H%M%S")
    lineas = [
        "ADIF export - fichero fusionado sin duplicados",
        "",
        campo_adif("ADIF_VER", "3.1.4"),
        campo_adif("CREATED_TIMESTAMP", ahora),
        campo_adif("PROGRAMID", PROGRAM_ID),
        campo_adif("PROGRAMVERSION", PROGRAM_VERSION),
        "<EOH>",
        "",
    ]
    # Campos más habituales primero, para que el fichero sea legible
    orden = ["CALL", "QSO_DATE", "TIME_ON", "QSO_DATE_OFF", "TIME_OFF",
             "BAND", "FREQ", "MODE", "SUBMODE", "RST_SENT", "RST_RCVD",
             "STATION_CALLSIGN", "OPERATOR", "NAME", "QTH", "GRIDSQUARE",
             "MY_GRIDSQUARE", "COUNTRY", "DXCC", "CQZ", "ITUZ", "TX_PWR",
             "COMMENT", "NOTES"]
    for q in qsos:
        partes = []
        for c in orden:
            if q.get(c):
                partes.append(campo_adif(c, q[c]))
        for c, v in q.items():
            if c not in orden and v:
                partes.append(campo_adif(c, v))
        lineas.append(" ".join(partes) + " <EOR>")
    return "\n".join(lineas) + "\n"


# --------------------------------------------------------------------------
# Interfaz gráfica
# --------------------------------------------------------------------------
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Fusionar logs ADIF - Libro de guardia")
        self.geometry("720x520")
        self.minsize(600, 420)

        self.ruta1 = None
        self.ruta2 = None
        self.qsos1 = []
        self.qsos2 = []

        self._crear_widgets()

    def _crear_widgets(self):
        marco = ttk.Frame(self, padding=12)
        marco.pack(fill="both", expand=True)

        # Fichero 1
        fila1 = ttk.Frame(marco)
        fila1.pack(fill="x", pady=4)
        ttk.Button(fila1, text="1. Leer primer fichero (.adi)", width=30,
                   command=lambda: self.cargar(1)).pack(side="left")
        self.lbl1 = ttk.Label(fila1, text="(ninguno)", foreground="gray")
        self.lbl1.pack(side="left", padx=10)

        # Fichero 2
        fila2 = ttk.Frame(marco)
        fila2.pack(fill="x", pady=4)
        ttk.Button(fila2, text="2. Leer segundo fichero (.ide)", width=30,
                   command=lambda: self.cargar(2)).pack(side="left")
        self.lbl2 = ttk.Label(fila2, text="(ninguno)", foreground="gray")
        self.lbl2.pack(side="left", padx=10)

        # Fusionar
        ttk.Button(marco, text="3. Fusionar, quitar duplicados y guardar",
                   command=self.guardar).pack(fill="x", pady=10)

        # Registro de actividad
        ttk.Label(marco, text="Registro:").pack(anchor="w")
        self.log = scrolledtext.ScrolledText(marco, height=18, state="disabled",
                                             font=("Consolas", 9))
        self.log.pack(fill="both", expand=True)

    def escribir(self, texto):
        self.log.configure(state="normal")
        self.log.insert("end", texto + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def cargar(self, numero):
        ruta = filedialog.askopenfilename(
            title=f"Selecciona el fichero {numero}", filetypes=FILETYPES)
        if not ruta:
            return
        try:
            _, qsos = parsear_adif(leer_fichero(ruta))
        except Exception as e:
            messagebox.showerror("Error", f"No se pudo leer el fichero:\n{e}")
            return

        nombre = ruta.replace("\\", "/").split("/")[-1]
        if numero == 1:
            self.ruta1, self.qsos1 = ruta, qsos
            self.lbl1.configure(text=f"{nombre} ({len(qsos)} QSOs)",
                                foreground="black")
        else:
            self.ruta2, self.qsos2 = ruta, qsos
            self.lbl2.configure(text=f"{nombre} ({len(qsos)} QSOs)",
                                foreground="black")
        self.escribir(f"Fichero {numero} leído: {nombre} -> {len(qsos)} QSOs")

    def guardar(self):
        if not self.qsos1 and not self.qsos2:
            messagebox.showwarning("Aviso", "Primero carga al menos un fichero.")
            return

        total = len(self.qsos1) + len(self.qsos2)
        unicos, dups, detalle_dups = fusionar(self.qsos1 + self.qsos2)

        if detalle_dups:
            self.escribir("--- QSOs duplicados eliminados ---")
            for idx, q in enumerate(detalle_dups, start=1):
                call = (q.get("CALL") or "").strip().upper()
                fecha = (q.get("QSO_DATE") or "").strip()
                hora = (q.get("TIME_ON") or "").strip()
                banda = (q.get("BAND") or "").strip().upper()
                modo = (q.get("MODE") or "").strip().upper()
                self.escribir(
                    f"  {idx}. {call} | Fecha: {fecha} | Hora: {hora} | Banda: {banda} | Modo: {modo}"
                )
            self.escribir("------------------------------------")
        else:
            self.escribir("No se encontraron QSOs duplicados.")

        self.escribir(
            f"Total leídos: {total} | Duplicados eliminados: {dups} "
            f"| QSOs finales: {len(unicos)}"
        )

        ruta = filedialog.asksaveasfilename(
            title="Guardar fichero resultante",
            defaultextension=".adi",
            filetypes=[
                ("ADIF (.adi)", "*.adi"),
                ("ADIF (.adif)", "*.adif"),
                ("IDE (.ide)", "*.ide"),
                ("Todos", "*.*"),
            ],
            initialfile="log_fusionado.adi",
        )
        if not ruta:
            return
        try:
            with open(ruta, "wb") as f:
                f.write(generar_adif(unicos).encode("latin-1", errors="replace"))
        except Exception as e:
            messagebox.showerror("Error", f"No se pudo guardar:\n{e}")
            return

        self.escribir(f"Guardado: {ruta}")
        messagebox.showinfo(
            "Listo",
            f"Fichero creado con {len(unicos)} QSOs.\n"
            f"Duplicados eliminados: {dups}",
        )


if __name__ == "__main__":
    App().mainloop()

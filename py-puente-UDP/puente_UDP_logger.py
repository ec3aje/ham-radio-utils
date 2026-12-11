#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Nombre del script: puente_UDP_logger.py
Descripción:
    Escucha tramas UDP del protocolo WSJT-X / qFT8, reenvía todas las tramas
    intactas a múltiples destinos (como KLog y GridTracker2), filtra los
    mensajes Tipo 5 (QSO Logged), muestra un contador de contactos y colores
    en consola, guarda un registro limpio sin colores ni contador en disco y
    reproduce un aviso sonoro por cada nuevo contacto registrado.
"""

import datetime
import os
import platform
import shutil
import socket
import struct
import subprocess
import sys
import threading

# --------------------------------------------------------------------------
# Configuración de red
# --------------------------------------------------------------------------
LISTEN_IP = "127.0.0.1"
LISTEN_PORT = 2237  # Puerto donde envía qFT8

DESTINOS_UDP = [
    ("127.0.0.1", 2238),  # KLog
    ("127.0.0.1", 2239),  # GridTracker2
]

BUFFER_SIZE = 65535  # Tamaño máximo de un datagrama UDP

# Fichero de registro (junto al script, sin colores ni contador)
ARCHIVO_QSO_LOG = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "qso_tipo5.log"
)

# --------------------------------------------------------------------------
# Constantes del protocolo UDP WSJT-X / qFT8
# --------------------------------------------------------------------------
MAGIC = 0xADBCCBDA
MSG_QSO_LOGGED = 5

# 1970-01-01 corresponde al día juliano 2440588 (convención de QDate)
JULIAN_UNIX_EPOCH = 2440588

# --------------------------------------------------------------------------
# Colores ANSI (se desactivan si no es TTY o si existe NO_COLOR)
# --------------------------------------------------------------------------
COLORES_ACTIVOS = sys.stdout.isatty() and os.environ.get("NO_COLOR") is None

if COLORES_ACTIVOS and platform.system() == "Windows":
    os.system("")  # Habilita el procesado de secuencias ANSI en la consola de Windows

ESTILOS = {
    "contador": "1;96",    # Negrita cian brillante
    "hora": "90",          # Gris oscuro
    "indicativo": "1;93",  # Negrita amarillo brillante
    "grid": "1;92",        # Negrita verde brillante
    "frec": "94",          # Azul brillante
    "modo": "95",          # Magenta brillante
    "rst": "97",           # Blanco brillante
    "fecha": "36",         # Cian
    "extra": "37",         # Gris claro
    "ok": "1;92",          # Verde brillante
    "error": "1;91",       # Rojo brillante
}


def colorear(texto, estilo):
    """Aplica color ANSI (según el nombre del estilo) solo si la consola lo soporta."""
    codigo = ESTILOS.get(estilo)
    if not COLORES_ACTIVOS or not codigo:
        return texto
    return f"\033[{codigo}m{texto}\033[0m"


# --------------------------------------------------------------------------
# Decodificación del protocolo (QDataStream, big-endian)
# --------------------------------------------------------------------------
def leer_utf8(data, offset):
    """Lee una cadena utf8 en formato QDataStream (4 bytes de longitud + texto)."""
    if offset + 4 > len(data):
        return "", len(data)
    (longitud,) = struct.unpack(">I", data[offset : offset + 4])
    offset += 4
    if longitud == 0xFFFFFFFF or longitud == 0:  # 0xFFFFFFFF = QByteArray nulo
        return "", offset
    fin = min(offset + longitud, len(data))
    texto = data[offset:fin].decode("utf-8", errors="replace")
    return texto, fin


def leer_qdatetime(data, offset):
    """Lee un QDateTime de QDataStream y devuelve fecha/hora UTC legible."""
    # QDate (qint64 día juliano) + QTime (quint32 ms desde medianoche) + timespec (1 byte)
    if offset + 13 > len(data):
        return "-", len(data)
    julian_day, ms_dia, timespec = struct.unpack(">qIB", data[offset : offset + 13])
    offset += 13
    if timespec == 2:  # OffsetFromUTC lleva 4 bytes adicionales
        offset += 4

    # Fecha u hora nulas
    if julian_day <= 0 or ms_dia == 0xFFFFFFFF:
        return "-", offset

    segundos_totales = ms_dia // 1000
    horas = segundos_totales // 3600
    minutos = (segundos_totales % 3600) // 60
    segundos = segundos_totales % 60

    fecha = datetime.date(1970, 1, 1) + datetime.timedelta(
        days=julian_day - JULIAN_UNIX_EPOCH
    )
    return (
        f"{fecha:%Y-%m-%d} {horas:02d}:{minutos:02d}:{segundos:02d} UTC",
        offset,
    )


def decodificar_qso_logged(data):
    """
    Extrae los campos de una trama Tipo 5 (QSO Logged).
    Siempre devuelve un diccionario completo (con valores por defecto);
    si algo falla se añade la clave 'error'.
    """
    qso = {
        "client_id": "qFT8",
        "dx_call": "N/A",
        "dx_grid": "-",
        "frec_mhz": "-",
        "modo": "N/A",
        "rst_sent": "-",
        "rst_rcvd": "-",
        "tx_power": "-",
        "comentarios": "-",
        "fecha_on": "-",
        "fecha_off": "-",
        "operador": "-",
        "mi_call": "-",
        "mi_grid": "-",
    }
    try:
        offset = 12  # Saltar magic (4), schema (4) y msg_type (4)
        client_id, offset = leer_utf8(data, offset)
        qso["client_id"] = client_id or "qFT8"

        qso["fecha_off"], offset = leer_qdatetime(data, offset)

        dx_call, offset = leer_utf8(data, offset)
        dx_grid, offset = leer_utf8(data, offset)
        qso["dx_call"] = dx_call or "N/A"
        qso["dx_grid"] = dx_grid or "-"

        if offset + 8 > len(data):
            return qso
        (frec_hz,) = struct.unpack(">Q", data[offset : offset + 8])
        offset += 8
        qso["frec_mhz"] = f"{frec_hz / 1_000_000:.6f} MHz"

        modo, offset = leer_utf8(data, offset)
        rst_sent, offset = leer_utf8(data, offset)
        rst_rcvd, offset = leer_utf8(data, offset)
        tx_power, offset = leer_utf8(data, offset)
        comentarios, offset = leer_utf8(data, offset)
        _nombre, offset = leer_utf8(data, offset)
        qso["modo"] = modo or "N/A"
        qso["rst_sent"] = rst_sent or "-"
        qso["rst_rcvd"] = rst_rcvd or "-"
        qso["tx_power"] = tx_power or "-"
        qso["comentarios"] = comentarios or "-"

        qso["fecha_on"], offset = leer_qdatetime(data, offset)

        # Campos opcionales (esquema 2 o superior). Si no existen, quedan en "-"
        operador, offset = leer_utf8(data, offset)
        mi_call, offset = leer_utf8(data, offset)
        mi_grid, offset = leer_utf8(data, offset)
        qso["operador"] = operador or "-"
        qso["mi_call"] = mi_call or "-"
        qso["mi_grid"] = mi_grid or "-"
    except Exception as e:
        qso["error"] = str(e)
    return qso


# --------------------------------------------------------------------------
# Formateo de salida
# --------------------------------------------------------------------------
def formatear_qso(hora_local, qso, len_bytes, hex_cabecera, num_contacto=None, colores=True):
    """
    Construye el bloque de texto de un QSO.
    - colores=True  -> usa colores ANSI (si la consola los soporta).
    - num_contacto  -> si se indica, se antepone el contador [#N].
    """

    def c(texto, estilo):
        return colorear(texto, estilo) if colores else texto

    prefijo = ""
    if num_contacto is not None:
        prefijo = c(f"[#{num_contacto}]", "contador") + " "
    marca_hora = c(f"[{hora_local}]", "hora")

    if "error" in qso:
        return (
            f"{prefijo}{marca_hora} Tipo 5 (QSO Logged) | {len_bytes} bytes | hex={hex_cabecera}\n"
            f"    {c('Error al decodificar:', 'error')} {qso['error']}\n"
        )

    rst = f"{qso['rst_sent']}/{qso['rst_rcvd']}"
    linea1 = (
        f"{prefijo}{marca_hora} {c('QSO GUARDADO', 'ok')} | "
        f"Indicativo: {c(qso['dx_call'], 'indicativo')} | "
        f"Grid: {c(qso['dx_grid'], 'grid')} | "
        f"Frec: {c(qso['frec_mhz'], 'frec')} | "
        f"Modo: {c(qso['modo'], 'modo')} | "
        f"RST: {c(rst, 'rst')} | "
        f"Fin: {c(qso['fecha_off'], 'fecha')}"
    )
    linea2 = (
        f"    Inicio: {c(qso['fecha_on'], 'fecha')} | "
        f"Fin: {c(qso['fecha_off'], 'fecha')} | "
        f"Potencia: {c(qso['tx_power'], 'extra')} | "
        f"Comentario: {c(qso['comentarios'], 'extra')} | "
        f"Mi estación: {c(qso['mi_call'], 'extra')} ({c(qso['mi_grid'], 'extra')}) | "
        f"Origen: {c(qso['client_id'], 'extra')}"
    )
    return f"{linea1}\n{linea2}\n"


def construir_bloques_qso(hora_local, qso, len_bytes, hex_cabecera, num_contacto):
    """Devuelve (texto_consola, texto_fichero). El de fichero no lleva colores ni contador."""
    texto_consola = formatear_qso(
        hora_local, qso, len_bytes, hex_cabecera, num_contacto=num_contacto, colores=True
    )
    texto_fichero = formatear_qso(
        hora_local, qso, len_bytes, hex_cabecera, num_contacto=None, colores=False
    )
    return texto_consola, texto_fichero


def guardar_en_fichero(ruta_fichero, texto_bloque):
    """Guarda el bloque formateado en el fichero de registro."""
    try:
        with open(ruta_fichero, "a", encoding="utf-8") as f:
            f.write(texto_bloque + "-" * 80 + "\n")
    except OSError as e:
        print(f"[AVISO] No se pudo escribir en {ruta_fichero}: {e}")


# --------------------------------------------------------------------------
# Sonido
# --------------------------------------------------------------------------
SONIDOS_LINUX = [
    "/usr/share/sounds/freedesktop/stereo/complete.oga",
    "/usr/share/sounds/freedesktop/stereo/bell.oga",
    "/usr/share/sounds/alsa/Front_Center.wav",
]


def _comando_sonido_linux():
    """Busca un reproductor y un sonido disponibles. Devuelve la lista de comando o None."""
    for reproductor in ("paplay", "pw-play"):
        if shutil.which(reproductor):
            for ruta in SONIDOS_LINUX:
                if os.path.exists(ruta):
                    return [reproductor, ruta]
    if shutil.which("aplay"):
        for ruta in SONIDOS_LINUX:
            if ruta.endswith(".wav") and os.path.exists(ruta):
                return ["aplay", "-q", ruta]
    return None


def _ejecutar_comando(cmd):
    """Ejecuta el reproductor en segundo plano y recoge el proceso (evita zombies)."""
    try:
        subprocess.run(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=15,
        )
    except Exception as e:
        print(f"[AVISO] No se pudo reproducir el sonido: {e}")


def reproducir_sonido():
    """Reproduce un sonido de confirmación según el sistema operativo."""
    sistema = platform.system()
    try:
        if sistema == "Linux":
            cmd = _comando_sonido_linux()
            if cmd:
                threading.Thread(target=_ejecutar_comando, args=(cmd,), daemon=True).start()
            else:
                print("\a", end="", flush=True)  # Campana de la terminal como último recurso

        elif sistema == "Windows":
            import winsound

            winsound.MessageBeep(winsound.MB_OK)

        elif sistema == "Darwin":  # macOS
            cmd = ["afplay", "/System/Library/Sounds/Glass.aiff"]
            threading.Thread(target=_ejecutar_comando, args=(cmd,), daemon=True).start()
    except Exception as e:
        print(f"[AVISO] No se pudo reproducir el sonido: {e}")


# --------------------------------------------------------------------------
# Programa principal
# --------------------------------------------------------------------------
def procesar_qso(data, contador_qso):
    """Decodifica, muestra, guarda y avisa de un QSO Tipo 5."""
    hora_local = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    qso = decodificar_qso_logged(data)
    bloque_consola, bloque_fichero = construir_bloques_qso(
        hora_local, qso, len(data), data[:16].hex(), contador_qso
    )
    print(bloque_consola, end="", flush=True)
    guardar_en_fichero(ARCHIVO_QSO_LOG, bloque_fichero)
    reproducir_sonido()


def main():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    # En Windows, un envío a un puerto cerrado provoca un error en el siguiente recvfrom;
    # esto lo desactiva.
    if platform.system() == "Windows":
        try:
            sock.ioctl(socket.SIO_UDP_CONNRESET, False)
        except (AttributeError, OSError, ValueError):
            pass

    try:
        sock.bind((LISTEN_IP, LISTEN_PORT))
    except OSError as e:
        print(f"No se pudo abrir {LISTEN_IP}:{LISTEN_PORT}: {e}")
        print("¿Hay otra instancia del script o programa usando ese puerto?")
        sys.exit(1)

    contador_qso = 0
    destinos_con_error = set()

    destinos_txt = ", ".join(f"{ip}:{puerto}" for ip, puerto in DESTINOS_UDP)
    print(f"Escuchando tramas de qFT8 en {LISTEN_IP}:{LISTEN_PORT}")
    print(f"Reenviando tráfico a: {destinos_txt}")
    print(f"Guardando tramas Tipo 5 en: {ARCHIVO_QSO_LOG}")
    print("Mostrando y reproduciendo sonido SOLO para tramas Tipo 5 (QSO Logged)\n" + "-" * 72)

    try:
        while True:
            try:
                data, _addr = sock.recvfrom(BUFFER_SIZE)
            except ConnectionResetError:
                continue

            # 1. Reenviar todas las tramas intactas a KLog y GridTracker2
            for destino in DESTINOS_UDP:
                try:
                    sock.sendto(data, destino)
                except OSError as e:
                    if destino not in destinos_con_error:  # Avisar solo una vez por destino
                        destinos_con_error.add(destino)
                        print(f"[AVISO] No se pudo reenviar a {destino[0]}:{destino[1]}: {e}")

            # 2. Filtrar, decodificar, mostrar, guardar y sonar solo en tramas Tipo 5
            if len(data) >= 12:
                magic, _schema, msg_type = struct.unpack(">III", data[:12])
                if magic == MAGIC and msg_type == MSG_QSO_LOGGED:
                    contador_qso += 1
                    try:
                        procesar_qso(data, contador_qso)
                    except Exception as e:
                        # Un fallo al procesar un QSO nunca debe parar el reenvío
                        print(f"[ERROR] Fallo procesando el QSO #{contador_qso}: {e}")

    except KeyboardInterrupt:
        print("\nPuente detenido por el usuario.")
    finally:
        sock.close()


if __name__ == "__main__":
    main()

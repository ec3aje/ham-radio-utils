#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Nombre del script: morse.py
Descripción:
Entrenador de Telegrafía Morse (Tkinter + sounddevice)
======================================================

Aplicación de escritorio para aprender y practicar código Morse. El "manipulador"
es el ratón: se mantiene pulsado el botón izquierdo sobre el panel oscuro y la
duración de cada pulsación decide si es un punto (.) o una raya (-). Mientras se
pulsa suena un tono lateral (sidetone) de 650 Hz por la salida de audio elegida.

Modos de práctica
-----------------
  - Palabra guiada : se propone una palabra (CQ, SOS, RADIO...) y se muestra, letra a
                     letra, qué hay que enviar. Se resalta la letra en curso, las
                     acertadas y las erróneas.
  - Enviar aleatorio: se pide un carácter al azar que hay que enviar de memoria. El
                     Morse del carácter permanece oculto y solo aparece como pista si
                     tardas más de X segundos (configurable) o si envías una secuencia
                     incorrecta. Opcionalmente también se ocultan los códigos de la
                     tabla del alfabeto mientras no haya pista.
  - Recepción      : se reproduce un carácter en Morse y hay que identificarlo
                     pulsando la tecla correspondiente. Cuenta aciertos y fallos.
                     Espacio/Enter repite el audio.
  - Libre          : se envía lo que se quiera; el programa solo decodifica.

Funciones comunes
-----------------
  - Velocidad de referencia ajustable (8-25 WPM) con temporización estándar:
    raya = 3 puntos, pausa entre letras = 3 puntos, pausa entre palabras = 7.
  - Estimación de la velocidad real de envío y avisos si los puntos o rayas salen
    demasiado largos o cortos.
  - Antirrebote: las pulsaciones de menos de 15 ms se ignoran.
  - Tabla clicable del alfabeto y los números para escuchar cada carácter.
  - Por defecto solo se practican letras (A-Z); los números (0-9) se activan con la
    casilla "Incluir números".
  - Selector de salida de audio. Al arrancar se usa la salida por defecto del
    sistema; se puede cambiar en el desplegable y probar con "Probar tono".

Teclas: Esc cierra la aplicación.

Dependencias: numpy, sounddevice (más PortAudio en el sistema) y tkinter.
    sudo apt install libportaudio2 python3-tk
    pip install numpy sounddevice
"""
import random
import threading
import time
import tkinter as tk
from tkinter import ttk

import numpy as np
import sounddevice as sd

MORSE_TO_CHAR = {
    ".-": "A",
    "-...": "B",
    "-.-.": "C",
    "-..": "D",
    ".": "E",
    "..-.": "F",
    "--.": "G",
    "....": "H",
    "..": "I",
    ".---": "J",
    "-.-": "K",
    ".-..": "L",
    "--": "M",
    "-.": "N",
    "---": "O",
    ".--.": "P",
    "--.-": "Q",
    ".-.": "R",
    "...": "S",
    "-": "T",
    "..-": "U",
    "...-": "V",
    ".--": "W",
    "-..-": "X",
    "-.--": "Y",
    "--..": "Z",
    "-----": "0",
    ".----": "1",
    "..---": "2",
    "...--": "3",
    "....-": "4",
    ".....": "5",
    "-....": "6",
    "--...": "7",
    "---..": "8",
    "----.": "9",
}

CHAR_TO_MORSE = {v: k for k, v in MORSE_TO_CHAR.items()}
VALID_CHARS = set(CHAR_TO_MORSE.keys())
LETTERS_ONLY = [ch for ch in MORSE_TO_CHAR.values() if ch.isalpha()]
ALL_CHARS = list(MORSE_TO_CHAR.values())

ALPHABET_GRID = [
    list("ABCDEFGHI"),
    list("JKLMNOPQR"),
    list("STUVWXYZ0"),
    list("123456789"),
]

PRACTICE_WORDS = [
    "CQ",
    "CQ DX",
    "QTH",
    "RST",
    "73",
    "SOS",
    "HOLA",
    "RADIO",
    "ANTENA",
    "MORSE",
    "TELEGRAFIA",
    "PARIS",
    "TOKYO",
]

HEADPHONE_KEYWORDS = (
    "headphone",
    "headset",
    "auricular",
    "earbud",
    "airpods",
    "buds",
    "usb audio",
    "bluetooth",
)

# --- Parámetros ajustables -------------------------------------------------
HINT_DELAY_DEFAULT_S = 8      # segundos hasta mostrar la pista en "Enviar aleatorio"
MIN_PRESS_S = 0.015           # pulsaciones más cortas se consideran rebote
DASH_THRESHOLD = 1.8          # held >= dot * DASH_THRESHOLD -> raya
LETTER_GAP_DOTS = 2.6         # silencio (en puntos) que cierra un carácter
WORD_GAP_DOTS = 6.0           # silencio (en puntos) que cierra una palabra
NEXT_ROUND_RANDOM_MS = 1100   # pausa tras acertar en "Enviar aleatorio"
NEXT_ROUND_WORD_MS = 1400     # pausa tras acertar en "Palabra guiada"
NEXT_ROUND_RECEIVE_MS = 1400  # pausa entre caracteres en "Recepción"
MAX_DOT_SAMPLES = 20          # historial de puntos para estimar los WPM reales


def list_output_devices():
    """Devuelve [(indice, etiqueta)] de los dispositivos de salida disponibles."""
    try:
        devices = sd.query_devices()
    except Exception:
        return []
    outputs = []
    for idx, dev in enumerate(devices):
        if dev.get("max_output_channels", 0) > 0:
            name = dev.get("name", f"Dispositivo {idx}")
            outputs.append((idx, f"[{idx}] {name}"))
    return outputs


def detect_preferred_device(outputs):
    """Elige la salida de audio: la del sistema por defecto; si no hay, unos auriculares; si no, la primera."""
    output_ids = {idx for idx, _ in outputs}

    try:
        default_out = sd.default.device[1]
    except Exception:
        default_out = None
    if default_out is not None and default_out >= 0 and default_out in output_ids:
        return default_out

    for idx, label in outputs:
        lower = label.lower()
        if any(kw in lower for kw in HEADPHONE_KEYWORDS):
            return idx

    return outputs[0][0] if outputs else None


def _dispose_stream(stream):
    """Detiene y cierra un flujo de sounddevice sin bloquear la interfaz."""
    if stream is None:
        return
    try:
        stream.abort()
    except Exception:
        pass
    try:
        stream.close()
    except Exception:
        pass


class DeviceSidetonePlayer:
    """Genera un tono lateral continuo en un dispositivo de salida concreto.

    El flujo de audio se abre una sola vez y se mantiene en silencio entre pulsaciones,
    así el primer punto no se retrasa ni se corta al abrir el dispositivo.
    """

    def __init__(self, freq=650, sample_rate=48000, device=None):
        self.freq = freq
        self.sample_rate = sample_rate
        self.device = device
        self.error = None  # último error al abrir el dispositivo (None si todo va bien)
        self._phase = 0.0
        self._playing = False
        self._stream = None
        self._lock = threading.Lock()
        self._ramp_samples = max(1, int(self.sample_rate * 0.005))
        self._gain = 0.0

    def _ensure_stream(self):
        """Abre el flujo si no existe. Debe llamarse con self._lock tomado."""
        if self._stream is not None or self.device is None:
            return
        try:
            dev_info = sd.query_devices(self.device)
            max_ch = max(1, int(dev_info.get("max_output_channels", 2)))
            channels = min(2, max_ch)
            native_rate = dev_info.get("default_samplerate")
            if native_rate and native_rate > 0:
                self.sample_rate = int(native_rate)
                self._ramp_samples = max(1, int(self.sample_rate * 0.005))

            stream = sd.OutputStream(
                samplerate=self.sample_rate,
                device=self.device,
                channels=channels,
                dtype="float32",
                callback=self._callback,
            )
            stream.start()
            self._stream = stream
            self.error = None
        except Exception as exc:
            self._stream = None
            self.error = str(exc)

    def open(self):
        """Abre el flujo por adelantado (en silencio)."""
        with self._lock:
            self._ensure_stream()

    def set_device(self, device):
        with self._lock:
            self.device = device
            old_stream = self._stream
            self._stream = None
            self._gain = 0.0
            self.error = None

        def _swap():
            _dispose_stream(old_stream)
            self.open()

        threading.Thread(target=_swap, daemon=True).start()

    def _callback(self, outdata, frames, time_info, status):
        with self._lock:
            t = (np.arange(frames) + self._phase) / self.sample_rate
            tone = 0.25 * np.sin(2 * np.pi * self.freq * t).astype(np.float32)
            self._phase = (self._phase + frames) % self.sample_rate

            target = 1.0 if self._playing else 0.0
            if self._gain == target:
                env = np.full(frames, target, dtype=np.float32)
            else:
                step = 1.0 / self._ramp_samples
                ramp = step * (np.arange(frames) + 1)
                if target > self._gain:
                    env = np.minimum(target, self._gain + ramp).astype(np.float32)
                else:
                    env = np.maximum(target, self._gain - ramp).astype(np.float32)
                self._gain = float(env[-1])

        outdata[:] = (tone * env)[:, None]

    def start(self):
        with self._lock:
            self._playing = True
            self._ensure_stream()

    def stop(self):
        with self._lock:
            self._playing = False

    def close(self):
        with self._lock:
            self._playing = False
            stream = self._stream
            self._stream = None
        if stream is not None:
            threading.Thread(target=_dispose_stream, args=(stream,), daemon=True).start()


class MorseTrainerApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Entrenador de Telegrafía Morse")
        self.root.geometry("1040x980")

        self.outputs = list_output_devices()
        initial_dev = detect_preferred_device(self.outputs)
        self.tone = DeviceSidetonePlayer(freq=650, sample_rate=48000, device=initial_dev)

        self.press_time = None
        self.release_time = None
        self.current_symbol_seq = ""
        self.decoded_text = ""

        # Modos: "word" (palabra guiada), "random_char" (enviar carácter aleatorio),
        # "receive" (recepción auditiva por teclado), "free" (libre)
        self.mode_var = tk.StringVar(value="word")
        self.include_numbers_var = tk.BooleanVar(value=False)  # por defecto solo letras A-Z
        self.hide_table_var = tk.BooleanVar(value=False)
        self.target_word = random.choice(PRACTICE_WORDS)
        self.target_char = random.choice(LETTERS_ONLY)
        self.receive_char = random.choice(LETTERS_ONLY)
        self.awaiting_next_receive = False

        # Estado de la pista en "Enviar aleatorio" y de la ronda en curso
        self.show_hint = False
        self.round_done = False

        self.rx_hits = 0
        self.rx_misses = 0

        self.dot_samples = []
        self.letter_timer_id = None
        self.word_timer_id = None
        self.next_rx_timer_id = None
        self.hint_timer_id = None
        self.advance_timer_id = None
        self.demo_after_ids = []
        self.char_buttons = {}

        self._build_ui()
        self._update_target_display()
        self._reset_rx_key_indicator()
        self._update_speed_indicators()

        # Abre el audio ya (en silencio) para que el primer punto suene sin retraso
        self.tone.open()
        if self.tone.error:
            self._set_feedback(
                f"No se pudo abrir el audio: {self.tone.error}. Elige otra salida en el desplegable.",
                "#922b21",
                "#fadbd8",
            )
        else:
            self._set_feedback("Listo para pulsar: mantén el clic izquierdo para enviar puntos y rayas.", "#1b4f72")

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.bind_all("<KeyPress>", self._on_keyboard_press, add="+")
        self.root.bind("<Escape>", lambda _e: self._on_close())

    # ------------------------------------------------------------------ utilidades
    def dot_duration(self):
        """Duración estándar del punto en segundos según WPM objetivo."""
        wpm = max(5, min(35, self.wpm_scale.get()))
        return 1.2 / wpm

    def _random_pool(self):
        """Devuelve el conjunto de caracteres disponibles según la casilla de números."""
        return ALL_CHARS if self.include_numbers_var.get() else LETTERS_ONLY

    def _estimate_sending_wpm(self):
        """Estima el WPM real del usuario a partir de sus puntos recientes."""
        recent = self.dot_samples[-8:]
        if not recent:
            return None
        avg_dot = sum(recent) / len(recent)
        if avg_dot <= 0:
            return None
        return 1.2 / avg_dot

    def _table_hidden(self):
        """True si la tabla del alfabeto debe ocultar los códigos Morse ahora mismo."""
        return (
            self.mode_var.get() == "random_char"
            and self.hide_table_var.get()
            and not self.show_hint
        )

    # ------------------------------------------------------------------ interfaz
    def _build_ui(self):
        top_frame = tk.Frame(self.root, padx=16, pady=8)
        top_frame.pack(fill="x")

        tk.Radiobutton(
            top_frame,
            text="Palabra guiada",
            variable=self.mode_var,
            value="word",
            command=self._on_mode_change,
            font=("TkDefaultFont", 10, "bold"),
        ).pack(side="left")

        tk.Radiobutton(
            top_frame,
            text="Enviar aleatorio",
            variable=self.mode_var,
            value="random_char",
            command=self._on_mode_change,
            font=("TkDefaultFont", 10, "bold"),
        ).pack(side="left", padx=(6, 0))

        tk.Radiobutton(
            top_frame,
            text="Recepción (teclado)",
            variable=self.mode_var,
            value="receive",
            command=self._on_mode_change,
            font=("TkDefaultFont", 10, "bold"),
        ).pack(side="left", padx=(6, 0))

        self.include_numbers_check = tk.Checkbutton(
            top_frame,
            text="Incluir números (0-9)",
            variable=self.include_numbers_var,
            command=self._on_include_numbers_toggle,
            font=("TkDefaultFont", 9, "bold"),
            takefocus=0,
        )
        self.include_numbers_check.pack(side="left", padx=(6, 0))

        tk.Radiobutton(
            top_frame,
            text="Libre",
            variable=self.mode_var,
            value="free",
            command=self._on_mode_change,
            font=("TkDefaultFont", 10, "bold"),
        ).pack(side="left", padx=(6, 0))

        self.next_btn = tk.Button(top_frame, text="Nueva palabra", command=self._next_target, takefocus=0)
        self.next_btn.pack(side="left", padx=(10, 0))

        self.listen_btn = tk.Button(top_frame, text="Escuchar objetivo", command=self.play_target, takefocus=0)
        self.listen_btn.pack(side="left", padx=(6, 0))

        tk.Button(top_frame, text="Limpiar", command=self._clear_all, takefocus=0).pack(side="left", padx=(6, 0))

        tk.Label(top_frame, text="WPM ref.:").pack(side="right")
        self.wpm_scale = tk.Scale(top_frame, from_=8, to=25, orient="horizontal", length=100)
        self.wpm_scale.set(12)
        self.wpm_scale.pack(side="right", padx=(4, 6))

        # Selector de salida de audio
        audio_frame = tk.Frame(self.root, padx=16, pady=4)
        audio_frame.pack(fill="x")

        tk.Label(audio_frame, text="Salida de audio:", font=("TkDefaultFont", 10, "bold")).pack(side="left")

        labels = [label for _, label in self.outputs] if self.outputs else ["Sin dispositivos de salida"]
        self.device_combo = ttk.Combobox(audio_frame, values=labels, state="readonly", width=46)
        self.device_combo.pack(side="left", padx=(8, 8))
        self.device_combo.bind("<<ComboboxSelected>>", self._on_device_selected)

        if self.outputs and self.tone.device is not None:
            for i, (idx, _) in enumerate(self.outputs):
                if idx == self.tone.device:
                    self.device_combo.current(i)
                    break

        tk.Button(audio_frame, text="Actualizar lista", command=self._refresh_devices, takefocus=0).pack(side="left")
        tk.Button(audio_frame, text="Probar tono (1s)", command=self._test_tone, takefocus=0).pack(
            side="left", padx=(6, 0)
        )

        self.rx_stats_var = tk.StringVar(value="")
        tk.Label(
            audio_frame,
            textvariable=self.rx_stats_var,
            font=("Consolas", 10, "bold"),
            fg="#1e8449",
        ).pack(side="right")

        # Opciones del modo "Enviar aleatorio"
        options_frame = tk.Frame(self.root, padx=16, pady=2)
        options_frame.pack(fill="x")

        tk.Label(options_frame, text="Pista Morse tras (s):", font=("TkDefaultFont", 10, "bold")).pack(side="left")
        self.hint_scale = tk.Scale(options_frame, from_=3, to=20, orient="horizontal", length=140)
        self.hint_scale.set(HINT_DELAY_DEFAULT_S)
        self.hint_scale.pack(side="left", padx=(4, 16))

        tk.Checkbutton(
            options_frame,
            text="Ocultar también los códigos de la tabla en «Enviar aleatorio»",
            variable=self.hide_table_var,
            command=self._refresh_alphabet_labels,
            font=("TkDefaultFont", 9, "bold"),
            takefocus=0,
        ).pack(side="left")

        # Indicadores de velocidad (WPM real vs referencia)
        speed_frame = tk.Frame(self.root, padx=24, pady=2)
        speed_frame.pack(fill="x")

        self.live_wpm_var = tk.StringVar(value="Velocidad real: -- WPM")
        tk.Label(
            speed_frame,
            textvariable=self.live_wpm_var,
            font=("Consolas", 11, "bold"),
            fg="#1f618d",
        ).pack(side="left")

        self.pace_status_var = tk.StringVar(value="Ritmo: esperando pulsaciones")
        tk.Label(
            speed_frame,
            textvariable=self.pace_status_var,
            font=("TkDefaultFont", 10, "bold"),
            fg="#566573",
        ).pack(side="right")

        # Objetivo de práctica y desglose de reproducción para palabra guiada
        self.target_label = tk.Label(
            self.root,
            text="",
            font=("Consolas", 20, "bold"),
            fg="#1b4f72",
            pady=2,
        )
        self.target_label.pack()

        self.target_morse_label = tk.Label(
            self.root,
            text="",
            font=("Consolas", 12),
            fg="#566573",
        )
        self.target_morse_label.pack()

        # Indicador destacado del carácter tecleado en modo recepción
        self.rx_last_key_label = tk.Label(
            self.root,
            text="Tecla pulsada: --",
            font=("Consolas", 14, "bold"),
            bg="#f4f6f7",
            fg="#566573",
            padx=12,
            pady=4,
            relief="solid",
            bd=1,
        )
        self.rx_last_key_label.pack(pady=(2, 4))

        self.guided_plan_frame = tk.LabelFrame(
            self.root,
            text="Qué debes reproducir con el manipulador",
            font=("TkDefaultFont", 9, "bold"),
            padx=10,
            pady=4,
        )
        self.guided_plan_frame.pack(fill="x", padx=24, pady=(2, 4))

        self.guided_plan_text = tk.Text(
            self.guided_plan_frame,
            height=2,
            font=("Consolas", 11, "bold"),
            bg="#fdfefe",
            relief="flat",
            state="disabled",
            wrap="word",
        )
        self.guided_plan_text.pack(fill="x")
        self.guided_plan_text.tag_configure("done", foreground="#1e8449")
        self.guided_plan_text.tag_configure("current", foreground="#1f618d", background="#eaf2f8")
        self.guided_plan_text.tag_configure("wrong", foreground="#922b21", background="#fadbd8")
        self.guided_plan_text.tag_configure("pending", foreground="#34495e")

        # Área interactiva del manipulador (clic izquierdo)
        self.pad = tk.Canvas(
            self.root,
            height=85,
            bg="#2c3e50",
            highlightthickness=2,
            highlightbackground="#1a252f",
            cursor="hand2",
        )
        self.pad.pack(fill="x", padx=24, pady=4)
        self.pad.bind("<ButtonPress-1>", self._on_key_down)
        self.pad.bind("<ButtonRelease-1>", self._on_key_up)

        self.pad_text_id = self.pad.create_text(
            480,
            42,
            text="PULSA Y MANTÉN EL BOTÓN IZQUIERDO DEL RATÓN\n(Punto = corto | Raya = largo)",
            fill="#ecf0f1",
            font=("TkDefaultFont", 11, "bold"),
            justify="center",
        )
        self.pad.bind("<Configure>", self._center_pad_text)

        # Señal en curso, duración y diagnóstico
        info_frame = tk.Frame(self.root, padx=24, pady=2)
        info_frame.pack(fill="x")

        tk.Label(info_frame, text="Señal actual:", font=("TkDefaultFont", 10, "bold")).grid(row=0, column=0, sticky="w")
        self.current_seq_var = tk.StringVar(value="")
        tk.Label(
            info_frame,
            textvariable=self.current_seq_var,
            font=("Consolas", 15, "bold"),
            fg="#b03a2e",
        ).grid(row=0, column=1, sticky="w", padx=10)

        self.last_timing_var = tk.StringVar(value="Duración: --")
        tk.Label(info_frame, textvariable=self.last_timing_var, font=("Consolas", 10), fg="#555").grid(
            row=0, column=2, sticky="e"
        )
        info_frame.columnconfigure(2, weight=1)

        # Barra de indicación / ayuda de ejecución
        self.feedback_label = tk.Label(
            self.root,
            text="",
            font=("TkDefaultFont", 10, "bold"),
            bg="#eaf2f8",
            fg="#1b4f72",
            padx=10,
            pady=5,
            relief="groove",
            bd=1,
            anchor="w",
        )
        self.feedback_label.pack(fill="x", padx=24, pady=(3, 5))

        tk.Label(
            self.root,
            text="Texto decodificado / respuestas de recepción:",
            font=("TkDefaultFont", 10, "bold"),
            anchor="w",
        ).pack(fill="x", padx=24)

        self.output_box = tk.Text(
            self.root,
            height=2,
            font=("Consolas", 16, "bold"),
            state="disabled",
            bg="#f8f9f9",
            relief="solid",
            bd=1,
        )
        self.output_box.pack(fill="x", padx=24, pady=(2, 6))

        # Alfabeto y números clicables para escuchar su código Morse
        alphabet_frame = tk.LabelFrame(
            self.root,
            text="Alfabeto y números (haz clic en un carácter para escuchar su Morse)",
            font=("TkDefaultFont", 10, "bold"),
            padx=12,
            pady=6,
        )
        alphabet_frame.pack(fill="both", expand=True, padx=24, pady=(0, 10))

        for r_idx, row_chars in enumerate(ALPHABET_GRID):
            alphabet_frame.rowconfigure(r_idx, weight=1)
            for c_idx, ch in enumerate(row_chars):
                alphabet_frame.columnconfigure(c_idx, weight=1)
                btn = tk.Button(
                    alphabet_frame,
                    text=f"{ch}\n{CHAR_TO_MORSE[ch]}",
                    font=("Consolas", 10, "bold"),
                    bg="#eef2f7",
                    activebackground="#d6eaf8",
                    relief="raised",
                    bd=2,
                    takefocus=0,
                    command=lambda char=ch: self.play_character_morse(char, highlight_button=True),
                )
                btn.grid(row=r_idx, column=c_idx, sticky="nsew", padx=3, pady=3)
                self.char_buttons[ch] = btn

    def _refresh_alphabet_labels(self):
        """Muestra u oculta los códigos Morse de la tabla según el modo y la pista."""
        hide = self._table_hidden()
        for ch, btn in self.char_buttons.items():
            btn.config(text=f"{ch}\n " if hide else f"{ch}\n{CHAR_TO_MORSE[ch]}")

    def _reset_rx_key_indicator(self):
        if self.mode_var.get() == "receive":
            self.rx_last_key_label.config(
                text="Tecla pulsada: esperando respuesta...",
                bg="#f4f6f7",
                fg="#566573",
            )
            self.rx_last_key_label.pack(pady=(2, 4))
        else:
            self.rx_last_key_label.pack_forget()

    def _set_rx_key_indicator(self, ch, is_correct, expected, expected_code):
        if is_correct:
            self.rx_last_key_label.config(
                text=f"Tecla pulsada: '{ch}'  —  CORRECTO ({expected} = {expected_code})",
                bg="#eafaf1",
                fg="#1e8449",
            )
        else:
            typed_code = CHAR_TO_MORSE.get(ch, "")
            self.rx_last_key_label.config(
                text=f"Tecla pulsada: '{ch}' ({typed_code})  —  INCORRECTO (era {expected} = {expected_code})",
                bg="#fadbd8",
                fg="#922b21",
            )

    def _update_rx_stats(self):
        if self.mode_var.get() == "receive":
            total = self.rx_hits + self.rx_misses
            acc = (self.rx_hits / total * 100.0) if total > 0 else 0.0
            self.rx_stats_var.set(f"Recepción: {self.rx_hits} OK / {self.rx_misses} Fallos ({acc:.0f}%)")
        else:
            self.rx_stats_var.set("")

    def _update_guided_plan_display(self):
        """Muestra qué reproducir en modo palabra guiada, resaltando la letra actual y las ya enviadas."""
        self.guided_plan_text.config(state="normal")
        self.guided_plan_text.delete("1.0", "end")

        mode = self.mode_var.get()
        if mode != "word":
            msg = (
                "Modo Recepción activo: escucha el tono y pulsa directamente la letra o número en el teclado (Espacio/Enter repite)."
                if mode == "receive"
                else "Disponible en el modo «Palabra guiada»."
            )
            self.guided_plan_text.insert("1.0", msg, "pending")
            self.guided_plan_text.config(state="disabled")
            return

        target_chars = [ch for ch in self.target_word if ch != " "]
        typed_chars = [ch for ch in self.decoded_text if ch != " "]
        active_idx = len(typed_chars)

        self.guided_plan_text.insert("end", "Reproducir en orden:  ", "pending")
        for idx, ch in enumerate(target_chars):
            code = CHAR_TO_MORSE.get(ch, "?")
            piece = f"{ch} ({code})"
            if idx < len(typed_chars):
                tag = "done" if typed_chars[idx] == ch else "wrong"
            elif idx == active_idx:
                if self.current_symbol_seq and not code.startswith(self.current_symbol_seq):
                    tag = "wrong"
                else:
                    tag = "current"
            else:
                tag = "pending"

            self.guided_plan_text.insert("end", piece, tag)
            if idx < len(target_chars) - 1:
                self.guided_plan_text.insert("end", "  →  ", "pending")

        if active_idx < len(target_chars):
            next_ch = target_chars[active_idx]
            next_code = CHAR_TO_MORSE.get(next_ch, "?")
            self.guided_plan_text.insert("end", f"    |  Siguiente: {next_ch} = {next_code}", "current")

        self.guided_plan_text.config(state="disabled")

    def _set_feedback(self, msg, fg="#1b4f72", bg="#eaf2f8"):
        self.feedback_label.config(text=f"Guía: {msg}", fg=fg, bg=bg)

    def _update_speed_indicators(self, last_symbol=None, held_sec=None):
        ref_wpm = self.wpm_scale.get()
        ref_dot_ms = self.dot_duration() * 1000.0
        est_wpm = self._estimate_sending_wpm()

        if est_wpm is None:
            self.live_wpm_var.set("Velocidad real: -- WPM")
            self.pace_status_var.set(f"Referencia: {ref_wpm} WPM (punto ≈ {ref_dot_ms:.0f} ms)")
            return

        self.live_wpm_var.set(f"Velocidad real: {est_wpm:.1f} WPM (ref. {ref_wpm} WPM)")
        diff = est_wpm - ref_wpm
        if abs(diff) <= 2.0:
            self.pace_status_var.set("Ritmo: ajustado al estándar")
        elif diff < -2.0:
            self.pace_status_var.set(f"Ritmo: más lento ({diff:+.1f} WPM)")
        else:
            self.pace_status_var.set(f"Ritmo: más rápido ({diff:+.1f} WPM)")

        if last_symbol == "." and held_sec is not None:
            ratio = (held_sec * 1000.0) / ref_dot_ms
            if ratio > 1.45:
                self._set_feedback(
                    f"Punto algo largo ({held_sec*1000:.0f} ms vs {ref_dot_ms:.0f} ms). Acórtalo para evitar confusión con raya.",
                    fg="#9a7d0a",
                    bg="#fcf3cf",
                )
        elif last_symbol == "-" and held_sec is not None:
            expected_dash_ms = ref_dot_ms * 3.0
            ratio = (held_sec * 1000.0) / expected_dash_ms
            if ratio < 0.72:
                self._set_feedback(
                    f"Raya algo corta ({held_sec*1000:.0f} ms vs {expected_dash_ms:.0f} ms). Alárgala un poco (3x punto).",
                    fg="#9a7d0a",
                    bg="#fcf3cf",
                )

    # ------------------------------------------------------------------ temporizadores
    def _cancel_after(self, attr):
        """Cancela el temporizador guardado en self.<attr> (si existe) y lo pone a None."""
        after_id = getattr(self, attr)
        if after_id is not None:
            try:
                self.root.after_cancel(after_id)
            except Exception:
                pass
            setattr(self, attr, None)

    def _cancel_timers(self):
        self._cancel_after("letter_timer_id")
        self._cancel_after("word_timer_id")

    def _cancel_receive_timer(self):
        self._cancel_after("next_rx_timer_id")

    def _cancel_hint_timer(self):
        self._cancel_after("hint_timer_id")

    def _cancel_advance_timer(self):
        self._cancel_after("advance_timer_id")

    def _clear_demo_timers(self):
        for after_id in self.demo_after_ids:
            try:
                self.root.after_cancel(after_id)
            except Exception:
                pass
        self.demo_after_ids.clear()
        self.tone.stop()
        for btn in self.char_buttons.values():
            btn.config(bg="#eef2f7", fg="#000000")

    def _finish_round(self, delay_ms):
        """Marca la ronda como resuelta y programa (una sola vez) el siguiente objetivo."""
        self.round_done = True
        self._cancel_hint_timer()
        self._cancel_advance_timer()
        self.advance_timer_id = self.root.after(delay_ms, self._next_target)

    # ------------------------------------------------------------------ pista (Enviar aleatorio)
    def _start_hint_countdown(self):
        self._cancel_hint_timer()
        delay_ms = int(self.hint_scale.get()) * 1000
        self.hint_timer_id = self.root.after(delay_ms, self._on_hint_timeout)

    def _on_hint_timeout(self):
        self.hint_timer_id = None
        if self.mode_var.get() == "random_char" and not self.round_done:
            code = CHAR_TO_MORSE.get(self.target_char, "?")
            self._reveal_hint(f"Pista: '{self.target_char}' = {code}. Te estás demorando.")

    def _reveal_hint(self, message=None):
        """Muestra el Morse del carácter aleatorio (por tardanza o por error)."""
        self._cancel_hint_timer()
        if self.mode_var.get() != "random_char" or self.show_hint or self.round_done:
            return
        self.show_hint = True
        self._update_target_display()
        self._refresh_alphabet_labels()
        if message:
            self._set_feedback(message, "#9a7d0a", "#fcf3cf")

    # ------------------------------------------------------------------ comprobaciones
    def _check_sequence_against_target(self):
        """Comprueba si la secuencia en curso encaja con el carácter esperado."""
        mode = self.mode_var.get()
        if mode in ("free", "receive"):
            return

        if mode == "random_char":
            expected_char = self.target_char
        else:
            target_clean = self.target_word.replace(" ", "")
            typed_clean = self.decoded_text.replace(" ", "")
            next_idx = len(typed_clean)
            if next_idx >= len(target_clean):
                return
            expected_char = target_clean[next_idx]

        expected_morse = CHAR_TO_MORSE.get(expected_char, "")
        if self.current_symbol_seq and not expected_morse.startswith(self.current_symbol_seq):
            if mode == "random_char":
                self._reveal_hint()
                self._set_feedback(
                    f"La secuencia '{self.current_symbol_seq}' no encaja con el carácter pedido. Espera o pulsa Limpiar.",
                    fg="#922b21",
                    bg="#fadbd8",
                )
            else:
                self._set_feedback(
                    f"La secuencia '{self.current_symbol_seq}' no coincide con '{expected_char}' ({expected_morse}). Espera o pulsa Limpiar.",
                    fg="#922b21",
                    bg="#fadbd8",
                )

    # ------------------------------------------------------------------ reproducción de audio
    def _play_text(self, text):
        """Programa la reproducción de un texto (carácter, palabra o frase) con espaciado estándar:
        1 punto entre símbolos, 3 entre letras, 7 entre palabras."""
        self._clear_demo_timers()

        dot_ms = max(30, int(self.dot_duration() * 1000))
        elapsed = 0
        for w_idx, word in enumerate(text.split(" ")):
            if w_idx > 0:
                elapsed += dot_ms * 7
            first_letter = True
            for ch in word:
                code = CHAR_TO_MORSE.get(ch)
                if not code:
                    continue
                if not first_letter:
                    elapsed += dot_ms * 3
                first_letter = False
                for s_idx, symbol in enumerate(code):
                    dur = dot_ms if symbol == "." else dot_ms * 3
                    on_id = self.root.after(elapsed, self.tone.start)
                    off_id = self.root.after(elapsed + dur, self.tone.stop)
                    self.demo_after_ids.extend([on_id, off_id])
                    elapsed += dur
                    if s_idx < len(code) - 1:
                        elapsed += dot_ms

        reset_id = self.root.after(elapsed + 60, self._clear_demo_timers)
        self.demo_after_ids.append(reset_id)

    def play_character_morse(self, char, highlight_button=True, announce=True):
        """Reproduce la secuencia de puntos y rayas de un carácter por la salida configurada."""
        code = CHAR_TO_MORSE.get(char)
        if not code:
            return

        self._play_text(char)
        if highlight_button:
            btn = self.char_buttons.get(char)
            if btn is not None:
                btn.config(bg="#1f618d", fg="#ffffff")

        if announce:
            if self._table_hidden():
                msg = f"Escuchando '{char}' a {self.wpm_scale.get()} WPM."
            else:
                msg = f"Escuchando '{char}' -> {code} a {self.wpm_scale.get()} WPM."
            self._set_feedback(msg, "#1f618d", "#ebf5fb")

    def play_target(self):
        """Reproduce el carácter aleatorio, el carácter de recepción o la palabra objetivo."""
        mode = self.mode_var.get()
        if mode == "receive":
            self._play_text(self.receive_char)
            self._set_feedback(
                f"Escuchando carácter de recepción a {self.wpm_scale.get()} WPM... pulsa la letra o número en el teclado.",
                "#1f618d",
                "#ebf5fb",
            )
            try:
                self.root.focus_set()
            except Exception:
                pass
        elif mode == "random_char":
            # Sin resaltar el botón ni mostrar el código: no se delata el carácter
            self._play_text(self.target_char)
            self._set_feedback("Reproduciendo el carácter objetivo...", "#1f618d", "#ebf5fb")
        elif mode == "word":
            self._play_text(self.target_word)
            self._set_feedback(
                f"Reproduciendo objetivo '{self.target_word}' a {self.wpm_scale.get()} WPM.", "#1f618d", "#ebf5fb"
            )

    # ------------------------------------------------------------------ recepción
    def _start_receive_round(self):
        """Selecciona un carácter aleatorio para recepción auditiva y lo reproduce."""
        self._cancel_receive_timer()
        self.awaiting_next_receive = False
        pool = self._random_pool()
        candidates = [c for c in pool if c != self.receive_char] or pool
        self.receive_char = random.choice(candidates)
        self._update_target_display()
        self._reset_rx_key_indicator()
        self._set_feedback(
            f"Escucha el carácter ({self.wpm_scale.get()} WPM) y pulsa la letra o número en el teclado. (Espacio/Enter repite)",
            "#1b4f72",
            "#eaf2f8",
        )
        try:
            self.root.after(50, self.root.focus_force)
        except Exception:
            pass
        self.play_character_morse(self.receive_char, highlight_button=False, announce=False)

    def _extract_morse_char(self, event):
        """Obtiene una letra (A-Z) o número (0-9) desde event.char o event.keysym."""
        raw_char = (event.char or "").strip()
        if raw_char:
            upper_char = raw_char.upper()
            if upper_char in VALID_CHARS:
                return upper_char

        raw_key = (event.keysym or "").strip()
        if not raw_key:
            return None

        upper_key = raw_key.upper()
        if len(upper_key) == 1 and upper_key in VALID_CHARS:
            return upper_key

        if upper_key.startswith("KP_") and len(upper_key) == 4 and upper_key[3] in VALID_CHARS:
            return upper_key[3]

        return None

    def _on_keyboard_press(self, event):
        """Gestiona la respuesta por teclado en el modo de recepción auditiva."""
        if self.mode_var.get() != "receive":
            return

        widget_cls = event.widget.winfo_class() if event.widget else ""
        if widget_cls in ("TCombobox", "Scale", "Entry", "Text", "Spinbox"):
            return

        if event.keysym in ("space", "Return", "KP_Enter"):
            self.play_target()
            return "break"

        ch = self._extract_morse_char(event)
        if not ch:
            if event.keysym not in ("Shift_L", "Shift_R", "Control_L", "Control_R", "Alt_L", "Alt_R"):
                self._set_feedback(
                    f"Tecla no válida -> char={event.char!r}, keysym={event.keysym!r}. Pulsa A-Z o 0-9.",
                    "#9a7d0a",
                    "#fcf3cf",
                )
            return

        if self.awaiting_next_receive:
            return "break"

        self.awaiting_next_receive = True
        self._clear_demo_timers()
        expected = self.receive_char
        expected_code = CHAR_TO_MORSE.get(expected, "")
        self._append_text(f"{ch} ")

        is_correct = ch == expected
        self._set_rx_key_indicator(ch, is_correct, expected, expected_code)

        if is_correct:
            self.rx_hits += 1
            self.target_label.config(text=f"¡Correcto! Era '{expected}' ({expected_code})", fg="#1e8449")
            self.target_morse_label.config(text=f"Has tecleado '{ch}' correctamente.")
            self._set_feedback(
                f"¡Bien! Escuchaste '{expected}' ({expected_code}) y tecleaste '{ch}'. Siguiente...",
                "#1e8449",
                "#eafaf1",
            )
        else:
            self.rx_misses += 1
            typed_code = CHAR_TO_MORSE.get(ch, "")
            self.target_label.config(text=f"Era '{expected}' ({expected_code})", fg="#922b21")
            self.target_morse_label.config(text=f"Tecleaste '{ch}' ({typed_code}).")
            self._set_feedback(
                f"Tecleaste '{ch}' ({typed_code}), pero el carácter era '{expected}' ({expected_code}). Siguiente...",
                "#922b21",
                "#fadbd8",
            )

        self._update_rx_stats()
        self._cancel_receive_timer()
        self.next_rx_timer_id = self.root.after(NEXT_ROUND_RECEIVE_MS, self._start_receive_round)
        return "break"

    # ------------------------------------------------------------------ dispositivos de audio
    def _refresh_devices(self):
        self.outputs = list_output_devices()
        labels = [label for _, label in self.outputs] if self.outputs else ["Sin dispositivos de salida"]
        self.device_combo["values"] = labels
        if self.outputs:
            idx = detect_preferred_device(self.outputs)
            self.tone.set_device(idx)
            for i, (d_idx, _) in enumerate(self.outputs):
                if d_idx == idx:
                    self.device_combo.current(i)
                    break

    def _on_device_selected(self, _event):
        pos = self.device_combo.current()
        if 0 <= pos < len(self.outputs):
            dev_idx = self.outputs[pos][0]
            self.tone.set_device(dev_idx)

    def _test_tone(self):
        self._clear_demo_timers()
        self.tone.start()
        if self.tone.error:
            self._set_feedback(
                f"No se pudo abrir la salida de audio: {self.tone.error}", "#922b21", "#fadbd8"
            )
            return
        self._set_feedback("Reproduciendo tono de prueba (1 s).", "#1f618d", "#ebf5fb")
        end_id = self.root.after(1000, self.tone.stop)
        self.demo_after_ids.append(end_id)

    def _center_pad_text(self, event):
        self.pad.coords(self.pad_text_id, event.width / 2, event.height / 2)

    # ------------------------------------------------------------------ cambios de modo / objetivo
    def _on_include_numbers_toggle(self):
        pool = self._random_pool()
        mode = self.mode_var.get()
        if mode == "random_char" and self.target_char not in pool:
            self._next_target()
        elif mode == "receive" and self.receive_char not in pool:
            self._start_receive_round()
        else:
            self._set_feedback(
                f"Números {'incluidos (A-Z y 0-9)' if self.include_numbers_var.get() else 'excluidos (solo A-Z)'}.",
                "#1b4f72",
                "#eaf2f8",
            )

    def _on_mode_change(self):
        self._cancel_hint_timer()
        self._cancel_advance_timer()
        self._cancel_receive_timer()
        self._clear_demo_timers()
        self.show_hint = False
        self.round_done = False
        mode = self.mode_var.get()
        self._update_rx_stats()
        self._reset_rx_key_indicator()

        if mode == "word":
            self.next_btn.config(state="normal", text="Nueva palabra")
            self.listen_btn.config(state="normal", text="Escuchar objetivo")
            self._next_target()
        elif mode == "random_char":
            self.next_btn.config(state="normal", text="Nuevo carácter")
            self.listen_btn.config(state="normal", text="Escuchar objetivo")
            self._next_target()
        elif mode == "receive":
            self.next_btn.config(state="normal", text="Siguiente carácter")
            self.listen_btn.config(state="normal", text="Repetir audio")
            self._clear_all()
            self._start_receive_round()
        else:
            self.next_btn.config(state="disabled", text="Siguiente")
            self.listen_btn.config(state="disabled", text="Escuchar objetivo")
            self.target_label.config(text="MODO LIBRE", fg="#1b4f72")
            self.target_morse_label.config(text="Envía cualquier letra, número o palabra con tu manipulador")
            self._clear_all()
            self._set_feedback("Modo libre activo: envía letras y números a tu ritmo.", "#1b4f72", "#eaf2f8")

        self._refresh_alphabet_labels()

    def _next_target(self):
        self._cancel_advance_timer()
        self._cancel_hint_timer()
        self.round_done = False
        mode = self.mode_var.get()

        if mode == "receive":
            self._start_receive_round()
        elif mode == "random_char":
            pool = self._random_pool()
            candidates = [c for c in pool if c != self.target_char] or pool
            self.target_char = random.choice(candidates)
            self.show_hint = False
            self._update_target_display()
            self._clear_all()
            self._refresh_alphabet_labels()
            rango_txt = "A-Z y 0-9" if self.include_numbers_var.get() else "solo A-Z"
            self._set_feedback(
                f"Carácter aleatorio ({rango_txt}): '{self.target_char}'. Envíalo de memoria; la pista aparece si tardas o fallas.",
                "#1b4f72",
                "#eaf2f8",
            )
            self._start_hint_countdown()
        elif mode == "word":
            self.target_word = random.choice(PRACTICE_WORDS)
            self._update_target_display()
            self._clear_all()
            self._set_feedback(f"Nuevo objetivo: '{self.target_word}'. Sigue la secuencia Morse mostrada.", "#1b4f72", "#eaf2f8")

    def _update_target_display(self):
        mode = self.mode_var.get()
        if mode == "receive":
            self.target_label.config(text="RECEPCIÓN AUDITIVA: ¿Qué carácter suena?", fg="#1b4f72")
            self.target_morse_label.config(text="Pulsa directamente la letra o número en el teclado (Espacio/Enter repite)")
        elif mode == "random_char":
            self.target_label.config(text=f"Carácter aleatorio: {self.target_char}", fg="#1b4f72")
            if self.show_hint:
                code = CHAR_TO_MORSE.get(self.target_char, "?")
                self.target_morse_label.config(text=f"Morse: {code}")
            else:
                self.target_morse_label.config(text="Morse: (oculto, aparecerá si tardas o te equivocas)")
        elif mode == "word":
            self.target_label.config(text=f"Objetivo: {self.target_word}", fg="#1b4f72")
            morse_parts = []
            for ch in self.target_word:
                if ch == " ":
                    morse_parts.append("/")
                else:
                    morse_parts.append(CHAR_TO_MORSE.get(ch, "?"))
            self.target_morse_label.config(text="Morse: " + "  ".join(morse_parts))
        self._update_guided_plan_display()

    # ------------------------------------------------------------------ manipulador (ratón)
    def _on_key_down(self, _event):
        if self.mode_var.get() == "receive":
            return
        self._clear_demo_timers()
        self._cancel_timers()
        self.press_time = time.perf_counter()
        self.pad.config(bg="#27ae60")
        self.tone.start()

    def _schedule_commit_timers(self):
        """Programa el cierre de letra y de palabra tras el silencio posterior a una pulsación."""
        dot = self.dot_duration()
        self._cancel_timers()
        self.letter_timer_id = self.root.after(int(dot * LETTER_GAP_DOTS * 1000), self._commit_letter)
        self.word_timer_id = self.root.after(int(dot * WORD_GAP_DOTS * 1000), self._commit_space)

    def _on_key_up(self, _event):
        if self.mode_var.get() == "receive":
            return
        self.tone.stop()
        self.pad.config(bg="#2c3e50")
        if self.press_time is None:
            return

        now = time.perf_counter()
        held = now - self.press_time
        self.press_time = None
        self.release_time = now

        if held < MIN_PRESS_S:
            self._set_feedback(
                f"Pulsación demasiado corta (<{MIN_PRESS_S * 1000:.0f} ms, posible rebote mecánico). Ignorada.",
                "#9a7d0a",
                "#fcf3cf",
            )
            # El rebote canceló los temporizadores al pulsar: si había una letra a medias, reprogramarlos
            if self.current_symbol_seq:
                self._schedule_commit_timers()
            return

        dot = self.dot_duration()
        symbol = "." if held < dot * DASH_THRESHOLD else "-"
        if symbol == ".":
            self.dot_samples.append(held)
            del self.dot_samples[:-MAX_DOT_SAMPLES]

        self.current_symbol_seq += symbol
        self.current_seq_var.set(self.current_symbol_seq)
        self.last_timing_var.set(f"Pulsación: {held * 1000:.0f} ms -> '{symbol}' (ref. punto: {dot * 1000:.0f} ms)")

        self._set_feedback(
            f"Registrado '{symbol}' ({held * 1000:.0f} ms). Haz pausa breve para cerrar el carácter.",
            "#1e8449",
            "#eafaf1",
        )
        self._update_speed_indicators(last_symbol=symbol, held_sec=held)
        self._check_sequence_against_target()
        self._update_guided_plan_display()
        self._schedule_commit_timers()

    def _commit_letter(self):
        self.letter_timer_id = None
        if not self.current_symbol_seq:
            return
        seq = self.current_symbol_seq
        char = MORSE_TO_CHAR.get(seq, "?")
        self._append_text(char)
        self.current_symbol_seq = ""
        self.current_seq_var.set("")

        mode = self.mode_var.get()
        if char == "?":
            self._set_feedback(f"Secuencia '{seq}' no reconocida en el alfabeto/números.", "#922b21", "#fadbd8")
            if mode == "random_char":
                self._reveal_hint()
        elif mode == "random_char":
            if self.round_done:
                pass
            elif char == self.target_char:
                self.target_label.config(text=f"¡Correcto! ({self.target_char})", fg="#1e8449")
                self._set_feedback(
                    f"Carácter '{char}' ({seq}) enviado correctamente. Cargando siguiente...",
                    "#1e8449",
                    "#eafaf1",
                )
                self._finish_round(NEXT_ROUND_RANDOM_MS)
            else:
                self._reveal_hint()
                self._set_feedback(
                    f"Enviaste '{char}' ({seq}), pero tocaba '{self.target_char}' ({CHAR_TO_MORSE.get(self.target_char, '')}).",
                    "#922b21",
                    "#fadbd8",
                )
        elif mode == "word":
            target_clean = self.target_word.replace(" ", "")
            typed_clean = self.decoded_text.replace(" ", "")
            idx = len(typed_clean) - 1
            if 0 <= idx < len(target_clean):
                expected = target_clean[idx]
                if char == expected:
                    self._set_feedback(f"Letra '{char}' ({seq}) correcta.", "#1e8449", "#eafaf1")
                else:
                    self._set_feedback(
                        f"Enviaste '{char}' ({seq}), pero tocaba '{expected}' ({CHAR_TO_MORSE.get(expected, '')}).",
                        "#922b21",
                        "#fadbd8",
                    )

        self._update_guided_plan_display()
        self._check_practice_completion()

    def _commit_space(self):
        self.word_timer_id = None
        if self.mode_var.get() != "word" or self.round_done:
            return
        if self.decoded_text and not self.decoded_text.endswith(" "):
            self._append_text(" ")
            self._check_practice_completion()

    def _append_text(self, s):
        self.decoded_text += s
        self.output_box.config(state="normal")
        self.output_box.delete("1.0", "end")
        self.output_box.insert("1.0", self.decoded_text)
        self.output_box.config(state="disabled")

    def _check_practice_completion(self):
        if self.mode_var.get() != "word" or self.round_done:
            return
        cleaned = self.decoded_text.strip()
        if cleaned == self.target_word:
            self.target_label.config(text=f"¡Correcto! ({self.target_word})", fg="#1e8449")
            self._set_feedback(f"Palabra '{self.target_word}' completada correctamente. Cargando siguiente...", "#1e8449", "#eafaf1")
            self._finish_round(NEXT_ROUND_WORD_MS)

    def _clear_all(self):
        self._cancel_receive_timer()
        self._clear_demo_timers()
        self._cancel_timers()
        self.current_symbol_seq = ""
        self.decoded_text = ""
        self.current_seq_var.set("")
        self.output_box.config(state="normal")
        self.output_box.delete("1.0", "end")
        self.output_box.config(state="disabled")
        if self.mode_var.get() in ("word", "random_char"):
            self.target_label.config(fg="#1b4f72")
        self._reset_rx_key_indicator()
        self._update_guided_plan_display()

    def _on_close(self):
        for attr in (
            "_clear_demo_timers",
            "_cancel_timers",
            "_cancel_receive_timer",
            "_cancel_hint_timer",
            "_cancel_advance_timer",
        ):
            try:
                getattr(self, attr)()
            except Exception:
                pass
        try:
            self.tone.close()
        except Exception:
            pass
        try:
            self.root.quit()
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass


if __name__ == "__main__":
    root = tk.Tk()
    app = MorseTrainerApp(root)
    root.mainloop()

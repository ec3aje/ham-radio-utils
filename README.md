# ham-radio-utils

Colección de scripts y pequeñas utilidades de código abierto para **radioafición**, desarrolladas en **Python**, **C++** y plataformas como **ESP32**.

Mantenido por **EC3AJE Joan** · Más información y artículos en mi blog: [EC3AJE](https://ec3aje.blogspot.com/)

---

## Utilidades incluidas

| Carpeta / Archivo | Tecnología | Descripción |
| :--- | :--- | :--- |
| [`py-fusion-adif/fusion_adif.py`](./py-fusion-adif/fusion_adif.py) | Python (Tkinter) | Fusionador gráfico de libros de guardia ADIF (`.adi`, `.adif`, `.ide`) con detección y eliminación de QSOs duplicados. |
| [`py-CW/morse.py`](./py-CW/morse.py) | Python (Tkinter + sounddevice) | Entrenador de Telegrafía Morse |
| [`py-puente-UDP/puente_UDP_logger.py`](./py-puente-UDP/puente_UDP_logger.py) | Python | Escucha tramas UDP del protocolo FT8 (WSJT-X / qFT8) reenvía todas las tramas intactas a múltiples destinos, (puertos 2238 y 2239)  muestra un contador de contactos y colores de la trama por consola + guarda un registro en disco y reproduce un aviso sonoro por cada nuevo contacto registrado.|

*(Iré añadiendo nuevas herramientas en sus respectivas carpetas a medida que se publiquen).*

---

## Cómo descargar un script sin usar Git

Si vienes desde el blog y solo quieres descargar una utilidad concreta:

1. Entra en la carpeta o archivo que te interese en la tabla superior.
2. Haz clic en el botón **Raw** (arriba a la derecha del código) o en el icono de **descarga** (`Download raw file`).
3. Guarda el archivo en tu ordenador y ejecútalo (en el caso de Python: `python fusion_adif.py`).

---

## Notas importantes

* **Desarrollo asistido por IA:** Algunas utilidades de este repositorio han sido creadas o depuradas con asistencia de inteligencia artificial y posteriormente revisadas y probadas por **EC3AJE Joan**.
* **Uso en estación:** Haz siempre copia de seguridad de tus libros de guardia antes de procesar ficheros, y verifica frecuencias, potencias y ROE antes de realizar cualquier transmisión.

---

## Licencia

Este proyecto se distribuye bajo la **Licencia MIT**. Consulta el archivo [LICENSE](./LICENSE) para más detalles.

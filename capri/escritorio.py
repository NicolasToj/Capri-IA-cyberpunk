"""
Capri en el escritorio: su OJO vivo flotando y un cuadro tipo terminal para hablarle.

- El ojo parpadea, sigue al mouse y cambia de color: rojo escuchando, ámbar entendiendo,
  blanco mirando, azul pensando, verde hablando (con rayitos rojos).
- Clic en el ojo: abre o esconde el cuadro. Ctrl+clic: te escucha (sin F9). Arrastrar: lo mueves.
  Clic derecho: menú.
- Por voz o chat: "Capri, despliégate" (cuadro), "Capri, ventana completa", "Capri, escóndete".
- Vive en el monitor que elijas en 🛡 (y lo que mira se elige aparte).
- Si el ojo está apagado, vuelve la pastillita de siempre (indicador.py).
Todo en un solo hilo de Tk. Si algo falla aquí, Capri sigue funcionando igual.
"""
import json
import math
import queue
import random
import sys
import threading
import time

import httpx

import actividad
import indicador

COLOR_ESTADO = {
    "inactivo": "#00ff6b", "escuchando": "#ff2e4d", "entendiendo": "#ffb020",
    "mirando": "#ffffff", "pensando": "#3d8bff", "hablando": "#00ff6b",
}
TEXTO_ESTADO = {"inactivo": "En espera", "escuchando": "Escuchando", "entendiendo": "Entendiendo",
                "mirando": "Mirando", "pensando": "Pensando", "hablando": "Hablando"}
TRANSPARENTE = "#010203"
FONDO = "#080416"
FONDO_LOG = "#05030f"
BORDE = "#1fd6b4"          # turquesa del cuadro (como la imagen)
VERDE = "#00ff6b"
AZUL = "#2a62c9"
TAM = 150                  # ventana del ojo (el ojo mide un poco menos: deja aire para los rayos)
FUENTE = ("Consolas", 10)
GLITCH = "▓▒░█#@%&$§<>/\\|=+*?01"   # letras "basura" que aparecen antes de cada letra real

_pedidos: queue.Queue = queue.Queue()
_zonas: list = []          # rectángulos del ojo y del globo (para no hacerse clic a sí misma)


def zonas() -> list[tuple]:
    return list(_zonas)
_contexto: dict = {}


def pedir(accion: str):
    """Desde otros hilos (servidor, voz): 'abrir', 'completa', 'cerrar', 'alternar', 'identificar', 'reubicar'."""
    _pedidos.put(accion)


# ------------------------------------------------------------------
#  Monitores (mismo orden que ojos.py: de izquierda a derecha)
# ------------------------------------------------------------------

def monitores() -> list[dict]:
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            class MONITORINFO(ctypes.Structure):
                _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                            ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

            lista = []
            PROC = ctypes.WINFUNCTYPE(ctypes.c_int, wintypes.HMONITOR, wintypes.HDC,
                                      ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

            def cada(hmon, _hdc, _rect, _dato):
                info = MONITORINFO()
                info.cbSize = ctypes.sizeof(MONITORINFO)
                ctypes.windll.user32.GetMonitorInfoW(hmon, ctypes.byref(info))
                m, w = info.rcMonitor, info.rcWork
                lista.append({"izq": m.left, "arriba": m.top, "ancho": m.right - m.left, "alto": m.bottom - m.top,
                              "trabajo": (w.left, w.top, w.right, w.bottom), "principal": bool(info.dwFlags & 1)})
                return 1

            ctypes.windll.user32.EnumDisplayMonitors(None, None, PROC(cada), 0)
            lista.sort(key=lambda m: m["izq"])
            for i, m in enumerate(lista, 1):
                m["numero"] = i
            if lista:
                return lista
        except Exception as e:
            print(f"[escritorio] monitores: {e}")
    return [{"numero": 1, "izq": 0, "arriba": 0, "ancho": 1920, "alto": 1080,
             "trabajo": (0, 0, 1920, 1040), "principal": True}]


def monitor_en(x: float, y: float) -> dict:
    """El monitor que contiene ese punto (o el más cercano)."""
    lista = monitores()
    for m in lista:
        if m["izq"] <= x < m["izq"] + m["ancho"] and m["arriba"] <= y < m["arriba"] + m["alto"]:
            return m
    return min(lista, key=lambda m: abs(m["izq"] + m["ancho"] / 2 - x) + abs(m["arriba"] + m["alto"] / 2 - y))


def _clave(m: dict) -> str:
    return f"{m['izq']},{m['arriba']},{m['ancho']}"


def monitor_elegido(valor: str) -> dict:
    lista = monitores()
    if valor.isdigit():
        n = int(valor)
        if 1 <= n <= len(lista):
            return lista[n - 1]
    return next((m for m in lista if m["principal"]), lista[0])


# ------------------------------------------------------------------
#  Dibujo del ojo (PIL, con bordes suaves)
# ------------------------------------------------------------------

def _rgb(h: str) -> tuple[int, int, int]:
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


def _mezcla(a: str, b: str, t: float) -> tuple[int, int, int]:
    x, y = _rgb(a), _rgb(b)
    return tuple(round(x[i] * (1 - t) + y[i] * t) for i in range(3))


def dibujar_ojo(color: str, dx: float, dy: float, parpado: float, pulso: float, rayos: bool):
    """Devuelve una imagen RGB del ojo sobre el color transparente. dx, dy en -1..1 (hacia dónde mira)."""
    from PIL import Image, ImageDraw
    k = 2                                   # se dibuja al doble y se achica: bordes suaves
    S = TAM * k
    c = S / 2
    R = S * 0.36 * (1 + 0.03 * pulso)
    img = Image.new("RGB", (S, S), _rgb(TRANSPARENTE))
    d = ImageDraw.Draw(img)

    # halo fino del color del estado
    r = R + 4 * k
    d.ellipse([c - r, c - r, c + r, c + r], outline=_mezcla(TRANSPARENTE, color, 0.35), width=2 * k)
    # cuerpo negro
    d.ellipse([c - R, c - R, c + R, c + R], fill=(6, 4, 14), outline=_mezcla("#000000", color, 0.55), width=2 * k)
    # anillo de color
    ra = R * 0.80
    ancho = int(R * (0.075 + 0.025 * pulso))
    d.ellipse([c - ra, c - ra, c + ra, c + ra], outline=_rgb(color), width=max(2, ancho))
    # iris azul + pupila blanca, mirando hacia (dx, dy)
    ix, iy = c + dx * R * 0.17, c + dy * R * 0.17
    ri = R * 0.40
    d.ellipse([ix - ri, iy - ri, ix + ri, iy + ri], fill=_rgb(AZUL))
    d.ellipse([ix - ri * 0.82, iy - ri * 0.82, ix + ri * 0.82, iy + ri * 0.82], outline=(60, 120, 230), width=k)
    px, py = ix + dx * R * 0.06, iy + dy * R * 0.06
    rp = R * 0.17
    d.ellipse([px - rp, py - rp, px + rp, py + rp], fill=(255, 255, 255))
    # brillito
    d.ellipse([px - rp * 1.9, py - rp * 1.9, px - rp * 1.3, py - rp * 1.3], fill=(170, 200, 255))

    # párpado: tapa de arriba y abajo (solo dentro del círculo)
    if parpado > 0.02:
        abierto = R * (1 - parpado)
        tapa = Image.new("L", (S, S), 0)
        dt = ImageDraw.Draw(tapa)
        dt.ellipse([c - R + 2 * k, c - R + 2 * k, c + R - 2 * k, c + R - 2 * k], fill=255)
        dt.rectangle([0, c - abierto, S, c + abierto], fill=0)
        img.paste((6, 4, 14), (0, 0), tapa)
        d = ImageDraw.Draw(img)
        if parpado > 0.85:
            d.line([c - R * 0.8, c, c + R * 0.8, c], fill=_rgb(color), width=2 * k)

    # rayitos rojos alrededor (cuando habla, a veces)
    if rayos:
        for _ in range(random.randint(1, 2)):
            ang = random.uniform(0, 2 * math.pi)
            r0, r1 = R * 0.98, R * random.uniform(1.30, 1.50)
            pts = []
            for j in range(7):
                t = j / 6
                rr = r0 + (r1 - r0) * t
                aa = ang + random.uniform(-0.18, 0.18)
                pts.append((c + rr * math.cos(aa), c + rr * math.sin(aa)))
            d.line(pts, fill=(110, 8, 28), width=7 * k, joint="curve")
            d.line(pts, fill=(255, 46, 77), width=3 * k, joint="curve")
            d.line(pts, fill=(255, 190, 200), width=1 * k)
    return img.resize((TAM, TAM), Image.LANCZOS)


def glitchear(img, fuerza: float = 1.0):
    """Falla de señal tipo holograma: franjas corridas, colores separados y alguna línea de "ruido"."""
    from PIL import Image, ImageChops, ImageDraw
    fondo = _rgb(TRANSPARENTE)
    w, h = img.size
    salida = img.copy()
    # franjas horizontales corridas a los lados
    y = 0
    while y < h:
        alto = random.randint(2, max(3, h // 7))
        if random.random() < 0.45 * fuerza:
            corrida = random.randint(-int(10 * fuerza) - 2, int(10 * fuerza) + 2)
            franja = img.crop((0, y, w, min(h, y + alto)))
            salida.paste(fondo, (0, y, w, min(h, y + alto)))
            salida.paste(franja, (corrida, y))
        y += alto
    # separación de colores (rojo para un lado, cian para el otro)
    if random.random() < 0.8:
        r, g, b = salida.split()
        d = random.randint(2, 4 + int(3 * fuerza))
        r = ImageChops.offset(r, d, 0)
        b = ImageChops.offset(b, -d, 0)
        salida = Image.merge("RGB", (r, g, b))
        # que el fondo siga siendo transparente donde no hay nada
        mascara = Image.eval(ImageChops.difference(img, Image.new("RGB", img.size, fondo)).convert("L"),
                             lambda v: 255 if v > 8 else 0)
        mascara = mascara.resize(img.size)
        vacio = Image.new("RGB", img.size, fondo)
        borde = ImageChops.offset(mascara, d, 0)
        borde = ImageChops.lighter(borde, ImageChops.offset(mascara, -d, 0))
        borde = ImageChops.lighter(borde, mascara)
        salida = Image.composite(salida, vacio, borde)
    # líneas de ruido
    dib = ImageDraw.Draw(salida)
    for _ in range(random.randint(0, 2)):
        yy = random.randint(int(h * 0.2), int(h * 0.8))
        x0 = random.randint(0, w // 3)
        dib.line([x0, yy, x0 + random.randint(w // 4, w // 2), yy],
                 fill=random.choice([(0, 255, 107), (255, 46, 77), (90, 200, 255)]), width=1)
    return salida


# ------------------------------------------------------------------
#  La app de escritorio
# ------------------------------------------------------------------

def iniciar(token: str, puerto: int, leer_cfg, oidos=lambda: None, abrir_chat_web=lambda: None):
    """leer_cfg(clave, defecto) -> str. oidos() -> objeto Oidos o None."""
    _contexto.update(token=token, puerto=puerto, leer_cfg=leer_cfg, oidos=oidos, abrir_web=abrir_chat_web)
    threading.Thread(target=_bucle, daemon=True, name="escritorio").start()


def _bucle():
    try:
        import tkinter as tk
        import tkinter.font  # noqa: F401  (para medir el alto de las líneas)
        from PIL import ImageTk
    except Exception as e:
        print(f"[escritorio] sin tkinter/PIL: {e}")
        return
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.user32.SetProcessDPIAware()   # coordenadas reales en todos los monitores
        except Exception:
            pass
    try:
        App(tk, ImageTk).correr()
    except Exception as e:
        print(f"[escritorio] se cayó: {type(e).__name__}: {e}")


class App:
    def __init__(self, tk, ImageTk):
        self.tk, self.ImageTk = tk, ImageTk
        self.cfg = _contexto["leer_cfg"]
        self.base = f"http://127.0.0.1:{_contexto['puerto']}"
        self.cab = {"x-token": _contexto["token"]}
        self.raiz = tk.Tk()
        self.raiz.withdraw()
        self.resultados: queue.Queue = queue.Queue()

        # --- ojo ---
        self.ojo = tk.Toplevel(self.raiz)
        self.ojo.overrideredirect(True)
        self.ojo.attributes("-topmost", True)
        if sys.platform == "win32":
            self.ojo.attributes("-toolwindow", True)
            self.ojo.attributes("-transparentcolor", TRANSPARENTE)
        self.ojo.configure(bg=TRANSPARENTE)
        self.lienzo = tk.Label(self.ojo, bd=0, bg=TRANSPARENTE, cursor="hand2")
        self.lienzo.pack()
        self.foto = None
        self.mirada = [0.0, 0.0]
        self.mira_otro = (0.0, (0.0, 0.0))      # (hasta cuándo, hacia dónde): a veces mira a otro lado
        self.prox_curiosa = time.time() + random.uniform(5, 12)
        self.glitch_hasta = 0.0
        self.prox_glitch = time.time() + random.uniform(6, 15)
        self.parpado, self.prox_parpadeo, self.parpadeando = 0.0, time.time() + 3, 0.0
        self.arrastre = None
        self.monitor_actual = None
        self.revisado_monitor = 0.0
        self.vuelo = None                 # (x0, y0, x1, y1, inicio, duración): se desliza en vez de saltar
        self.prox_paseo = time.time() + random.uniform(15, 30) * 60
        self.ojo_visible = False
        self.lienzo.bind("<ButtonPress-1>", self._presionar)
        self.lienzo.bind("<B1-Motion>", self._mover)
        self.lienzo.bind("<ButtonRelease-1>", self._soltar)
        self.lienzo.bind("<Button-3>", self._menu)

        # --- pastillita (cuando el ojo está apagado) ---
        indicador.crear(tk, self.raiz, lambda: self.cfg("cfg_indicador", "1") == "1" and self.cfg("cfg_ojo", "1") != "1",
                        area=lambda: monitor_elegido(self.cfg("cfg_monitor_vive", "principal"))["trabajo"])

        # --- cuadro tipo terminal ---
        self.panel = None
        self.completo = False
        self.cerrado_a_mano = False     # si lo cierras tú, no se vuelve a abrir solo hasta que lo pidas
        self.cerrado_por_juego = False
        self.es_globo = False           # globo = solo la última charla, y se baja solo
        self.cerrar_en = None
        self.sobre_panel = False
        self.panel_pos = None           # si moviste el cuadro a mano: (x, borde de abajo)
        self.cargar_todo = False
        self.pidiendo = False
        self.largo_ultimo = 0
        self.ultimo_id = None
        self.ultimo_estado = ""

    # ---------- arranque ----------

    def correr(self):
        self._ubicar_ojo()
        self._tic()
        self._atender()
        self.raiz.mainloop()

    # ---------- ojo: posición ----------

    def _ubicar_ojo(self, forzar=False):
        m = monitor_elegido(self.cfg("cfg_monitor_vive", "principal"))
        clave = _clave(m)
        if clave == self.monitor_actual and not forzar:
            return
        self.monitor_actual = clave
        guardado = self._posiciones().get(clave)
        izq, arriba, der, abajo = m["trabajo"]
        if guardado:
            x, y = guardado
        else:
            x, y = der - TAM - 24, abajo - TAM - 24
        x = min(max(izq, x), der - TAM)
        y = min(max(arriba, y), abajo - TAM)
        self._volar_a(x, y)

    def _volar_a(self, x: float, y: float, duracion: float = 0.7):
        """Se desliza hasta (x, y). Si todavía no se ve, aparece ahí directo."""
        if not self.ojo_visible:
            self.ojo.geometry(f"{TAM}x{TAM}+{int(x)}+{int(y)}")
            return
        self.vuelo = (self.ojo.winfo_x(), self.ojo.winfo_y(), x, y, time.time(), duracion)

    def _paso_vuelo(self):
        if not self.vuelo:
            return
        x0, y0, x1, y1, t0, dur = self.vuelo
        t = min(1.0, (time.time() - t0) / dur)
        e = 1 - (1 - t) ** 3                                  # frena al llegar
        self.ojo.geometry(f"{TAM}x{TAM}+{int(x0 + (x1 - x0) * e)}+{int(y0 + (y1 - y0) * e)}")
        if self.panel and not self.panel_pos:
            self._ubicar_panel()
        if t >= 1:
            self.vuelo = None
            self._guardar_posicion()

    def _venir(self):
        """"Capri, ven aquí": vuela al lado de tu mouse (y ese monitor pasa a ser su casa)."""
        mx, my = self.raiz.winfo_pointerxy()
        m = monitor_en(mx, my)
        izq, arriba, der, abajo = m["trabajo"]
        x = min(max(izq, mx + 40), der - TAM)
        y = min(max(arriba, my - TAM // 2), abajo - TAM)
        self.monitor_actual = _clave(m)
        self._cambiar_casa(m)
        self.panel_pos = None
        self._volar_a(x, y, 0.9)

    def _cambiar_casa(self, m: dict):
        if self.cfg("cfg_monitor_vive", "principal") != str(m["numero"]):
            try:
                import nucleo
                nucleo.set_estado("cfg_monitor_vive", str(m["numero"]))
            except Exception:
                pass

    def _pasear(self):
        """Travesura: de vez en cuando se va sola a otro monitor (🛡 → Que se pasee sola)."""
        if time.time() < self.prox_paseo:
            return
        self.prox_paseo = time.time() + random.uniform(15, 30) * 60
        if self.cfg("cfg_pasear", "1") != "1" or self.ultimo_estado != "inactivo" or self.panel:
            return
        lista = [m for m in monitores() if _clave(m) != self.monitor_actual] or monitores()
        m = random.choice(lista)
        izq, arriba, der, abajo = m["trabajo"]
        x = random.choice([izq + 24, der - TAM - 24, random.randint(izq + 40, max(izq + 41, der - TAM - 40))])
        y = random.choice([abajo - TAM - 24, arriba + 24])
        self.monitor_actual = _clave(m)
        self._cambiar_casa(m)
        self._volar_a(x, y, 1.6)

    def _posiciones(self) -> dict:
        try:
            import nucleo
            return json.loads((nucleo.DATOS / "escritorio.json").read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _guardar_posicion(self):
        try:
            import nucleo
            datos = self._posiciones()
            datos[self.monitor_actual] = [self.ojo.winfo_x(), self.ojo.winfo_y()]
            (nucleo.DATOS / "escritorio.json").write_text(json.dumps(datos), encoding="utf-8")
        except Exception:
            pass

    # ---------- ojo: mouse ----------

    def _presionar(self, ev):
        self.arrastre = (ev.x_root, ev.y_root, self.ojo.winfo_x(), self.ojo.winfo_y(), False, ev.state)

    def _mover(self, ev):
        if not self.arrastre:
            return
        x0, y0, wx, wy, movido, est = self.arrastre
        if abs(ev.x_root - x0) + abs(ev.y_root - y0) > 4:
            movido = True
        self.arrastre = (x0, y0, wx, wy, movido, est)
        if movido:
            self.ojo.geometry(f"+{wx + ev.x_root - x0}+{wy + ev.y_root - y0}")
            if self.panel:
                self._ubicar_panel()

    def _soltar(self, ev):
        if not self.arrastre:
            return
        _, _, _, _, movido, est = self.arrastre
        self.arrastre = None
        if movido:
            m = monitor_en(self.ojo.winfo_x() + TAM / 2, self.ojo.winfo_y() + TAM / 2)
            self.monitor_actual = _clave(m)
            self._cambiar_casa(m)                     # lo dejaste ahí: ahí vive
            self.panel_pos = None
            self._guardar_posicion()
            if self.panel:
                self._ubicar_panel()
            return
        if est & 0x0004:            # Ctrl+clic: te escucha
            self._escuchar()
        else:
            self._alternar_panel()

    def _menu(self, ev):
        tk = self.tk
        m = tk.Menu(self.raiz, tearoff=0, bg=FONDO, fg="#eef1ff", activebackground="#173b33",
                    activeforeground=VERDE, bd=0)
        m.add_command(label="Abrir cuadro", command=lambda: self._abrir_panel(False))
        m.add_command(label="Ventana completa", command=lambda: self._abrir_panel(True))
        m.add_command(label="Escúchame (Ctrl+clic)", command=self._escuchar)
        m.add_separator()
        m.add_command(label="Abrir chat en el navegador", command=lambda: _contexto["abrir_web"]())
        m.add_command(label="Identificar monitores", command=self._identificar)
        m.add_command(label="Volver a su esquina", command=self._a_la_esquina)
        try:
            m.tk_popup(ev.x_root, ev.y_root)
        finally:
            m.grab_release()

    def _a_la_esquina(self):
        datos = self._posiciones()
        datos.pop(self.monitor_actual, None)
        try:
            import nucleo
            (nucleo.DATOS / "escritorio.json").write_text(json.dumps(datos), encoding="utf-8")
        except Exception:
            pass
        self._ubicar_ojo(forzar=True)
        if self.panel:
            self._ubicar_panel()

    def _escuchar(self):
        o = _contexto["oidos"]()
        if o is not None and hasattr(o, "escuchar_ya"):
            o.escuchar_ya()
        else:
            self._linea("sistema", "Mis oídos no están listos (¿instalaste instalar_voz.bat?)")
            self._abrir_panel(self.completo)

    # ---------- animación ----------

    def _tic(self):
        espera = 120
        try:
            self._atender_pedidos()
            if time.time() - self.revisado_monitor > 2:     # ¿cambiaste el monitor en 🛡?
                self.revisado_monitor = time.time()
                self._ubicar_ojo()
            a = actividad.leer()
            est = a["estado"] if a["estado"] in COLOR_ESTADO else "inactivo"
            mostrar = self.cfg("cfg_ojo", "1") == "1" and not self._tapado_por_juego(est)
            if mostrar != self.ojo_visible:
                (self.ojo.deiconify if mostrar else self.ojo.withdraw)()
                self.ojo_visible = mostrar
            if mostrar:
                espera = 40 if est != "inactivo" or self.vuelo else 70
                try:
                    import rendimiento
                    if rendimiento.en_juego():
                        espera = 120            # jugando: menos cuadros por segundo (menos tirones)
                except Exception:
                    pass
                self._paso_vuelo()
                self._pasear()
                self._dibujar(est)
            self._cuadro_fijo()
            self._bajar_globo()
            self._guardar_zonas()
            if self.panel and est != self.ultimo_estado:
                self._estado_panel(est, a.get("texto", ""))
            self.ultimo_estado = est
        except Exception as e:
            print(f"[escritorio] {e}")
        self.raiz.after(espera, self._tic)

    def _cuadro_fijo(self):
        """Cuadro siempre desplegado (🛡): se esconde solo con un juego en pantalla completa en su monitor."""
        if self.cfg("cfg_cuadro_modo", "globo") != "fijo" or self.cfg("cfg_ojo", "1") != "1":
            return
        juego = self._juego_en_su_monitor()
        if juego and self.panel:
            self._cerrar_panel(a_mano=False)
            self.cerrado_por_juego = True
        elif not juego and not self.panel and not self.cerrado_a_mano:
            self._abrir_panel(self.completo, foco=False)
            self.cerrado_por_juego = False

    def _guardar_zonas(self):
        z = []
        try:
            if self.ojo_visible:
                x, y = self.ojo.winfo_x(), self.ojo.winfo_y()
                z.append((x, y, x + TAM, y + TAM))
            if self.panel:
                x, y = self.panel.winfo_x(), self.panel.winfo_y()
                z.append((x, y, x + self.panel.winfo_width(), y + self.panel.winfo_height()))
        except Exception:
            pass
        _zonas[:] = z

    def _bajar_globo(self):
        """El globo se baja solo cuando terminaste de leer (más rato si la respuesta es larga)."""
        if not (self.panel and self.es_globo):
            return
        ahora = time.time()
        escribiendo = bool(self.entrada.get().strip()) or self.raiz.focus_get() == self.entrada
        if self.animando or self.cola_lineas or escribiendo or self.pidiendo:
            self.cerrar_en = None
            return
        if self.sobre_panel:
            self.cerrar_en = ahora + 3
            return
        if self.cerrar_en is None:
            self.cerrar_en = ahora + min(25, 5 + self.largo_ultimo * 0.05)
        elif ahora >= self.cerrar_en:
            self._cerrar_panel(a_mano=False)

    def _juego_en_su_monitor(self) -> bool:
        if sys.platform != "win32" or time.time() - getattr(self, "_juego_t", 0) < 1.5:
            return getattr(self, "_juego_v", False)
        self._juego_t = time.time()
        try:
            import ctypes
            from voz import app_en_pantalla_completa
            v = False
            if app_en_pantalla_completa():
                u = ctypes.windll.user32
                v = u.MonitorFromWindow(u.GetForegroundWindow(), 2) == u.MonitorFromWindow(self.ojo.winfo_id(), 2)
        except Exception:
            v = False
        self._juego_v = v
        return v

    def _tapado_por_juego(self, est: str) -> bool:
        """Jugando, el ojo se esconde mientras no hace nada (dibujarlo todo el rato le quita FPS al juego)."""
        if est != "inactivo":
            return False
        try:
            import rendimiento
            if rendimiento.en_juego():
                return True
        except Exception:
            pass
        return self._juego_en_su_monitor()

    def _dibujar(self, est: str):
        color = COLOR_ESTADO[est]
        ahora = time.time()
        # mirar al mouse (suave)
        mx, my = self.raiz.winfo_pointerxy()
        cx, cy = self.ojo.winfo_x() + TAM / 2, self.ojo.winfo_y() + TAM / 2
        vx, vy = mx - cx, my - cy
        dist = math.hypot(vx, vy) or 1
        fuerza = min(1.0, dist / 300)
        objetivo = (vx / dist * fuerza, vy / dist * fuerza)
        # De vez en cuando se distrae y mira a otro lado (no solo sigue tu mouse)
        if ahora >= self.prox_curiosa and est in ("inactivo", "escuchando", "hablando"):
            ang = random.uniform(0, 2 * math.pi)
            lejos = random.uniform(0.6, 1.0)
            self.mira_otro = (ahora + random.uniform(0.7, 2.2), (math.cos(ang) * lejos, math.sin(ang) * lejos))
            self.prox_curiosa = ahora + random.uniform(4, 11)
            if random.random() < 0.35:                         # a veces mira dos cosas seguidas
                self.prox_curiosa = self.mira_otro[0] + 0.3
        if ahora < self.mira_otro[0] and est != "pensando":
            objetivo = self.mira_otro[1]
        if est == "pensando":                       # pensando: mira hacia arriba de lado
            objetivo = (0.5 * math.sin(ahora * 1.3), -0.7)
        self.mirada[0] += (objetivo[0] - self.mirada[0]) * 0.25
        self.mirada[1] += (objetivo[1] - self.mirada[1]) * 0.25
        # parpadeo cada 3-7 s
        if ahora >= self.prox_parpadeo and not self.parpadeando:
            self.parpadeando = ahora
        if self.parpadeando:
            t = (ahora - self.parpadeando) / 0.22
            self.parpado = max(0.0, 1 - abs(2 * t - 1)) if t < 1 else 0.0
            if t >= 1:
                self.parpadeando = 0.0
                self.prox_parpadeo = ahora + random.uniform(3, 7)
        pulso = 0.0
        if est == "hablando":
            pulso = 0.5 + 0.5 * math.sin(ahora * 14)
        elif est in ("escuchando", "pensando", "mirando", "entendiendo"):
            pulso = 0.5 + 0.5 * math.sin(ahora * 5)
        rayos = est == "hablando" and random.random() < 0.18
        img = dibujar_ojo(color, self.mirada[0], self.mirada[1], self.parpado, pulso, rayos)
        # glitch de vez en cuando (más seguido cuando habla)
        if ahora >= self.prox_glitch:
            self.glitch_hasta = ahora + random.uniform(0.15, 0.45)
            self.prox_glitch = ahora + (random.uniform(3, 8) if est == "hablando" else random.uniform(7, 18))
        if ahora < self.glitch_hasta and random.random() < 0.85:
            try:
                img = glitchear(img, 1.4 if est == "hablando" else 1.0)
            except Exception:
                pass
        self.foto = self.ImageTk.PhotoImage(img)
        self.lienzo.configure(image=self.foto)

    # ---------- pedidos de otros hilos ----------

    def _atender_pedidos(self):
        while True:
            try:
                accion = _pedidos.get_nowait()
            except queue.Empty:
                return
            if accion == "abrir":
                self._abrir_panel(False)
            elif accion == "completa":
                self._abrir_panel(True)
            elif accion == "cerrar":
                self._cerrar_panel()
            elif accion == "alternar":
                self._alternar_panel()
            elif accion == "identificar":
                self._identificar()
            elif accion == "reubicar":
                self.panel_pos = None
                self._ubicar_ojo(forzar=True)
            elif accion == "venir":
                self._venir()

    def _identificar(self):
        """Muestra un número gigante en cada monitor por 3 segundos."""
        tk = self.tk
        for m in monitores():
            v = tk.Toplevel(self.raiz)
            v.overrideredirect(True)
            v.attributes("-topmost", True)
            v.configure(bg=FONDO, highlightbackground=VERDE, highlightthickness=3)
            w, h = 260, 200
            v.geometry(f"{w}x{h}+{m['izq'] + (m['ancho'] - w) // 2}+{m['arriba'] + (m['alto'] - h) // 2}")
            tk.Label(v, text=str(m["numero"]), fg=VERDE, bg=FONDO, font=("Consolas", 90, "bold")).pack(expand=True)
            tk.Label(v, text="principal" if m["principal"] else "", fg="#9091b8", bg=FONDO, font=("Consolas", 10)).pack()
            v.after(3000, v.destroy)

    # ---------- cuadro tipo terminal ----------

    def _alternar_panel(self):
        if self.panel and self.es_globo:
            self._abrir_panel(False)          # clic durante un globo: abre el cuadro completo
        elif self.panel:
            self._cerrar_panel()
        else:
            self._abrir_panel(False)

    def _cerrar_panel(self, a_mano: bool = True):
        if a_mano:
            self.cerrado_a_mano = True
        if self.panel:
            self.panel.destroy()
            self.panel = None
        self.es_globo = False
        self.cerrar_en = None
        self.sobre_panel = False

    def _abrir_panel(self, completo: bool, foco: bool = True, globo: bool = False):
        tk = self.tk
        if foco:
            self.cerrado_a_mano = False
        if self.panel and self.completo == completo and (self.es_globo == globo or globo):
            self.panel.lift()
            if foco:
                self.entrada.focus_force()
            return
        self._cerrar_panel(a_mano=False)
        self.completo = completo
        self.es_globo = globo
        p = tk.Toplevel(self.raiz)
        p.overrideredirect(True)
        p.attributes("-topmost", True)
        p.attributes("-alpha", 0.97)
        p.configure(bg=BORDE)
        self.panel = p
        cuerpo = tk.Frame(p, bg=FONDO)
        cuerpo.pack(fill="both", expand=True, padx=1, pady=1)

        cabeza = tk.Frame(cuerpo, bg=FONDO)
        cabeza.pack(fill="x", padx=10, pady=(8, 4))
        tk.Label(cabeza, text="> capri", fg=VERDE, bg=FONDO, font=("Consolas", 11, "bold")).pack(side="left")
        for txt, cmd in (("✕", self._cerrar_panel), ("⤢" if not completo else "⤡", lambda: self._abrir_panel(not completo)),
                         ("🌐", lambda: _contexto["abrir_web"]())):
            b = tk.Label(cabeza, text=txt, fg="#9091b8", bg=FONDO, font=("Segoe UI Symbol", 11), cursor="hand2")
            b.pack(side="right", padx=4)
            b.bind("<Button-1>", lambda _e, c=cmd: c())
        for w in (cabeza,):
            w.bind("<ButtonPress-1>", self._panel_presionar)
            w.bind("<B1-Motion>", self._panel_mover)
            w.bind("<ButtonRelease-1>", self._panel_soltar)
        p.bind("<Enter>", lambda _e: setattr(self, "sobre_panel", True))
        p.bind("<Leave>", lambda _e: setattr(self, "sobre_panel", False))

        self.log = tk.Text(cuerpo, bg=FONDO_LOG, fg="#d8e6ff", insertbackground=VERDE, bd=0, wrap="word",
                           font=FUENTE, padx=10, pady=8, highlightthickness=1, highlightbackground="#1b2440",
                           height=8)
        self.log.pack(fill="both", expand=True, padx=10)
        self.log.tag_configure("tu", foreground="#8fb3ff")
        self.log.tag_configure("capri", foreground=VERDE)
        self.log.tag_configure("texto", foreground="#d8e6ff")
        self.log.tag_configure("sistema", foreground="#9091b8")
        self.log.tag_configure("glitch", foreground="#ff2e4d")
        self.log.tag_configure("cursor", foreground=VERDE)
        self.log.tag_configure("destello", foreground="#ffffff")
        self.log.configure(state="disabled")
        self.cola_lineas = []          # lo que falta mostrar (una animación a la vez)
        self.animando = False
        self.alto_texto = 0

        fila = tk.Frame(cuerpo, bg=FONDO)
        fila.pack(fill="x", padx=10, pady=8)
        tk.Label(fila, text=">", fg=VERDE, bg=FONDO, font=("Consolas", 11, "bold")).pack(side="left")
        self.entrada = tk.Entry(fila, bg="#0b0b1a", fg="#eef1ff", insertbackground=VERDE, bd=0, font=FUENTE,
                                highlightthickness=1, highlightbackground=BORDE, highlightcolor=VERDE)
        self.entrada.pack(side="left", fill="x", expand=True, padx=6, ipady=5)
        self.entrada.bind("<Return>", lambda _e: self._enviar())
        self.entrada.bind("<Escape>", lambda _e: self._cerrar_panel())
        self.entrada.bind("<Key>", lambda _e: setattr(self, "cerrar_en", None))
        mic = tk.Label(fila, text="🎤", fg=BORDE, bg=FONDO, font=("Segoe UI Emoji", 12), cursor="hand2")
        mic.pack(side="left", padx=(2, 0))
        mic.bind("<Button-1>", lambda _e: self._escuchar())

        self.barra = tk.Label(cuerpo, text="", fg="#9091b8", bg="#0a0820", font=("Consolas", 9), anchor="w", padx=10,
                              justify="left")
        self.barra.pack(fill="x", side="bottom")

        self._ubicar_panel()
        self._estado_panel(self.ultimo_estado or "inactivo", "")
        if not globo:
            self.cargar_todo = True           # cuadro completo: los últimos mensajes
            self._pedir_historial()
        if foco:
            self.entrada.focus_force()

    def _tamano_panel(self, m: dict) -> tuple[int, int]:
        """El cuadro crece con el texto (hasta un máximo) en vez de quedarse corto."""
        izq, arriba, der, abajo = m["trabajo"]
        w = 760 if self.completo else 470
        maximo = int((abajo - arriba) * (0.85 if self.completo else 0.6))
        minimo = 420 if self.completo else 190
        try:
            if not hasattr(self, "_alto_linea"):
                self._alto_linea = self.tk.font.Font(font=FUENTE).metrics("linespace")
            linea = self._alto_linea
        except Exception:
            linea = 16
        cuerpo = 40 + 52 + 26 + 24                    # cabeza + fila de escribir + barra + márgenes
        h = cuerpo + max(3, self.alto_texto) * linea + 18
        return w, max(minimo, min(maximo, h))

    def _ajustar_alto(self):
        """Cuenta cuántas líneas ocupa el texto y, si cambió, agranda o achica el cuadro."""
        if not self.panel:
            return
        try:
            self.log.update_idletasks()
            n = self.log.count("1.0", "end", "displaylines")
            n = n[0] if isinstance(n, tuple) else int(n or 0)
        except Exception:
            return
        if abs(n - self.alto_texto) >= 1:
            self.alto_texto = n
            self._ubicar_panel()

    def _ubicar_panel(self):
        if not self.panel:
            return
        if self.panel_pos:
            m = monitor_en(self.panel_pos[0] + 50, self.panel_pos[1] - 10)
        elif self.ojo_visible:
            m = monitor_en(self.ojo.winfo_x() + TAM / 2, self.ojo.winfo_y() + TAM / 2)
        else:
            m = monitor_elegido(self.cfg("cfg_monitor_vive", "principal"))
        w, h = self._tamano_panel(m)
        izq, arriba, der, abajo = m["trabajo"]
        if self.panel_pos:                      # lo moviste tú: crece hacia arriba desde donde lo dejaste
            x, y = self.panel_pos[0], self.panel_pos[1] - h
        elif self.ojo_visible:
            ox, oy = self.ojo.winfo_x(), self.ojo.winfo_y()
            x = ox - w + 18 if ox - w + 18 >= izq else ox + TAM - 18
            y = oy + TAM // 2 - h
        else:
            x, y = der - w - 24, abajo - h - 24
        x = min(max(izq + 8, x), der - w - 8)
        y = min(max(arriba + 8, y), abajo - h - 8)
        self.panel.geometry(f"{w}x{h}+{int(x)}+{int(y)}")

    def _panel_presionar(self, ev):
        self._p_arr = (ev.x_root, ev.y_root, self.panel.winfo_x(), self.panel.winfo_y())

    def _panel_mover(self, ev):
        x0, y0, wx, wy = self._p_arr
        self.panel.geometry(f"+{wx + ev.x_root - x0}+{wy + ev.y_root - y0}")

    def _panel_soltar(self, _ev):
        if self.panel:
            self.panel_pos = (self.panel.winfo_x(), self.panel.winfo_y() + self.panel.winfo_height())

    def _estado_panel(self, est: str, texto: str):
        if not self.panel:
            return
        voz = {"nitida": "NÍTIDA", "ligera": "LIGERA", "xtts": "EMOCIÓN", "auto": "AUTO"}.get(self.cfg("cfg_motor", "nitida"), "?")
        if self.cfg("cfg_voz", "1") != "1":
            voz = "MUDA"
        vol = self.cfg("cfg_volumen", "80")
        ayuda = "  ·  Ctrl+clic en el ojo = te escucho" if est == "inactivo" and self.completo else ""
        self.barra.configure(text=f"● {texto or TEXTO_ESTADO.get(est, est)} │ VOZ {voz} │ VOL {vol}%{ayuda}",
                             fg=COLOR_ESTADO.get(est, "#9091b8"),
                             wraplength=(760 if self.completo else 470) - 24)

    def _linea(self, quien: str, texto: str, animar: bool = False):
        """Agrega una línea al cuadro. Las de Capri nuevas aparecen letra por letra, con glitch."""
        if not self.panel:
            return
        self.cola_lineas.append((quien, texto, animar))
        if not self.animando:
            self._siguiente_linea()

    def _siguiente_linea(self):
        if not self.panel:
            self.cola_lineas.clear()
            self.animando = False
            return
        if not self.cola_lineas:
            self.animando = False
            self._ajustar_alto()
            return
        quien, texto, animar = self.cola_lineas.pop(0)
        log = self.log
        log.configure(state="normal")
        if quien == "sistema":
            log.insert("end", f"· {texto}\n", "sistema")
        else:
            log.insert("end", "> tú: " if quien == "user" else "> capri: ", "tu" if quien == "user" else "capri")
            if not animar:
                log.insert("end", texto + "\n\n", "texto")
        log.configure(state="disabled")
        if quien != "sistema" and animar:
            log.mark_set("anim", "end-1c")
            log.mark_gravity("anim", "left")
            self.animando = True
            self._anim = {"texto": texto, "i": 0, "pasos": 0}
            self.largo_ultimo = len(texto)
            self._paso_animacion()
            return
        log.see("end")
        self._siguiente_linea()

    def _paso_animacion(self):
        if not self.panel:
            self.animando = False
            return
        a, log = self._anim, self.log
        texto = a["texto"]
        a["i"] = min(len(texto), a["i"] + (3 if len(texto) > 220 else 2))
        a["pasos"] += 1
        fin = a["i"] >= len(texto)
        log.configure(state="normal")
        log.delete("anim", "end-1c")
        log.insert("anim", texto[:a["i"]], "texto")
        if not fin:
            ruido = "".join(random.choice(GLITCH) for _ in range(min(3, len(texto) - a["i"])))
            log.insert("end-1c", ruido, "glitch")
            log.insert("end-1c", "█" if a["pasos"] % 6 < 3 else " ", "cursor")
        else:
            log.insert("end-1c", "\n\n")
            log.tag_add("destello", "anim", "end-1c")      # un destello blanco al terminar
            self.raiz.after(90, lambda: self.panel and self.log.tag_remove("destello", "1.0", "end"))
        log.configure(state="disabled")
        log.see("end")
        if a["pasos"] % 8 == 0 or fin:
            self._ajustar_alto()
        if fin:
            self.raiz.after(60, self._siguiente_linea)
        else:
            self.raiz.after(16, self._paso_animacion)

    # ---------- hablar con el servidor (en hilos, para no congelar el ojo) ----------

    def _enviar(self):
        texto = self.entrada.get().strip()
        if not texto:
            return
        self.entrada.delete(0, "end")
        self._linea("user", texto)
        self.eco = texto                # para no mostrarlo dos veces cuando llegue del servidor

        def trabajo():
            try:
                r = httpx.post(f"{self.base}/chat", headers=self.cab, json={"mensaje": texto, "dispositivo": "pc"},
                               timeout=240)
                datos = r.json()
                self.resultados.put(("respuesta", datos.get("respuesta") or datos.get("detail") or "..."))
            except Exception as e:
                self.resultados.put(("error", f"No pude hablar con mi cerebro: {e}"))
        threading.Thread(target=trabajo, daemon=True).start()

    def _pedir_historial(self):
        self.pidiendo = True

        def trabajo():
            try:
                r = httpx.get(f"{self.base}/historial", headers=self.cab, params={"limite": 30}, timeout=10)
                self.resultados.put(("historial", r.json()))
            except Exception:
                self.resultados.put(("historial", []))
        threading.Thread(target=trabajo, daemon=True).start()

    def _atender(self):
        """Resultados de los hilos + revisar si hay mensajes nuevos (por voz o desde el celular)."""
        try:
            while True:
                tipo, dato = self.resultados.get_nowait()
                if tipo == "historial":
                    self.pidiendo = False
                if tipo == "historial" and self.panel:
                    if self.cargar_todo or self.ultimo_id is None:
                        self.cargar_todo = False
                        # al abrir: los últimos mensajes de golpe (sin animación)
                        for m in dato[-6:]:
                            self._linea(m["rol"], m["contenido"])
                    else:
                        # mensajes nuevos: los de Capri aparecen letra por letra
                        for m in dato:
                            if m["id"] <= self.ultimo_id:
                                continue
                            if m["rol"] == "user" and m["contenido"].strip() == getattr(self, "eco", None):
                                self.eco = None
                                continue
                            self._linea(m["rol"], m["contenido"], animar=m["rol"] == "assistant")
                if tipo == "historial" and dato:
                    self.ultimo_id = max(self.ultimo_id or 0, max(m["id"] for m in dato))
                elif tipo == "respuesta":
                    self._pedir_historial()
                elif tipo == "error":
                    self._linea("sistema", dato)
                elif tipo == "ultimo":
                    if self.ultimo_id is None:
                        self.ultimo_id = dato             # al arrancar: no mostrar lo viejo
                    elif dato > self.ultimo_id and not self.pidiendo:
                        if not self.panel and self.cfg("cfg_cuadro_modo", "globo") == "globo" \
                                and self.cfg("cfg_ojo", "1") == "1" and not self._juego_en_su_monitor():
                            self._abrir_panel(False, foco=False, globo=True)   # aparece el globo
                        if self.panel:
                            self._pedir_historial()
                        else:
                            self.ultimo_id = dato
        except queue.Empty:
            pass
        def revisar():
            try:
                r = httpx.get(f"{self.base}/actividad", headers=self.cab, timeout=5)
                self.resultados.put(("ultimo", r.json().get("ultimo_mensaje", 0)))
            except Exception:
                pass
        threading.Thread(target=revisar, daemon=True).start()
        self.raiz.after(1000, self._atender)

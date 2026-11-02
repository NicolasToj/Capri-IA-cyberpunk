"""
Indicador flotante (sin sonido): una pastillita abajo a la derecha de la pantalla que
dice si Capri te está escuchando, pensando o hablando. Se oculta cuando no hace nada.
No roba el foco ni aparece en la barra de tareas. Se usa cuando el ojo flotante está apagado.
"""
import random
import sys

import actividad

COLORES = {             # (punto, texto)
    "escuchando": ("#ff2e4d", "Te escucho..."),
    "entendiendo": ("#ffb020", "Entendiendo..."),
    "mirando": ("#ffffff", "Mirando..."),
    "pensando": ("#1f6fe8", "Pensando..."),
    "hablando": ("#00ff6b", "Hablando..."),
}
FONDO = "#080416"
TRANSPARENTE = "#010203"


def _mezclar(color, fondo=FONDO, cuanto=0.35):
    """Mezcla un color con el fondo (para el brillo del rayo)."""
    a = [int(color[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(fondo[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x * cuanto + y * (1 - cuanto)):02x}" for x, y in zip(a, b))


def _rayo(x=21, arriba=5, abajo=35, tramos=6, ancho=6):
    """Puntos de un rayo en zigzag que cambia en cada cuadro."""
    pts = [x + random.uniform(-2, 2), arriba]
    paso = (abajo - arriba) / tramos
    for i in range(1, tramos):
        pts += [x + random.uniform(-ancho, ancho), arriba + paso * i + random.uniform(-1.5, 1.5)]
    pts += [x + random.uniform(-2, 2), abajo]
    return pts


def _rama(pts):
    """A veces sale una chispa hacia un lado desde un punto del rayo."""
    i = random.randrange(1, len(pts) // 2 - 1) * 2
    x, y = pts[i], pts[i + 1]
    lado = random.choice((-1, 1))
    return [x, y, x + lado * random.uniform(5, 9), y + random.uniform(2, 6),
            x + lado * random.uniform(8, 13), y + random.uniform(5, 10)]


def _area_trabajo():
    """Rectángulo de la pantalla principal sin la barra de tareas."""
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes
            rect = wintypes.RECT()
            ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0)
            return rect.left, rect.top, rect.right, rect.bottom
        except Exception:
            pass
    return None


def crear(tk, padre, esta_activado=lambda: True, area=None):
    """Crea la pastillita como ventana hija de la ventana principal de Tk (la maneja escritorio.py).
    area() -> (izq, arriba, der, abajo) del monitor donde vive Capri."""
    raiz = tk.Toplevel(padre)
    raiz.withdraw()
    raiz.overrideredirect(True)
    raiz.attributes("-topmost", True)
    raiz.attributes("-alpha", 0.94)
    if sys.platform == "win32":
        raiz.attributes("-toolwindow", True)
        raiz.attributes("-transparentcolor", TRANSPARENTE)
    raiz.configure(bg=TRANSPARENTE)

    lienzo = tk.Canvas(raiz, width=190, height=40, bg=TRANSPARENTE, highlightthickness=0)
    lienzo.pack()
    pastilla = lienzo.create_rectangle(2, 2, 188, 38, fill=FONDO, outline="#00ff6b", width=1)
    # rayo: brillo ancho y tenue + núcleo delgado + chispa ocasional
    brillo = lienzo.create_line(0, 0, 0, 0, fill=FONDO, width=6, capstyle="round", joinstyle="round")
    nucleo = lienzo.create_line(0, 0, 0, 0, fill="#ff2e4d", width=2, capstyle="round", joinstyle="round")
    centro = lienzo.create_line(0, 0, 0, 0, fill="#ffffff", width=1)
    chispa = lienzo.create_line(0, 0, 0, 0, fill="#ff2e4d", width=1, state="hidden")
    texto = lienzo.create_text(40, 20, text="", fill="#eef1ff", anchor="w", font=("Segoe UI", 10, "bold"))
    estado = {"visible": False, "ultimo": ""}

    def ubicar():
        zona = (area() if area else None) or _area_trabajo()
        if zona:
            x, y = zona[2] - 190 - 16, zona[3] - 40 - 16
        else:
            x, y = raiz.winfo_screenwidth() - 206, raiz.winfo_screenheight() - 110
        raiz.geometry(f"190x40+{x}+{y}")

    def tic():
        try:
            a = actividad.leer()
            activo = a["estado"] in COLORES and esta_activado()
            if activo:
                color, defecto = COLORES[a["estado"]]
                if a["estado"] != estado["ultimo"]:
                    lienzo.itemconfigure(texto, text=a.get("texto") or defecto)
                    estado["ultimo"] = a["estado"]
                # el rayo cambia de forma en cada cuadro y a veces parpadea, como electricidad
                pts = _rayo()
                apagon = random.random() < 0.08
                for item in (brillo, nucleo, centro):
                    lienzo.coords(item, *pts)
                    lienzo.itemconfigure(item, state="hidden" if apagon else "normal")
                lienzo.itemconfigure(brillo, fill=_mezclar(color, cuanto=random.uniform(0.25, 0.5)))
                lienzo.itemconfigure(nucleo, fill=color)
                lienzo.itemconfigure(centro, fill=_mezclar("#ffffff", color, 0.6))
                if not apagon and random.random() < 0.35:
                    lienzo.coords(chispa, *_rama(pts))
                    lienzo.itemconfigure(chispa, state="normal", fill=color)
                else:
                    lienzo.itemconfigure(chispa, state="hidden")
                # el borde chisporrotea con el color del estado
                lienzo.itemconfigure(pastilla, outline=color if random.random() < 0.85 else _mezclar(color, cuanto=0.4))
                if not estado["visible"]:
                    ubicar()
                    raiz.deiconify()
                    raiz.attributes("-topmost", True)
                    estado["visible"] = True
            elif estado["visible"]:
                raiz.withdraw()
                estado["visible"] = False
                estado["ultimo"] = ""
        except Exception as e:
            print(f"[indicador] {e}")
        raiz.after(60 if estado["visible"] else 250, tic)   # escondido: revisa menos seguido

    tic()
    return raiz

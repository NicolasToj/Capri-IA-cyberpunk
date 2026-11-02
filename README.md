<p align="center">
  <img src="docs/banner.png" alt="Capri" width="100%">
</p>

<p align="center">
  <img src="https://img.shields.io/badge/versión-0.38-00ff6b?style=flat-square&labelColor=080416" alt="versión">
  <img src="https://img.shields.io/badge/Windows-10%20%7C%2011-5ac8ff?style=flat-square&labelColor=080416&logo=windows" alt="Windows">
  <img src="https://img.shields.io/badge/Python-3.12-ff2e4d?style=flat-square&labelColor=080416&logo=python&logoColor=white" alt="Python">
  <img src="https://img.shields.io/badge/cerebro-Ollama-00ff6b?style=flat-square&labelColor=080416" alt="Ollama">
  <img src="https://img.shields.io/badge/licencia-MIT-ff2e4d?style=flat-square&labelColor=080416" alt="MIT">
  <img src="https://img.shields.io/badge/costo-gratis-5ac8ff?style=flat-square&labelColor=080416" alt="gratis">
</p>

<p align="center">
  <a href="#-qué-puede-hacer">Qué hace</a> ·
  <a href="#-instalación">Instalación</a> ·
  <a href="docs/COMANDOS.md">Comandos</a> ·
  <a href="docs/MANUAL.md">Manual</a> ·
  <a href="docs/CAMBIOS.md">Versiones</a> ·
  <a href="docs/LICENCIAS.md">Licencias</a>
</p>

<p align="center">
  <b>Capri</b> es una compañera de escritorio con IA que vive en tu PC: te escucha, te habla con su propia voz,<br>
  mira tus pantallas, abre y toca cosas por ti, recuerda lo que le cuentas y te molesta un poquito en el proceso.<br>
  El cerebro corre en tu propia tarjeta gráfica con <a href="https://ollama.com">Ollama</a>: tus conversaciones y tu memoria no salen de tu PC.<br><br>
  <b>Empieza vacía.</b> No sabe nada de ti: te pregunta tu nombre y aprende de lo que le cuentas.
</p>

---

<img src="docs/ojo.gif" align="right" width="150" alt="El ojo de Capri">

## ✨ Qué puede hacer

**🗣️ Voz y oídos**
- La llamas diciendo **"Capri, …"** (sin tocar nada) o manteniendo **F9**.
- Te contesta con voz y acento propio, mientras todavía está pensando (no espera a terminar la respuesta).
- Le dices "Capri" mientras habla y se calla para escucharte.
- Solo responde cuando le hablas **a ella**, no cuando hablas de ella con otra persona.

**👁️ Ojos**
- Mira cualquiera de tus monitores y comenta lo que ve. A veces mira sola y opina.
- Vive en tu escritorio como un **ojo flotante** que sigue tu mouse, parpadea, se distrae, tiene *glitches*… y vuela entre pantallas.

**🖱️ Manos**
- **"Abre League / Palworld / mi tarea de estadística"**: encuentra programas, juegos (Steam, Epic, Riot) y archivos de tu PC aunque Whisper escuche mal el nombre.
- **"Entra a Actividad"**, **"dale play al video de…"**: lee la pantalla (OCR), piensa qué quisiste decir y hace clic.
- Atajos: pestañas, scroll, copiar/pegar, música, volumen…
- Antes de algo delicado (borrar, pagar, enviar) **te pregunta**.

**🧠 Memoria y personalidad**
- Recuerda lo que le cuentas (búsqueda semántica con embeddings) y lo usa para molestarte con cariño.
- Escribe su propio **diario** y sabe qué versión de sí misma es.
- Personalidad editable en `capri/personalidad.json`.

**🎮 League of Legends** (con las APIs oficiales locales de Riot, sin mouse)
- En el cliente: *"dale play"*, *"crea una sala de ARAM"*, *"pon mid y support"*, *"busca partida"*, *"acepta"*, *"banea a Yasuo"*, *"elige a Veigar y lockea"*.
- En partida: reacciona en vivo a tus kills, muertes, multikills, dragones, Barón y robos. Le puedes preguntar *"¿quién va con más kills?"* o *"¿a qué minuto salió el Barón?"*.
- Después de cada partida **inventa frases nuevas** con lo que pasó y aprende cuáles te hacen reír.

**💬 Discord** (bot propio)
- Entra a tu llamada, **sabe quién dice qué** y habla dentro del canal.
- Tus amigos pueden hablarle diciendo "Capri, …", o escribir `!capri …` en el chat. No pueden controlar tu PC.

**📱 Celular**
- Chat web instalable como app (PWA), a través de [Tailscale](https://tailscale.com) (túnel cifrado, sin abrir puertos).

**⚡ Rendimiento**
- **Modo juego**: con un juego en pantalla completa usa un cerebro más chico, no mira sola, quita el filtro de voz que usa la GPU y esconde el ojo cuando no hace nada.

---

## 🧩 Cómo está armada

```mermaid
flowchart LR
    MIC["🎙️ Micrófono / F9"] --> OIDOS["oidos.py<br/>faster-whisper"]
    DISCORD["💬 Bot de Discord<br/>discord.js"] --> SERVIDOR
    WEB["🌐 Chat web / celular"] --> SERVIDOR
    OIDOS --> SERVIDOR["servidor.py<br/>FastAPI"]
    SERVIDOR --> NUCLEO["nucleo.py<br/>personalidad + memoria"]
    NUCLEO <--> OLLAMA[("🧠 Ollama<br/>qwen2.5")]
    NUCLEO <--> DB[("SQLite<br/>recuerdos + diario")]
    SERVIDOR --> MANOS["manos / navegar / agente<br/>abrir, OCR, clics"]
    SERVIDOR --> OJOS["ojos.py<br/>visión qwen2.5-vl"]
    SERVIDOR --> LOL["lol.py + partida.py<br/>APIs locales de Riot"]
    SERVIDOR --> VOZ["voz.py<br/>XTTS · Kokoro+RVC · edge-tts"]
    VOZ --> PARLANTES["🔊 Parlantes / llamada"]
    SERVIDOR --> OJO["escritorio.py<br/>ojo flotante (Tk)"]
```

### 📁 Estructura

```
📦 capri-ia-cyberpunk
├── 📄 README.md          ← estás aquí
├── 📄 LICENSE
├── 📁 docs/              ← comandos, manual, versiones, licencias
└── 📁 capri/             ← la app completa (esto es lo que se instala)
    ├── ▶️ instalar.bat · Capri.vbs · iniciar.bat · apagar.bat
    ├── 🧠 nucleo.py · servidor.py · comandos.py
    ├── 🗣️ voz.py · acento.py · oidos.py
    ├── 👁️ ojos.py · escritorio.py
    ├── 🖱️ manos.py · navegar.py · agente.py
    ├── 🎮 lol.py · partida.py
    ├── 💬 discordia.py · discord_bot/
    ├── ⚙️ rendimiento.py · diagnostico.py · control.py
    ├── 🎨 personalidad.json · sobre_mi.md · web/
    └── 🔊 voz/            ← tus voces (opcional)
```

| Archivo (en `capri/`) | Qué hace |
|---|---|
| `capri.pyw` | Arranca todo: servidor, voz, oídos, ojo e icono en la bandeja |
| `servidor.py` | API local (FastAPI): decide si es orden, clic, LoL, Discord o charla |
| `nucleo.py` | Personalidad, memoria (SQLite + embeddings), diario y llamadas a Ollama |
| `voz.py` · `acento.py` | Tres motores de voz, acento, efecto holograma, se calla al instante |
| `oidos.py` | Whisper, detección de su nombre, interrupciones, cola de órdenes |
| `ojos.py` | Capturas de pantalla + modelo de visión |
| `manos.py` · `navegar.py` · `agente.py` | Abrir cosas, leer la pantalla (OCR) y hacer clics pensando |
| `lol.py` · `partida.py` | Cliente de League (LCU) y partida en vivo (Live Client Data) |
| `discordia.py` · `discord_bot/` | El bot de Discord (Node.js) y su conexión con Capri |
| `escritorio.py` | El ojo y el cuadro de chat del escritorio |
| `rendimiento.py` | Modo juego, prioridad baja, limpieza del sistema |
| `web/` | Chat web (también para el celular) |

---

## 🚀 Instalación

> Recomendado: Windows 10/11, GPU NVIDIA con 8 GB de VRAM y 16 GB de RAM o más.

1. Instala **[Python 3.12](https://www.python.org/downloads/)** (marca *"Add python.exe to PATH"*) y **[Ollama](https://ollama.com/download)**.
2. Descarga este repositorio (**Code → Download ZIP**) y descomprímelo, por ejemplo en `C:\Capri`.
3. Entra a la carpeta **`capri`** y abre **`instalar.bat`**: crea el entorno, instala lo necesario y descarga los modelos de Ollama (unos 10 GB).
4. *(Opcional)* Voz con emoción: **`instalar_voz.bat`**. Voz ligera: **`instalar_voz_ligera.bat`**.
5. Abre **`Capri.vbs`**. Aparece su ojo y un icono junto al reloj.
6. *(Opcional)* Copia `capri/.env.example` como `capri/.env` para cambiar el micrófono, la tecla, los modelos, etc.

### Su voz
Este repositorio **no incluye** muestras de voz ni modelos de voz entrenados (`capri/voz/muestras/*.wav`, `capri/voz/rvc/*.pth`).
Sin ellos usa la **voz nítida** (edge-tts) y funciona igual. Para darle una voz propia, mira la sección de voces del [manual](docs/MANUAL.md).
Usa solo voces que tengas derecho a usar.

### Discord (opcional)
Crea un bot en el [portal de desarrolladores de Discord](https://discord.com/developers/applications), instala [Node.js](https://nodejs.org) y pega el token en el chat de Capri → 🛡 → *Discord*. Paso a paso en el [manual](docs/MANUAL.md#-bot-de-discord).

---

## 🔒 Privacidad

- Tu memoria, el historial y la configuración viven en `datos/` (está en `.gitignore`, **nunca** se sube).
- El cerebro, la visión y los oídos corren en tu PC.
- La única excepción es la **voz nítida**: el *texto* de lo que dice Capri va a Microsoft (edge-tts) para convertirlo en audio. Si no quieres eso: *"Capri, usa la voz privada"*.
- Las APIs de League son las **oficiales locales** de Riot (solo tu PC, de solo lectura en partida).

---

## 📚 Documentación

| | |
|---|---|
| ⌨️ **[Comandos](docs/COMANDOS.md)** | Todo lo que le puedes decir |
| 📖 **[Manual](docs/MANUAL.md)** | Uso diario, memoria, voces, Discord, League, personalizarla y problemas comunes |
| 📜 **[Versiones](docs/CAMBIOS.md)** | Las 38 versiones y qué trajo cada una (contadas por ella) |
| ⚖️ **[Licencias](docs/LICENCIAS.md)** | Licencia del código, de los modelos de IA y de las librerías |

---

## 🎨 Personalizarla

- **`capri/personalidad.json`**: su forma de ser y ejemplos de cómo habla. Donde dice `{usuario}` va tu nombre.
- **`capri/.env`** (copia `capri/.env.example`): micrófono, tecla, modelos, zona horaria…
- **`capri/web/index.html`**: el chat y sus colores.

---

## ⚠️ Aviso

Proyecto hecho por diversión, con estética cyberpunk. No está afiliado ni respaldado por Riot Games, Discord, Microsoft ni ningún estudio de videojuegos.
*League of Legends* es marca de Riot Games, Inc.

El código se publica bajo licencia **[MIT](LICENSE)**. Los modelos de IA que descarga tienen sus propias licencias, y algunos son **solo para uso no comercial**: revisa **[LICENCIAS](docs/LICENCIAS.md)**.

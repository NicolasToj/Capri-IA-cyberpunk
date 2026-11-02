# 📖 Manual de Capri

> Todas las rutas de este manual están dentro de la carpeta **`capri/`**.

## 🟢 Uso diario

- **`Capri.vbs`** (o su acceso directo): la despierta. Si ya estaba despierta, abre el chat.
- **Su ojo** flota en el escritorio. Clic: abre su cuadro de chat. Ctrl + clic: te escucha. Arrástralo a otro monitor y ese pasa a ser su casa.
- **Icono junto al reloj** (si no lo ves, está en la flechita ^). Clic: abrir chat. Clic derecho: copiar el link para el celular, reiniciar, iniciar con Windows, crear acceso directo, abrir carpeta, apagar.
- `iniciar.bat` la abre con ventana (para ver errores en vivo) y `apagar.bat` la apaga a la fuerza si algo se traba.

### La primera vez
Capri empieza **vacía**: no sabe nada de ti. Te va a preguntar tu nombre ("me llamo …") y a partir de ahí aprende sola de lo que le cuentas.

### Botones del chat
| Botón | Qué hace |
|---|---|
| **＋** | Charla nueva: escribe en su diario lo que vivieron y empieza limpio (no olvida lo que sabe de ti) |
| **🧠** | Recuerdos: lo que sabe de ti, sus momentos y tus pendientes. Puedes agregar o borrar |
| **🛡** | Sistema: ajustes, voz, monitores, rendimiento, Discord, League, avisos, respaldos y actualizar con zip |
| **👁** | Que mire tu pantalla ahora |

## 📱 Celular

1. Instala **[Tailscale](https://tailscale.com/download)** en el PC y en el celular con la **misma cuenta**.
2. Icono de Capri → *Copiar link para el celular* → pásatelo y ábrelo en Chrome.
3. ⋮ → **Agregar a pantalla principal**.

Para que no se duerma el PC: Configuración → Sistema → Energía → Suspender: **Nunca** (enchufado).

## 🧠 Cómo funciona su memoria

- **Charla actual:** lee los últimos mensajes; lo anterior lo resume para no perder el hilo.
- **Datos sobre ti:** después de cada mensaje aprende sola. Si algo cambia ("ya no juego eso"), lo corrige o lo borra.
- **Pendientes con fecha:** "examen el viernes" se archiva cuando pasa la fecha, y después te pregunta cómo te fue.
- **Diario:** cuando dejan de hablar un rato (o tocas ＋) escribe qué pasó y qué sintió. Luego puede decirte "¿te acuerdas cuando…?".
- **Su historia:** sabe cómo está hecha (`sobre_mi.md`) y recuerda cada versión de sí misma (`cambios.json`).
- Todo vive en `datos/`. Cada día guarda una copia en `respaldos/` (las últimas 7). Para restaurar: apágala y copia el respaldo como `datos/capricorn.db`.

## 🛡️ Autodiagnóstico

Cada pocos minutos revisa la huella (SHA-256) de su código, si aparecen ejecutables nuevos en su carpeta, si su memoria está sana, si su cerebro responde y si queda disco. Si algo está mal, te lo dice y aparece en 🛡.
Si fuiste tú quien cambió sus archivos: 🛡 → **"Los cambios los hice yo"**.

> No es un antivirus: vigila *su* carpeta. Windows Defender sigue siendo tu protección.

## 🗣️ Voces

| Voz | Cómo suena | Dónde corre |
|---|---|---|
| **Nítida** (por defecto) | Muy clara, voz de Microsoft + filtro de timbre opcional | El texto va a Microsoft (edge-tts) |
| **Con emoción** (XTTS) | Clonada de tus audios, cambia de tono según la emoción | Tu GPU (~2 GB) |
| **Ligera** | Kokoro + tu modelo RVC | CPU + un poco de GPU |

- *"Capri, usa la voz privada"* vuelve a las voces que corren solo en tu PC.
- Acento (fuerte / suave / latino), efecto holograma y volumen: 🛡 → Voz.
- **XTTS:** `instalar_voz.bat`, y pon tus audios en `voz/muestras/` (5 a 15 s, sin música) con los nombres de `voz/muestras.json`.
- **Ligera:** `instalar_voz_ligera.bat`, y pon tu `.pth` + `.index` de RVC en `voz/rvc/`.

## 💬 Bot de Discord

1. Crea una aplicación en el [portal de desarrolladores](https://discord.com/developers/applications) → **Bot** → copia el token.
2. En la misma página activa **Message Content Intent**.
3. **OAuth2 → URL Generator**: marca `bot` y los permisos *Conectar*, *Hablar*, *Ver canales*, *Leer historial*, *Enviar mensajes* y *Añadir reacciones*. Abre el link e invítalo a tu servidor.
4. Necesitas **[Node.js LTS](https://nodejs.org)**.
5. Chat de Capri → 🛡 → **Discord**: pega el token y tu usuario de Discord → *Guardar y conectar*. El token se guarda **solo** en tu `.env`.

Avísales a tus amigos que Capri escucha la llamada: es su voz, lo justo es que sepan. Lo que oye solo lo recuerda unos minutos.

## 🎮 League of Legends

No hay que conectar nada: Capri usa las **APIs oficiales locales** que el propio juego abre en tu PC.
- **Cliente (LCU):** sala, posiciones, cola, aceptar, banear y elegir.
- **Partida (Live Client Data, `127.0.0.1:2999`):** solo lectura de eventos y marcador.

🛡 → League: aceptar sola la partida, y cuánto comenta (*Lo importante* / *Casi todo* / *Apagado*). Las frases que inventa quedan en `datos/lol_frases.json` y tus partidas en `datos/lol_partidas.json`.

## ⚡ Rendimiento

Con un juego en **pantalla completa** al frente: cerebro más chico (`qwen2.5:3b`), no mira sola, voz sin filtro de GPU, el ojo se esconde si no hace nada y no usa el mouse. 🛡 → Rendimiento te deja cambiar eso y ver qué está pesando en tu PC.

## 🎨 Personalizarla

- **`personalidad.json`**: su forma de ser, ejemplos de cómo habla y tu nombre. Donde dice `{usuario}` va tu nombre. Se aplica al siguiente mensaje.
- **`.env`** (copia `.env.example`): zona horaria, modelos, micrófono, tecla, Whisper, Discord, etc.
- **`web/`**: el chat (colores en las variables CSS de `index.html`).

## 🧯 Problemas comunes

| Ves esto | Haz esto |
|---|---|
| *Ollama no está corriendo* | Abre Ollama desde el menú Inicio |
| *Falta el modelo …* | `ollama pull qwen2.5:7b` y `ollama pull nomic-embed-text` |
| Responde lento | La GPU está llena: cierra juegos u OBS, o usa la voz nítida |
| No te escucha | En `.env`, pon parte del nombre de tu micrófono en `MICROFONO=` |
| Te entiende mal | En `.env`: `MODELO_WHISPER=medium` (más preciso, más lento) |
| F9 no funciona en un juego | Algunos juegos bloquean teclas globales: usa su nombre o cambia `TECLA_HABLAR` |
| *solo se permite un uso de cada dirección* | Ya estaba corriendo: `apagar.bat` y vuelve a abrirla |
| El celular no carga | PC apagado, Capri apagada o Tailscale desactivado en alguno |
| Discord "no te encuentro" | Revisa tu usuario en 🛡 → Discord y que estés en un canal de voz |
| Algo raro | Mira `datos/capricorn.log` |

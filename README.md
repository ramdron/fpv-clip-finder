# RamDron Clip Finder (fpv-clip-finder)

Encuentra tomas en tus propios videos de dron y FPV escribiendo lo que buscas: «atardecer sobre el agua», «flip entre árboles», «aviso de batería baja». Todo corre en tu computadora.
Find shots in your own drone and FPV footage by typing what you are looking for: "sunset over the water", "flip between trees", "low battery warning". Everything runs on your computer.

Hecho por / Made by **RamDron** · [ramdron.com](https://ramdron.com) · [contacto@ramdron.com](mailto:contacto@ramdron.com)

**[Español](#español)** · **[English](#english)**

---

# Español

## Qué hace

Con los meses se juntan cientos de clips con nombres como `DJI_20260102030405_0001.MP4`, y encontrar «aquella toma del lago» es ver uno por uno. Esta herramienta los revisa una vez y luego te deja buscar con tus palabras.

1. **Describe (`index`):** de cada video saca unos cuadros, y un modelo de visión que corre en tu computadora (con [Ollama](https://ollama.com)) escribe qué pasa: lugar, hora del día, acción (flip, picada, despegue, choque…), el texto que se lee en pantalla (avisos del OSD, letreros) y si hay gente. Solo procesa lo nuevo o lo que cambió, y lo puedes detener y seguir cuando quieras.
2. **Busca (`search`):** escribe una frase y te da los clips más parecidos **por significado**, no por palabra exacta: «atardecer en la playa» encuentra también «puesta de sol junto al mar».
3. **Avisa:** marca los clips con gente, niños, caras, lugares reconocibles o coordenadas GPS en pantalla, para que los revises antes de publicarlos.

Tu biblioteca se guarda en una carpeta oculta `.clip-finder` dentro de la carpeta que revisaste: la base de datos y los cuadros que se sacaron, para que los puedas ver. Si la borras, se vuelve a hacer desde cero.

## Privacidad

- **Nada sale de tu computadora.** El programa solo acepta un Ollama en `127.0.0.1`; si apuntas a otra máquina, se niega. Tampoco usa el proxy de tu sistema: habla directo con Ollama.
- Si el modelo lee coordenadas en la imagen (por ejemplo en el OSD), **las tapa** antes de guardar: en la base queda `[coord]`.
- Tus videos no se modifican ni se copian.

## Lo que necesitas

- En Windows, el programa `clip-finder.exe` (no necesita Python). En otros sistemas, o si prefieres el código: **Python 3.9 o más nuevo** y Pillow (`pip install pillow`).
- **ffmpeg** en el PATH (Windows: `winget install Gyan.FFmpeg`; macOS: `brew install ffmpeg`).
- **[Ollama](https://ollama.com)** con dos modelos:
  ```
  ollama pull qwen3.5:9b          # ve las imágenes y las describe
  ollama pull embeddinggemma-2    # convierte las descripciones en vectores para buscar
  ```
  Con otros modelos: `--vision-model` y `--text-model`. El de visión tiene que aceptar imágenes.
- **Una tarjeta de video ayuda mucho.** Con una RTX 5060 de 8 GB tarda unos 10 segundos por clip; sin tarjeta, bastante más. Para una biblioteca grande, déjalo trabajando de noche con `--hours`.

## Cómo se usa

### Forma A: el programa para Windows

1. Descarga `clip-finder.exe` desde [Releases](../../releases/latest).
2. Arrastra la carpeta de tus videos encima del programa. Describe lo que haya nuevo (la primera vez tarda) y te pregunta qué toma buscas.
3. Escribe una frase y presiona Enter: se abre una página con los cuadros de los mejores resultados. Enter sin escribir nada para salir.

El programa no está firmado (la firma es un certificado de pago). Si Windows muestra «Windows protegió su PC», haz clic en «Más información» y luego en «Ejecutar de todas formas». Si no te da confianza, usa la forma B y lee el código: es un solo archivo.

### Forma B: desde la terminal (también con el .exe)

```
python clip_finder.py index  "D:\Mis videos FPV"                     # describe todo lo nuevo
python clip_finder.py index  "D:\Mis videos FPV" --hours 6           # para solo a las 6 horas
python clip_finder.py search "D:\Mis videos FPV" "atardecer sobre el agua"
python clip_finder.py search "D:\Mis videos FPV" "flip entre árboles" --no-people --html
python clip_finder.py status "D:\Mis videos FPV"
```

- `--n 30`: cuántos resultados.
- `--no-people`: deja fuera los clips con gente o caras.
- `--html`: además arma una página con los cuadros de cada resultado (`.clip-finder/results.html`).
- `--frames 6`: cuántos cuadros revisa por clip (más cuadros, más tarda).
- `--lang es` o `--lang en`: idioma de los mensajes y de las descripciones.

También revisa fotos (`.jpg`, `.png`, `.webp`).

## Qué tan bien funciona

Es tan bueno como las descripciones del modelo de visión. En una biblioteca real de unos 2,000 clips de FPV encuentra bien **lugares, hora del día, taller y armados**, y **avisos del OSD** como «LOW BATTERY» o «RXLOSS». Le cuesta más con **trucos** (no siempre reconoce un flip o un power loop en 6 cuadros) y a veces se equivoca contando personas: por eso los avisos de privacidad marcan de más, y siempre conviene ver la toma antes de publicarla.

## Pruebas

```
python -m unittest discover -s tests
```

Las pruebas usan un Ollama falso dentro del mismo programa: no necesitan modelos ni tarjeta de video, solo ffmpeg.

## Licencia

MIT. © 2026 Ramón Ramírez Calderón (RamDron). Ver [LICENSE](LICENSE).

El `.exe` incluye Python, Pillow, OpenSSL y otras bibliotecas; sus licencias están en [THIRD_PARTY_NOTICES.txt](THIRD_PARTY_NOTICES.txt) y con `clip-finder.exe --licenses`. No incluye ffmpeg, Ollama ni modelos de IA.

---

# English

## What it does

Over time you collect hundreds of clips named like `DJI_20260102030405_0001.MP4`, and finding "that lake shot" means opening them one by one. This tool looks at them once and then lets you search in your own words.

1. **Describe (`index`):** it takes a few frames from every video, and a vision model running on your computer (with [Ollama](https://ollama.com)) writes what happens: place, time of day, action (flip, dive, takeoff, crash…), text on screen (OSD warnings, signs) and whether there are people. Only new or changed clips are processed, and you can stop and resume at any time.
2. **Search (`search`):** type a phrase and get the most similar clips **by meaning**, not exact words: "sunset at the beach" also finds "sun going down by the sea".
3. **Flags:** marks clips with people, children, faces, recognizable places or GPS coordinates on screen, so you check them before posting.

Your library is kept in a hidden `.clip-finder` folder inside the folder you indexed: the database and the frames it took, so you can look at them. Delete it and it is rebuilt from scratch.

## Privacy

- **Nothing leaves your computer.** The program only accepts an Ollama at `127.0.0.1`; pointed at another machine, it refuses. It does not use your system's proxy either: it talks to Ollama directly.
- If the model reads coordinates in the image (for example in the OSD), they are **masked** before saving: the database stores `[coord]`.
- Your videos are never modified or copied.

## Requirements

- On Windows, the `clip-finder.exe` program (no Python needed). On other systems, or if you prefer the code: **Python 3.9 or newer** and Pillow (`pip install pillow`).
- **ffmpeg** in PATH (Windows: `winget install Gyan.FFmpeg`; macOS: `brew install ffmpeg`).
- **[Ollama](https://ollama.com)** with two models:
  ```
  ollama pull qwen3.5:9b          # looks at the frames and describes them
  ollama pull embeddinggemma-2    # turns descriptions into vectors for search
  ```
  Other models: `--vision-model` and `--text-model`. The vision model must accept images.
- **A graphics card helps a lot.** On an 8 GB RTX 5060 it takes about 10 seconds per clip; without one, much longer. For a large library, leave it running overnight with `--hours`.

## How to use it

### Option A: the Windows program

1. Download `clip-finder.exe` from [Releases](../../releases/latest).
2. Drag your video folder onto the program. It describes whatever is new (the first time takes a while) and asks what shot you are looking for.
3. Type a phrase and press Enter: a page opens with the frames of the best results. Press Enter on an empty line to quit.

The program is not signed (signing needs a paid certificate). If Windows shows "Windows protected your PC", click "More info" and then "Run anyway". If you would rather not, use option B and read the code: it is a single file.

### Option B: from a terminal (also works with the .exe)

```
python clip_finder.py index  "D:\My FPV videos"                      # describe everything new
python clip_finder.py index  "D:\My FPV videos" --hours 6            # stop after 6 hours
python clip_finder.py search "D:\My FPV videos" "sunset over the water"
python clip_finder.py search "D:\My FPV videos" "flip between trees" --no-people --html
python clip_finder.py status "D:\My FPV videos"
```

- `--n 30`: how many results.
- `--no-people`: leaves out clips with people or faces.
- `--html`: also builds a page with the frames of each result (`.clip-finder/results.html`).
- `--frames 6`: how many frames per clip (more frames, slower).
- `--lang es` or `--lang en`: language of messages and descriptions.

Photos (`.jpg`, `.png`, `.webp`) are included too.

## How well it works

It is as good as the vision model's descriptions. On a real library of about 2,000 FPV clips it finds **places, time of day, workshop and build shots** well, and **OSD warnings** such as "LOW BATTERY" or "RXLOSS". It struggles more with **tricks** (6 frames do not always show a flip or a power loop) and sometimes miscounts people: that is why the privacy flags err on the side of warning, and you should always watch a shot before posting it.

## Tests

```
python -m unittest discover -s tests
```

The tests use a fake Ollama inside the test itself: no models or graphics card needed, only ffmpeg.

## License

MIT. © 2026 Ramón Ramírez Calderón (RamDron). See [LICENSE](LICENSE).

The `.exe` includes Python, Pillow, OpenSSL and other libraries; their licenses are in [THIRD_PARTY_NOTICES.txt](THIRD_PARTY_NOTICES.txt) and with `clip-finder.exe --licenses`. It does not include ffmpeg, Ollama or AI models.

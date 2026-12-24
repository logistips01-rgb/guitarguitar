"""Miniaturas de las fotos de Donner para guitle.com (Manuel, 21/12/2026).

guitle deja en fotos.json (rama main) la lista de fotos de Donner que hace este repo: [url, girar, catálogo]. Las del
ordenador de Manuel son las otras (reparto por el nombre de la miniatura: aquí las pares, allí las impares), así que
nunca se hace la misma foto dos veces. Cada miniatura se hace con el mismo recorte que guitle (copiado de
scraper/thumbs.py: fondo blanco, giro, 360 px de alto, WebP) y va a la rama «fotos» como subidas/<catálogo>/<nombre>.webp;
guitle las recoge de ahí. Las que ya no están en la lista (guitle ya las tiene) se quitan de la rama.

Normas de lectura (las mismas que el resto de guitle):
- Respeta el robots.txt de cada web de fotos; entre foto y foto, de 1 a 2 s (por la espera guardada).
- Un 403 o 429 para esa web en esta lectura, y la siguiente va al doble de espera (estado.json).
- Sin proxies ni nada parecido: la máquina de GitHub, nada más.

    python fotos.py MINUTOS fotos.json CARPETA_RAMA_FOTOS
"""
import hashlib
import json
import random
import re
import sys
import time
import urllib.error
import urllib.request
import urllib.robotparser
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from PIL import Image, ImageChops, ImageOps

# Manuel, 22/12/2026: el lector se presenta como guitle (antes, como Chrome); robots.txt leído como guitle.bot.
# 24/12/2026 (Manuel): guitle-lectura, sistema de lectura de precios, en vez de guitle.bot.
USER_AGENT = "Mozilla/5.0 (compatible; guitle-lectura/1.0; sistema de lectura de precios; +https://guitle.com)"
ROBOTS_AGENT = "guitle-lectura"
# Las mismas cabeceras que guitle (scraper/fetch.py): con otras, Shopify sirve la foto en otro formato
HEADERS = {"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
           "Accept-Language": "es-ES,es;q=0.9,en;q=0.8"}
ESPERA = (1.0, 2.0)
MAX_BYTES = 400_000

# --- Copiado de guitle (scraper/thumbs.py): mismo nombre y mismo recorte que las miniaturas de la web ---
HEIGHT = 360
WHITE = 244  # canal más oscuro por encima de esto = fondo blanco


def name_for(url, pack=False):
    """Nombre de la miniatura. Los packs tienen la suya (la foto entera), distinta de la de una guitarra sola."""
    return hashlib.sha1((("pack:" if pack else "") + url).encode()).hexdigest()[:16] + ".webp"


WOODBRASS = re.compile(r"(www\.)?woodbrass\.[a-z]{2,3}")


def canonical(url):
    """La misma foto con otra dirección, a una sola. Shopify (/cdn/shop/) añade ?v=<fecha> y lo cambia cada vez que
    la tienda toca el producto, aunque la foto sea la misma; Woodbrass sirve el mismo fichero (su nombre lleva su
    huella) desde woodbrass.de, .at, .be… Cada dirección nueva era una miniatura nueva: unas 13.000 al día, cada una
    una escritura de pago en R2 (clase A) y una descarga (16/11/2026)."""
    p = urlsplit(url)
    if "/cdn/shop/" not in p.path:
        return url
    host = "woodbrass.com" if WOODBRASS.fullmatch(p.netloc) else p.netloc
    query = "&".join(kv for kv in p.query.split("&") if kv and not kv.startswith("v="))
    return urlunsplit((p.scheme, host, p.path, query, p.fragment))


def stored_name(url, pack=False):
    """Nombre con el que se guarda una miniatura nueva: el de su dirección canónica. Las ya hechas conservan el suyo
    (existing() busca primero el de la dirección tal cual)."""
    return name_for(canonical(url), pack)


def _erase_lines(mask):
    """Borra rayas finas (bordes o separadores de 1-3 px que algunas tiendas dibujan en la foto).

    Una columna o fila casi llena de "tinta" y aislada es una raya; el mástil de una guitarra también es
    largo, pero mucho más ancho.
    """
    from PIL import ImageDraw
    w, h = mask.size
    draw = ImageDraw.Draw(mask)
    for axis, n, length in ((0, w, h), (1, h, w)):
        full = [mask.crop((i, 0, i + 1, h) if axis == 0 else (0, i, w, i + 1)).histogram()[255] > 0.5 * length
                for i in range(n)]
        i = 0
        while i < n:
            if full[i]:
                j = i
                while j < n and full[j]:
                    j += 1
                if j - i <= 3:
                    draw.rectangle((i, 0, j - 1, h) if axis == 0 else (0, i, w, j - 1), fill=0)
                i = j
            else:
                i += 1
    return mask


def _main_block(mask, axis):
    """(inicio, fin) del bloque con más "tinta" a lo largo de un eje, separando por franjas en blanco.

    Quita logos o textos que algunas tiendas ponen junto a la foto (p. ej. la marca de agua de Thomann).
    """
    w, h = mask.size
    n = h if axis == 1 else w
    counts = [mask.crop((0, i, w, i + 1) if axis == 1 else (i, 0, i + 1, h)).histogram()[255] for i in range(n)]
    gap = max(2, n // 200)
    blocks, start, blank = [], None, 0
    for i, c in enumerate(counts + [0] * gap):
        if c:
            if start is None:
                start = i
            blank = 0
        elif start is not None:
            blank += 1
            if blank >= gap:
                end = i - blank + 1
                blocks.append((sum(counts[start:end]), start, end))
                start, blank = None, 0
    if not blocks:
        return 0, n
    _, start, end = max(blocks)
    return start, end


def _ink(mask, box):
    return mask.crop(box).histogram()[255]


def normalize(data, rotate=True, height=HEIGHT):
    im = ImageOps.exif_transpose(Image.open(BytesIO(data)))
    im = im.convert("RGBA")
    bg = Image.new("RGBA", im.size, (255, 255, 255, 255))
    bg.alpha_composite(im)
    rgb = bg.convert("RGB")
    # Fondo = blanco casi puro en los tres canales. Se mira el canal más oscuro, no el brillo: así un cuerpo
    # blanco crema (Olympic White, Vintage White…) no se confunde con el fondo.
    r, g, b = rgb.split()
    darkest = ImageChops.darker(ImageChops.darker(r, g), b)
    mask = darkest.point(lambda v: 255 if v < WHITE else 0)
    bbox = mask.getbbox()
    if not bbox:
        return None
    rgb, mask = rgb.crop(bbox), mask.crop(bbox)
    if rotate != "pack":
        # Pack (rotate="pack"): la foto entera (guitarra, ampli, funda…), sin quedarse con la pieza más grande ni girarla.
        if max(rgb.size) > 600:  # proyecciones sobre una copia pequeña: rápido y suficiente
            scale = 600 / max(rgb.size)
            small = mask.resize((max(1, round(mask.width * scale)), max(1, round(mask.height * scale))))
        else:
            scale, small = 1, mask
        small = _erase_lines(small.copy())
        y0, y1 = _main_block(small, 1)
        x0, x1 = _main_block(small.crop((0, y0, small.width, y1)), 0)
        # Sin salirse de la imagen: un recorte fuera de los bordes se rellena de negro (y deja una raya).
        box = (max(0, round(x0 / scale)), max(0, round(y0 / scale)),
               min(rgb.width, round(x1 / scale)), min(rgb.height, round(y1 / scale)))
        rgb, mask = rgb.crop(box), mask.crop(box)
    if rotate is True:
        w, h = rgb.size
        if w > h * 1.15:  # tumbada → vertical
            rgb = rgb.rotate(90, expand=True, fillcolor="white")
            mask = mask.rotate(90, expand=True)
        w, h = rgb.size
        if h > w and _ink(mask, (0, 0, w, h // 2)) > 1.15 * _ink(mask, (0, h // 2, w, h)):
            rgb = rgb.rotate(180)  # el cuerpo (la mitad con más "tinta") va abajo
    w, h = rgb.size
    pad = max(2, h // 40)
    canvas = Image.new("RGB", (w + 2 * pad, h + 2 * pad), "white")
    canvas.paste(rgb, (pad, pad))
    canvas = canvas.resize((max(1, round(canvas.width * height / canvas.height)), height), Image.LANCZOS)
    out = BytesIO()
    canvas.save(out, "WEBP", quality=78, method=6)
    return out.getvalue()
# --- fin de lo copiado ---


def pedir(url):
    req = urllib.request.Request(url, headers=HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.headers.get("content-type", "").lower(), r.read()
    except urllib.error.HTTPError as e:
        return e.code, "", b""
    except Exception as e:  # noqa: BLE001 - una foto rara no para el resto
        print(f"  {url[:80]}: {type(e).__name__}", flush=True)
        return 0, "", b""


_robots = {}


def permitido(url):
    p = urlsplit(url)
    if p.netloc not in _robots:
        rp = urllib.robotparser.RobotFileParser()
        st, _, body = pedir(f"{p.scheme}://{p.netloc}/robots.txt")
        if st in (401, 403):
            rp.disallow_all = True
        elif st == 200:
            rp.parse(body.decode("utf-8", "replace").splitlines())
        else:
            rp.allow_all = True
        _robots[p.netloc] = rp
    return _robots[p.netloc].can_fetch(ROBOTS_AGENT, url)


def main():
    minutos, lista_f, rama = float(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    fin = time.monotonic() + minutos * 60
    lista = json.loads(lista_f.read_text(encoding="utf-8")) if lista_f.exists() else []
    estado_f = rama / "estado.json"
    estado = json.loads(estado_f.read_text(encoding="utf-8")) if estado_f.exists() else {}
    espera = float(estado.get("espera", 1.0))
    subidas = rama / "subidas"
    # Lo que ya no está en la lista lo tiene guitle: fuera de la rama
    quieren = {(cat, stored_name(u, r == "pack")) for u, r, cat in lista}
    quitadas = 0
    for f in subidas.glob("*/*.webp"):
        if (f.parent.name, f.name) not in quieren:
            f.unlink()
            quitadas += 1
    cola = [(u, r, cat) for u, r, cat in lista if not (subidas / cat / stored_name(u, r == "pack")).exists()]
    print(f"[fotos] lista {len(lista)}, ya hechas en la rama {len(lista) - len(cola)}, quitadas {quitadas}; "
          f"espera x{espera:g}", flush=True)
    cuenta = {"ok": 0, "fallida": 0, "robots": 0}
    paradas = {}
    for u, r, cat in cola:
        if time.monotonic() > fin:
            break
        web = urlsplit(u).netloc
        if web in paradas:
            continue
        src = u
        if not permitido(src):
            src = u.split("?")[0]  # la misma foto sin parámetros, como guitle
            if src == u or not permitido(src):
                cuenta["robots"] += 1
                continue
        time.sleep(random.uniform(*ESPERA) * espera)
        st, tipo, data = pedir(src)
        if st in (403, 429):
            paradas[web] = st
            print(f"[fotos] {web}: HTTP {st}; norma 5: se para con esa web en esta lectura", flush=True)
            continue
        if st != 200 or not data:
            cuenta["fallida"] += 1
            print(f"  {u[:80]}: HTTP {st}", flush=True)
            continue
        try:
            th = normalize(data, r)
        except Exception as e:  # noqa: BLE001
            th = None
            print(f"  {u[:80]}: {type(e).__name__}", flush=True)
        if not th or len(th) > MAX_BYTES:
            cuenta["fallida"] += 1
            continue
        (subidas / cat).mkdir(parents=True, exist_ok=True)
        (subidas / cat / stored_name(u, r == "pack")).write_bytes(th)
        cuenta["ok"] += 1
        if cuenta["ok"] % 25 == 0:
            print(f"[fotos] hechas {cuenta['ok']}", flush=True)
    # Norma 5: tras un 403/429, la siguiente lectura al doble de espera; sin ninguno, vuelve poco a poco a la normal
    espera = min(espera * 2, 16.0) if paradas else max(1.0, espera / 2)
    quedan = len([1 for u, r, cat in lista if not (subidas / cat / stored_name(u, r == "pack")).exists()])
    estado = {"espera": espera, "paradas": paradas, "hechas": cuenta["ok"], "fallidas": cuenta["fallida"],
              "robots": cuenta["robots"], "en_rama": len(list(subidas.glob("*/*.webp"))), "quedan": quedan,
              "fin": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    rama.mkdir(parents=True, exist_ok=True)
    estado_f.write_text(json.dumps(estado, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[fotos] {json.dumps(estado, ensure_ascii=False)}", flush=True)


if __name__ == "__main__":
    main()

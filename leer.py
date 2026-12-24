"""Lector de Guitarguitar (guitarguitar.co.uk) para guitle.com, el comparador de precios de guitarras.

Cada lectura tiene dos partes:
1. Páginas de categoría (/guitars/, /amps/, /pedals/...; 40 productos por página con precio y stock): actualiza el
   precio y el stock de los productos de urls.txt (la lista la pone guitle), y los que aún no tiene los crea con
   lo que dice la página: nombre, marca, foto, precio, stock y su ruta de categorías. Sigue por donde lo dejó la
   lectura anterior.
2. Con el tiempo que quede, fichas, solo las que hacen falta: productos que no salen en ninguna categoría, los que
   cada 48 h dejan de salir, y una ficha propia por producto (su modelo/mpn), como mucho una vez al mes.
   De cada ficha guarda solo su JSON-LD (producto, precio, stock, foto y categorías), sin descripciones.
Una frase de stock que no conoce no se interpreta: ese producto no se toca y la frase sale en informe.txt.

Normas de lectura:
- Respeta su robots.txt (y su Crawl-delay, si lo pide); entre petición y petición, de 3 a 6 s (o la espera guardada).
- Un 403 o 429 para la lectura, y la siguiente va al doble de espera (estado.json). Tres seguidas: PARADA.
- Si las fichas empiezan a dar 404 en masa (10 seguidas sin ninguna buena), para: puede ser un bloqueo.
- Sin proxies ni nada parecido: la máquina de GitHub, nada más.

    python leer.py MINUTOS CARPETA_RESULTADOS
"""
import gzip
import json
import random
import re
import sys
import time
import urllib.error
import urllib.request
import urllib.robotparser
from datetime import datetime, timedelta, timezone
from html import unescape
from pathlib import Path

BASE = "https://www.guitarguitar.co.uk"
SITEMAP = BASE + "/sitemap-products.xml"
# El mismo nombre de lector que usa guitle en todas sus lecturas
# Manuel, 22/12/2026: el lector se presenta como guitle (antes, como Chrome); robots.txt leído como guitle.bot.
# 24/12/2026 (Manuel): guitle-lectura, sistema de lectura de precios, en vez de guitle.bot.
USER_AGENT = "Mozilla/5.0 (compatible; guitle-lectura/1.0; sistema de lectura de precios; +https://guitle.com)"
ROBOTS_AGENT = "guitle-lectura"
HEADERS = {"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
           "Accept-Language": "en-GB,en;q=0.9", "Accept-Encoding": "gzip"}
ESPERA = (3.0, 6.0)
GONE_SEGUIDAS = 10
GENERAL = BASE + "/sitemap-general.xml"  # de aquí salen sus categorías
# Páginas de categoría: las subcategorías finales de estas secciones, en este orden (primero lo que más mira guitle).
# Paginación: /guitars/electric/solid-body/page-2/
TOPS = ["guitars", "amps", "pedals", "keyboards", "microphones", "recording", "digital-drums", "pa-live",
        "dj", "folk", "percussion-plus", "accessories"]
FILTROS = {"beginners", "lh", "classical-guitar-lh", "3-4-sized"}  # cortes que repiten productos de otras categorías
PARTE_LISTADOS = 0.75  # parte de cada lectura para las páginas de categoría; el resto, fichas (si hacen falta)
# Lo que pone la página de categoría -> lo mismo que pone su ficha en el JSON-LD
STOCK = {"in stock": "http://schema.org/InStock",
         "awaiting stock": "http://schema.org/BackOrder",       # se puede pedir (la ficha dice BackOrder)
         "stock arriving soon": "http://schema.org/BackOrder",  # se puede pedir (la ficha dice BackOrder)
         "out of stock": "http://schema.org/OutOfStock"}         # agotado (la ficha dice OutOfStock)
VISTO_HORAS = 48   # un producto que no sale en las páginas de categoría en 48 h pasa delante en las fichas
FICHA_DIAS = 30    # y cada ficha se vuelve a abrir como mucho al mes (fotos, nombre, categorías)
# Manuel, 19/12: con el catálogo ya leído, una vuelta cada 3 días. Tras una vuelta completa de las páginas de
# categoría, las lecturas no hacen ninguna petición hasta que pasen (6 h de margen por la hora fija de las lecturas).
DIAS_ENTRE_VUELTAS = 3


def ahora():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def pedir(url):
    req = urllib.request.Request(url, headers=HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            cuerpo = r.read()
            if r.headers.get("Content-Encoding") == "gzip":
                cuerpo = gzip.decompress(cuerpo)
            return r.status, cuerpo.decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, ""
    except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
        return 0, str(e)


def jsonld(html):
    """Solo los nodos BreadcrumbList y Product del JSON-LD, sin descripciones, reseñas ni tiendas."""
    nodos = []
    for bloque in re.findall(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', html, re.S):
        try:
            d = json.loads(bloque)
        except ValueError:
            continue
        for n in (d.get("@graph") if isinstance(d, dict) and "@graph" in d else d if isinstance(d, list) else [d]):
            if not isinstance(n, dict) or n.get("@type") not in ("Product", "BreadcrumbList"):
                continue
            if n["@type"] == "Product":
                n = {k: v for k, v in n.items() if k in ("@type", "name", "sku", "mpn", "brand", "image", "offers", "color")
                     or k.startswith("gtin")}
                if isinstance(n.get("image"), list):
                    n["image"] = n["image"][:1]
                ofertas = n.get("offers") if isinstance(n.get("offers"), list) else [n.get("offers")] if n.get("offers") else []
                n["offers"] = [{k: v for k, v in o.items() if k in ("@type", "availability", "itemCondition", "price",
                                                                     "priceCurrency", "url")} for o in ofertas[:1] if isinstance(o, dict)]
            if n["@type"] == "BreadcrumbList" and isinstance(n.get("itemListElement"), list):
                n["itemListElement"] = [{"position": i.get("position"),
                                         "item": {"name": (i.get("item") or {}).get("name") if isinstance(i.get("item"), dict)
                                                  else i.get("name")}}
                                        for i in n["itemListElement"] if isinstance(i, dict)]
            nodos.append(n)
    return nodos


def ident(url):
    m = re.search(r"/product/(\d+)--", url)
    return m.group(1) if m else None


def categorias(xml):
    """Subcategorías finales de TOPS en su sitemap general, sin los cortes de FILTROS."""
    cats = set()
    for u in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", xml):
        partes = u[len(BASE) + 1:].strip("/").split("/") if u.startswith(BASE + "/") and u.endswith("/") else []
        if partes and partes[0] in TOPS and all(re.fullmatch(r"[a-z0-9-]+", x) for x in partes) \
                and not set(partes[1:]) & FILTROS:
            cats.add(u)
    hojas = [u for u in cats if not any(o != u and o.startswith(u) for o in cats)]
    return sorted(hojas, key=lambda u: (TOPS.index(u[len(BASE) + 1:].split("/")[0]), u))


def listado(html):
    """Productos de una página de categoría: id, url, nombre, marca, foto, precio (£) y frase de stock.
    Y su ruta de categorías (sin «Home») y «Page X of N»."""
    trozos = re.split(r'(<a href="/product/[^"]+"[^>]*class="product")', html)
    out = []
    for i in range(1, len(trozos), 2):
        cab, cuerpo = trozos[i], trozos[i + 1]
        href = re.search(r'href="([^"]+)"', cab).group(1)
        titulo = re.search(r'title="([^"]*)"', cab)
        precio = re.search(r'class="product-main-price">\s*<span[^>]*>([^<]*)</span>\s*<span[^>]*>([^<]*)</span>', cuerpo)
        valor = None
        if precio:
            texto = (unescape(precio.group(1)) + unescape(precio.group(2))).replace(",", "").strip()
            m = re.fullmatch(r"£(\d+)\.(\d\d)", texto)
            valor = float(m.group(1) + "." + m.group(2)) if m else None
        stock = re.search(r'class="availability[^"]*"[^>]*>\s*([^<]*?)\s*<', cuerpo)
        marca = re.search(r'<h3[^>]*>\s*<strong>([^<]*)</strong>', cuerpo)
        foto = re.search(r'<img[^>]*data-src="(https://images\.guitarguitar\.co\.uk/[^"?]+)', cuerpo)
        out.append({"id": ident(href), "url": BASE + href, "nombre": unescape(titulo.group(1)).strip() if titulo else "",
                    "marca": unescape(marca.group(1)).strip() if marca else "", "foto": foto.group(1) if foto else "",
                    "precio": valor, "stock": re.sub(r"\s+", " ", stock.group(1)).strip() if stock else ""})
    migas = []
    for n in jsonld(html):
        if n.get("@type") == "BreadcrumbList":
            migas = [i["item"]["name"] for i in n.get("itemListElement") or [] if (i.get("item") or {}).get("name")]
    if migas and migas[0].lower() == "home":
        migas = migas[1:]
    pag = re.search(r"Page (\d+) of (\d+)", html)
    return out, [unescape(m) for m in migas], (int(pag.group(1)), int(pag.group(2))) if pag else None


def ld_de_listado(it, migas, precio, disp):
    """El mismo JSON-LD recortado que guarda una ficha, hecho con lo que dice la página de categoría."""
    prod = {"@type": "Product", "name": it["nombre"], "sku": it["id"],
            "offers": [{"@type": "Offer", "availability": disp, "price": precio, "priceCurrency": "GBP", "url": it["url"]}]}
    if it["marca"]:
        prod["brand"] = {"@type": "Thing", "name": it["marca"]}
    if it["foto"]:
        prod["image"] = [it["foto"]]
    migas = ["Home"] + migas + [it["nombre"]]
    return [{"@type": "BreadcrumbList", "itemListElement": [{"position": i + 1, "item": {"name": m}}
                                                           for i, m in enumerate(migas)]}, prod]


def main():
    minutos = float(sys.argv[1]) if len(sys.argv) > 1 else 45
    res = Path(sys.argv[2] if len(sys.argv) > 2 else "resultados")
    res.mkdir(parents=True, exist_ok=True)
    fin = time.time() + minutos * 60
    estado_f, prods_f = res / "estado.json", res / "productos.jsonl"
    estado = json.loads(estado_f.read_text()) if estado_f.exists() else {}
    prods = {}
    if prods_f.exists():
        for linea in prods_f.read_text().splitlines():
            if linea.strip():
                p = json.loads(linea)
                prods[p["url"]] = p
    informe = []

    def log(msg):
        print(msg, flush=True)
        informe.append(msg)

    def guardar(motivo):
        estado["ultima"] = {"fin": ahora(), "motivo": motivo}
        estado_f.write_text(json.dumps(estado, ensure_ascii=False, indent=1, sort_keys=True))
        prods_f.write_text("".join(json.dumps(prods[u], ensure_ascii=False, sort_keys=True) + "\n" for u in sorted(prods)))
        (res / "informe.txt").write_text("\n".join(informe) + "\n")

    log(f"== Guitarguitar · {ahora()} · {minutos:g} min")
    if "--reanudar" in sys.argv:
        estado["parada"] = 0
    if estado.get("parada", 0) >= 3:
        log("PARADA: tres lecturas seguidas con 403/429. Se reanuda a mano (input «reanudar»).")
        guardar("parada")
        return 2
    vuelta = estado.get("listados_vuelta")
    if vuelta and "--ya" not in sys.argv:
        hecha = datetime.fromisoformat(vuelta.replace("Z", "+00:00"))
        toca = hecha + timedelta(days=DIAS_ENTRE_VUELTAS, hours=-6)
        if datetime.now(timezone.utc) < toca:
            log(f"descanso: última vuelta completa {vuelta}; la siguiente desde {toca.strftime('%Y-%m-%dT%H:%MZ')} "
                f"(una cada {DIAS_ENTRE_VUELTAS} días). Sin peticiones.")
            guardar("descanso")
            return 0
    espera_min = max(ESPERA[0], float(estado.get("espera", ESPERA[0])))

    # robots.txt
    cod, txt = pedir(BASE + "/robots.txt")
    rp = urllib.robotparser.RobotFileParser()
    if cod == 200:
        rp.parse(txt.splitlines())
    elif 400 <= cod < 500 and cod not in (403, 429):
        rp.parse([])  # sin robots.txt: sin reglas
    else:
        log(f"robots.txt: HTTP {cod}: no se lee en esta lectura")
        estado["parada"] = estado.get("parada", 0) + (1 if cod in (403, 429) else 0)
        if cod in (403, 429):
            estado["espera"] = espera_min * 2
        guardar(f"robots {cod}")
        return 1
    crawl = float(rp.crawl_delay(ROBOTS_AGENT) or 0)
    espera = (max(espera_min, crawl), max(ESPERA[1], espera_min * 2, crawl))
    log(f"robots.txt: HTTP {cod} · espera {espera[0]:g}-{espera[1]:g} s")

    def pausa():
        time.sleep(random.uniform(*espera))

    # sitemap (una vez por lectura)
    pausa()
    if not rp.can_fetch(ROBOTS_AGENT, SITEMAP):
        log("sitemap prohibido por robots.txt: no se lee")
        guardar("sitemap prohibido")
        return 1
    cod, xml = pedir(SITEMAP)
    if cod in (403, 429):
        estado["espera"], estado["parada"] = espera_min * 2, estado.get("parada", 0) + 1
        log(f"sitemap: HTTP {cod}: se para (norma 5); la próxima a {estado['espera']:g} s")
        guardar(f"sitemap {cod}")
        return 1
    lastmod = dict(re.findall(r"<loc>\s*([^<\s]+)\s*</loc>\s*<lastmod>\s*([^<\s]+)\s*</lastmod>", xml)) if cod == 200 else {}
    if lastmod:
        (res / "sitemap.txt").write_text("".join(f"{u}\t{lastmod[u]}\n" for u in sorted(lastmod)))
    log(f"sitemap: HTTP {cod} · {len(lastmod)} productos")

    lista = Path("urls.txt")
    urls = [u.strip() for u in lista.read_text().splitlines() if u.strip()] if lista.exists() else []
    if not urls:
        log("sin urls.txt: esta lectura solo baja el sitemap (guitle pone la lista)")
        guardar("sin lista")
        return 0

    ids = {ident(u): u for u in urls if ident(u)}
    cuenta = {}
    motivo = "tiempo"

    # Qué fichas hacen falta: 0 sin datos; 1 no sale en las categorías desde hace 48 h; 2 sin ficha propia (hecho con
    # la página de categoría), de hace más de un mes o cambiada en el sitemap; 3 no hace falta.
    hace = lambda **kw: (datetime.now(timezone.utc) - timedelta(**kw)).strftime("%Y-%m-%dT%H:%M:%SZ")
    visto_lim, ficha_lim = hace(hours=VISTO_HORAS), hace(days=FICHA_DIAS)

    def prioridad(u):
        p = prods.get(u)
        if not p or not (p.get("ld") or p.get("gone")):
            return (0, "")
        f = p.get("ficha") or ""  # sin ficha: hecho con la página de categoría
        if p.get("gone"):
            return (3, f)
        if (p.get("lista") or "") < visto_lim and (p.get("leido") or "") < visto_lim:
            return (1, p.get("leido") or "")  # no sale en las categorías: su ficha cada 48 h
        if f < ficha_lim or lastmod.get(u, "") > f[:10]:
            return (2, f)
        return (3, f)

    # 1. Páginas de categoría (si no hace falta ninguna ficha, todo el tiempo)
    pendientes = sum(1 for u in urls if prioridad(u)[0] < 3)
    limite = time.time() + minutos * 60 * (PARTE_LISTADOS if pendientes else 1)
    pausa()
    cod, xml = pedir(GENERAL) if rp.can_fetch(ROBOTS_AGENT, GENERAL) else (0, "")
    if cod in (403, 429):
        estado["espera"], estado["parada"] = espera_min * 2, estado.get("parada", 0) + 1
        log(f"sitemap general: HTTP {cod}: se para (norma 5); la próxima a {estado['espera']:g} s")
        guardar(f"sitemap general {cod}")
        return 1
    cats = (categorias(xml) if cod == 200 else []) or [f"{BASE}/{t}/" for t in TOPS]
    log(f"categorías: {len(cats)} (sitemap general HTTP {cod})")
    cur = estado.get("listados") or {}
    i_cat = cats.index(cur["url"]) if cur.get("url") in cats else 0
    pag_n = cur.get("pag", 1) if cur.get("url") in cats else 1
    paginas = vistos = cambios = nuevos = 0
    raras, fuera, vacias = {}, 0, 0
    while time.time() + espera[1] + 35 < limite:
        if vacias >= 10:
            log("A MIRAR: 10 categorías seguidas sin productos (¿han cambiado la web?): se dejan para otra lectura")
            break
        if i_cat >= len(cats):
            estado["listados_vuelta"] = ahora()
            log(f"páginas de categoría: vuelta completa ({ahora()}); la siguiente, en la próxima lectura")
            i_cat, pag_n = 0, 1
            break
        url = cats[i_cat] + (f"page-{pag_n}/" if pag_n > 1 else "")
        if not rp.can_fetch(ROBOTS_AGENT, url):
            log(f"{url}: prohibida por robots.txt, se salta")
            i_cat, pag_n = i_cat + 1, 1
            continue
        pausa()
        cod, html = pedir(url)
        cuenta[f"cat {cod}"] = cuenta.get(f"cat {cod}", 0) + 1
        if cod in (403, 429):
            estado["espera"], estado["parada"] = espera_min * 2, estado.get("parada", 0) + 1
            log(f"HTTP {cod} en {url}: se para (norma 5); la próxima a {estado['espera']:g} s")
            motivo = f"norma 5 ({cod})"
            break
        items, migas, pag = listado(html) if cod == 200 else ([], [], None)
        if cod != 200 or not items:
            log(f"{url}: HTTP {cod}, {len(items)} productos: se pasa a la siguiente categoría")
            i_cat, pag_n = i_cat + 1, 1
            vacias += 1
            continue
        paginas += 1
        vacias = 0
        for it in items:
            u = ids.get(it["id"])
            if not u:
                fuera += 1
                continue
            vistos += 1
            disp = STOCK.get(it["stock"].lower())
            if not disp or it["precio"] is None or not it["nombre"]:
                clave = (it["stock"] or "(sin frase de stock)") if not disp else "(sin precio o sin nombre)"
                raras[clave] = raras.get(clave, 0) + 1
                continue
            # como en su ficha: texto, sin decimales si son ,00 ("499")
            precio = str(int(it["precio"])) if it["precio"].is_integer() else f"{it['precio']:.2f}"
            p = prods.get(u)
            if not p or p.get("gone") or not p.get("ld"):
                if not migas:
                    raras["(página sin categorías)"] = raras.get("(página sin categorías)", 0) + 1
                    continue
                nuevos += 1
                prods[u] = {"url": u, "leido": ahora(), "lista": ahora(), "ld": ld_de_listado(it, migas, precio, disp)}
                continue
            for n in p["ld"]:
                if n.get("@type") == "Product":
                    if not n.get("offers"):
                        n["offers"] = [{"@type": "Offer", "priceCurrency": "GBP", "url": u}]
                    o = n["offers"][0]
                    if o.get("price") != precio or o.get("availability") != disp:
                        cambios += 1
                    o.update(price=precio, priceCurrency="GBP", availability=disp)
            p["leido"] = p["lista"] = ahora()
        if not pag or pag[0] >= pag[1]:
            i_cat, pag_n = i_cat + 1, 1
        else:
            pag_n = pag[0] + 1
    estado["listados"] = {"url": cats[min(i_cat, len(cats) - 1)] if i_cat < len(cats) else cats[0], "pag": pag_n if i_cat < len(cats) else 1}
    log(f"páginas de categoría: {paginas} leídas · {vistos} productos de la lista vistos ({nuevos} nuevos, {cambios} con "
        f"precio o stock cambiado) · {fuera} fuera de la lista · sigue en {estado['listados']['url']} "
        f"página {estado['listados']['pag']}")
    for frase, n in sorted(raras.items()):
        log(f"  A MIRAR: «{frase}» en {n} productos (no se han tocado)")

    # 2. Fichas
    # Solo las fichas que hacen falta (nuevas, no vistas en las páginas de categoría, o de hace más de un mes);
    # las demás no se abren: si no queda ninguna, la lectura acaba antes.
    cola = sorted((u for u in urls if rp.can_fetch(ROBOTS_AGENT, u) and prioridad(u)[0] < 3), key=prioridad) \
        if not motivo.startswith("norma") else []
    log(f"fichas: {len(urls)} en la lista · {sum(1 for u in urls if prioridad(u)[0] == 0)} sin datos · "
        f"{sum(1 for u in urls if (prods.get(u) or {}).get('ld') and not prods[u].get('ficha'))} solo con la página "
        f"de categoría · {len(cola)} fichas por abrir")
    gone_seguidas, ok, racha = 0, 0, {}
    for u in cola:
        if time.time() + espera[1] + 35 > fin:
            break
        pausa()
        cod, html = pedir(u)
        cuenta[f"ficha {cod}"] = cuenta.get(f"ficha {cod}", 0) + 1
        if cod in (403, 429):
            estado["espera"], estado["parada"] = espera_min * 2, estado.get("parada", 0) + 1
            log(f"HTTP {cod} en {u}: se para (norma 5); la próxima a {estado['espera']:g} s")
            motivo = f"norma 5 ({cod})"
            break
        if cod in (404, 410):
            gone_seguidas += 1
            if (gone_seguidas >= GONE_SEGUIDAS and ok == 0) or gone_seguidas >= 3 * GONE_SEGUIDAS:
                log(f"{gone_seguidas} fichas seguidas con 404: se para (puede ser un bloqueo); no se dan por retiradas")
                for v, antes in racha.items():  # lo de la racha vuelve a como estaba
                    if antes is None:
                        prods.pop(v, None)
                    else:
                        prods[v] = antes
                motivo = "404 en masa"
                break
            racha[u] = prods.get(u)
            prods[u] = {"url": u, "leido": ahora(), "gone": True}
            continue
        if cod != 200:
            continue
        gone_seguidas, racha = 0, {}
        nodos = jsonld(html)
        if not any(n.get("@type") == "Product" for n in nodos):
            cuenta["sin_producto"] = cuenta.get("sin_producto", 0) + 1
            continue
        ok += 1
        antes = prods.get(u) or {}
        prods[u] = {"url": u, "leido": ahora(), "ficha": ahora(), "ld": nodos,
                    **({"lista": antes["lista"]} if antes.get("lista") else {})}
    else:
        if cola:
            motivo = "lista acabada"
    if motivo in ("tiempo", "lista acabada"):
        estado["parada"] = 0
        if (ok or paginas) and estado.get("espera", ESPERA[0]) > ESPERA[0]:
            estado["espera"] = max(ESPERA[0], estado["espera"] / 2)  # vuelve poco a poco al ritmo normal
    log(f"fichas leídas: {ok} buenas · respuestas {dict(sorted(cuenta.items(), key=str))} · motivo: {motivo}")
    log(f"guardadas: {sum(1 for p in prods.values() if not p.get('gone'))} fichas con datos, "
        f"{sum(1 for p in prods.values() if p.get('gone'))} retiradas")
    guardar(motivo)
    return 1 if motivo.startswith(("norma 5", "404")) else 0


if __name__ == "__main__":
    sys.exit(main())

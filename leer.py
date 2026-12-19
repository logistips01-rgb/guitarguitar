"""Lector de Guitarguitar (guitarguitar.co.uk) para guitle.com, el comparador de precios de guitarras.

Lee su sitemap de productos y abre las fichas de la lista urls.txt (la pone guitle), unas pocas por lectura:
primero las que nunca se leyeron, luego las que la tienda cambió (lastmod del sitemap) y luego las más antiguas.
De cada ficha guarda solo su JSON-LD (producto, precio, stock, foto y categorías), sin descripciones.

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
from datetime import datetime, timezone
from pathlib import Path

BASE = "https://www.guitarguitar.co.uk"
SITEMAP = BASE + "/sitemap-products.xml"
# El mismo nombre de lector que usa guitle en todas sus lecturas
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36")
HEADERS = {"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
           "Accept-Language": "en-GB,en;q=0.9", "Accept-Encoding": "gzip"}
ESPERA = (3.0, 6.0)
GONE_SEGUIDAS = 10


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
    crawl = float(rp.crawl_delay(USER_AGENT) or 0)
    espera = (max(espera_min, crawl), max(ESPERA[1], espera_min * 2, crawl))
    log(f"robots.txt: HTTP {cod} · espera {espera[0]:g}-{espera[1]:g} s")

    def pausa():
        time.sleep(random.uniform(*espera))

    # sitemap (una vez por lectura)
    pausa()
    if not rp.can_fetch(USER_AGENT, SITEMAP):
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

    def prioridad(u):
        p = prods.get(u)
        if not p:
            return (0, "")
        if lastmod.get(u, "") > (p.get("leido") or "")[:10]:
            return (1, p.get("leido") or "")
        return (2, p.get("leido") or "")

    cola = sorted((u for u in urls if rp.can_fetch(USER_AGENT, u)), key=prioridad)
    log(f"fichas: {len(urls)} en la lista, {sum(1 for u in urls if u not in prods)} sin leer nunca")
    cuenta = {}
    gone_seguidas, ok, racha = 0, 0, {}
    motivo = "tiempo"
    for u in cola:
        if time.time() + espera[1] + 35 > fin:
            break
        pausa()
        cod, html = pedir(u)
        cuenta[cod] = cuenta.get(cod, 0) + 1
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
        prods[u] = {"url": u, "leido": ahora(), "ld": nodos}
    else:
        motivo = "lista acabada"
    if motivo in ("tiempo", "lista acabada"):
        estado["parada"] = 0
        if ok and estado.get("espera", ESPERA[0]) > ESPERA[0]:
            estado["espera"] = max(ESPERA[0], estado["espera"] / 2)  # vuelve poco a poco al ritmo normal
    log(f"leídas: {ok} buenas · respuestas {dict(sorted(cuenta.items(), key=str))} · motivo: {motivo}")
    log(f"guardadas: {sum(1 for p in prods.values() if not p.get('gone'))} fichas con datos, "
        f"{sum(1 for p in prods.values() if p.get('gone'))} retiradas")
    guardar(motivo)
    return 1 if motivo.startswith(("norma 5", "404")) else 0


if __name__ == "__main__":
    sys.exit(main())

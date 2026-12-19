# Lector de Guitarguitar para guitle.com

guitle.com compara precios de guitarras. Este repo lee los productos de guitarguitar.co.uk para guitle
(`leer.py`, lanzado por `.github/workflows/leer.yml` dos veces al día).

- Respeta su robots.txt y su Crawl-delay; de 3 a 6 s entre petición y petición.
- Un 403 o 429 para la lectura y la siguiente va al doble de espera; tres seguidas, se para hasta revisarlo a mano.
- Solo abre las fichas de `urls.txt` (guitarras y equipo de las marcas que compara guitle) y guarda su JSON-LD
  (nombre, precio, stock, foto y categorías). Lo leído queda en la rama `resultados`.

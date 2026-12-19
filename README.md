# Lector de Guitarguitar para guitle.com

guitle.com compara precios de guitarras. Este repo lee los productos de guitarguitar.co.uk para guitle
(`leer.py`, lanzado por `.github/workflows/leer.yml` dos o tres veces al día, unos 45 min cada vez).

- Respeta su robots.txt y su Crawl-delay; de 3 a 6 s entre petición y petición.
- Un 403 o 429 para la lectura y la siguiente va al doble de espera; tres seguidas, se para hasta revisarlo a mano.
- Precio y stock, por las páginas de categoría (/guitars/, /amps/, /pedals/...; 40 productos por página): cada
  lectura sigue por donde lo dejó la anterior.
- Fichas, solo las que hacen falta: una vez por producto nuevo de `urls.txt` (guitarras y equipo de las marcas que
  compara guitle) para su categoría, marca y foto; las de productos que no salen en las categorías, cada 48 h; y
  cada ficha, como mucho una vez al mes. De cada ficha guarda solo su JSON-LD, sin descripciones.
- Una frase de stock que no conoce no se interpreta: sale en `informe.txt` para mirarla.
- Lo leído queda en la rama `resultados`.

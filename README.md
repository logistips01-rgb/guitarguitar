# Lector de Guitarguitar para guitle.com

guitle.com compara precios de guitarras. Este repo lee los productos de guitarguitar.co.uk para guitle
(`leer.py`, lanzado por `.github/workflows/leer.yml` dos veces al día, unos 45 min cada vez; como mucho 100 min de lectura al día en este repo).

- Respeta su robots.txt y su Crawl-delay; de 3 a 6 s entre petición y petición.
- Un 403 o 429 para la lectura y la siguiente va al doble de espera; tres seguidas, se para hasta revisarlo a mano.
- Lee por páginas de categoría (las subcategorías de /guitars/, /amps/, /pedals/...; 40 productos por página): de
  cada producto de `urls.txt` (guitarras y equipo de las marcas que compara guitle) saca nombre, marca, foto,
  precio, stock y su ruta de categorías. Cada lectura sigue por donde lo dejó la anterior.
- Fichas, solo las que hacen falta: productos que no salen en ninguna categoría (o dejan de salir 48 h) y, con el
  tiempo que sobre, una ficha propia por producto como mucho una vez al mes. De cada ficha guarda solo su JSON-LD.
- Con el catálogo ya leído, una vuelta cada 3 días: entre vuelta y vuelta, las lecturas no hacen ninguna petición.
- Una frase de stock que no conoce no se interpreta: sale en `informe.txt` para mirarla.
- Lo leído queda en la rama `resultados`.

## Fotos de Donner (`fotos.py`, `.github/workflows/fotos.yml`)

Miniaturas de las fotos de Donner que faltan en guitle (lista en `fotos.json`, la pone guitle), 10 min al día dentro
de los 100. Se reparten con el ordenador de Manuel por el nombre de la miniatura (aquí las pares, allí las impares):
nunca se hace la misma dos veces. Mismo recorte que guitle, su robots.txt, de 1 a 2 s entre foto y foto, y un 403 o
429 para con esa web y la siguiente vez va al doble de espera. Lo hecho queda en la rama `fotos`.

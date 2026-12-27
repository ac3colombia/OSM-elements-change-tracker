# Vigilante temático (AC3)

Versión en Python del rastreador de cambios. Vigila **temas**: grupos de relaciones de OSM con todos sus miembros. El original vigilaba una lista de objetos, uno por uno.

## Diferencias con `verifier.sh`
- **Consultas:** hace una sola consulta por tema a `overpass.ac3.org.co`, con `rel(...); (._;>>;); out meta;`. `verifier.sh` hacía una consulta por objeto a overpass-api.de.
- **Comparación:** compara contra la última copia **buena**. Detecta miembros y roles que cambian, vías que cambian de nodos o de tags, y nodos movidos más de 1 m. Cada cambio sale con su autor y su changeset.
- **Validación:**
  - En un giro, revisa que haya from, via y to, y que el via toque las dos vías.
  - En una ruta, revisa que no aumente el número de tramos sueltos.
  - Si la validación falla, la copia buena no se reemplaza.
- **Solo daños:** por defecto (`"modo": "danos"`) los cambios válidos actualizan la copia buena en silencio; solo se avisa cuando una relación queda dañada, con las ediciones posibles causantes y un mensaje sugerido para el mapeador. Un mismo daño se avisa una sola vez.
- **Avisos:** salen por el bot de Telegram de AC3 (`--avisar`), no por correo con mutt.

## Uso
```
python3 vigilante.py temas_bogota.json --estado ~/vigilante_osm \
  --avisar "python3 bot_alertas.py --avisar {tema} {archivo}"
```
Cada tema se define en `temas_*.json`, con `titulo` y una de dos claves:
- `ids`: una lista fija de relaciones;
- `consulta`: una consulta de Overpass que devuelve relaciones.

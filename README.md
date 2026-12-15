# IDE-BHGeo Browser

Plugin PyQGIS (compatível com **QGIS 3.22+** e **QGIS 4.x / Qt6**) para integração direta com os serviços públicos do **BHMap / IDE-BHGeo** (Belo Horizonte - MG, `EPSG:31983`).

## Funcionalidades

- **Catálogo de Camadas (`Camadas`):** busca instantânea nas camadas públicas da IDE-BHGeo, carregamento **WMS**, **WFS** (filtrado pela área visível com **Dicas de Mapa / Map Tips** automáticas), mapas base e exportação de recorte offline para **GeoPackage (`.gpkg`)**.
- **Geocoder PBH & Análise de Entorno (`Endereços`):** busca oficial de endereços da PBH e análise de entorno por raio (`300 m`, `500 m`, `1000 m`, `2000 m`) com contagem de equipamentos urbanos e exportação para CSV.
- **Raio-X do Lote (`Raio-X Lote`):** consulta consolidada por 1 clique no mapa, endereço ou código do lote (`NULOTCTM`), cruzando Lote CTM, Lote Aprovado, Bairro, Regional, Zoneamento (Lei 11.181), Taxa de Permeabilidade, ADE, AEIS, Zona Homogênea IPTU, APP, Riscos e Proteção Cultural.
- **Filtros Rápidos (`Filtros`):** aplicação e gerenciamento de presets SQL (`subsetString`).
- **Estilo & Prancha (`Estilo & Prancha`):** estilização categórica automática para camadas vetoriais e exportação rápida de prancha A4 em **PDF** ou **PNG**.

## Licença

GPL-3.0-or-later — veja [LICENSE](LICENSE).

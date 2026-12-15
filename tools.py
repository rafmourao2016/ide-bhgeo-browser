"""Spatial analysis (buffer/radius), auto-styling, and quick layout export tools."""

from __future__ import annotations

import csv
import datetime
import html
import math
import os
import re
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, List, Optional, Tuple

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor, QFont
from qgis.core import (
    QgsCategorizedSymbolRenderer,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsFeature,
    QgsFillSymbol,
    QgsGeometry,
    QgsLayoutExporter,
    QgsLayoutItemLabel,
    QgsLayoutItemLegend,
    QgsLayoutItemMap,
    QgsLayoutItemPage,
    QgsLayoutItemPicture,
    QgsLayoutItemScaleBar,
    QgsLayoutPoint,
    QgsLayoutSize,
    QgsPointXY,
    QgsPrintLayout,
    QgsProject,
    QgsRectangle,
    QgsRendererCategory,
    QgsScaleBarSettings,
    QgsSymbol,
    QgsUnitTypes,
    QgsVectorFileWriter,
    QgsVectorLayer,
)

from .pbh_client import (
    DEFAULT_CRS,
    GEOSERVER_IDE_WFS_URL,
    PROXY_WFS_URL,
    _decode_json_bytes,
    _http_get_bytes,
)

DEFAULT_BUFFER_TARGETS: List[Tuple[str, str, bool]] = [
    ("Centros de Saúde (UBS)", "CENTRO_SAUDE", True),
    ("Escolas Municipais (EMEI)", "ESCOLAS_MUNICIPAIS_EDUCACAO_INFANTIL", True),
    ("Escolas Estaduais", "ESCOLAS_ESTADUAIS", False),
    ("Academias a Céu Aberto", "ACADEMIA_CEU_ABERTO", True),
    ("Academias da Cidade", "ACADEMIA_CIDADE", False),
    ("Parques Municipais", "PARQUES_MUNICIPAIS", True),
    ("Pontos de Ônibus", "PONTO_ONIBUS", False),
    ("Áreas de Risco (Escorreg.)", "AREA_RISCO_ESCORREGAMENTO", False),
]

_PALETTE_HEX = [
    "#0f766e",
    "#2563eb",
    "#dc2626",
    "#d97706",
    "#7c3aed",
    "#059669",
    "#db2777",
    "#0284c7",
    "#65a30d",
    "#ea580c",
    "#4f46e5",
    "#0d9488",
    "#b91c1c",
    "#9333ea",
    "#ca8a04",
]

_STYLE_FIELD_PRIORITY = (
    "zoneamento",
    "zona",
    "tipo",
    "situacao",
    "categoria",
    "sigla",
    "regional",
    "bairro",
    "classe",
    "nome",
)


def _iter_coords(coords) -> List[Tuple[float, float]]:
    """Flatten arbitrary GeoJSON coordinate nesting into (x, y) pairs."""
    if not isinstance(coords, (list, tuple)) or not coords:
        return []
    if isinstance(coords[0], (int, float)) and len(coords) >= 2:
        return [(float(coords[0]), float(coords[1]))]
    out: List[Tuple[float, float]] = []
    for item in coords:
        out.extend(_iter_coords(item))
    return out


def _pick_prop(props: Dict[str, object], candidates: Tuple[str, ...]) -> str:
    lower_map = {str(k).lower(): v for k, v in props.items() if v not in (None, "")}
    for key in candidates:
        for k_low, val in lower_map.items():
            if key in k_low:
                text = str(val).strip()
                if text:
                    return text
    return ""


def query_wfs_within_radius(
    typename: str,
    display_name: str,
    center_x: float,
    center_y: float,
    radius_m: float,
    use_proxy_endpoint: bool = False,
    timeout: int = 20,
) -> List[Dict[str, object]]:
    """Query BHMap WFS GeoJSON within bbox and filter by exact Euclidean distance in EPSG:31983."""
    full_type = typename if ":" in typename else f"ide_bhgeo:{typename}"
    base_url = PROXY_WFS_URL if use_proxy_endpoint else GEOSERVER_IDE_WFS_URL
    minx = center_x - radius_m
    miny = center_y - radius_m
    maxx = center_x + radius_m
    maxy = center_y + radius_m

    params = {
        "service": "WFS",
        "version": "2.0.0",
        "request": "GetFeature",
        "typeName": full_type,
        "outputFormat": "application/json",
        "srsName": DEFAULT_CRS,
        "bbox": f"{minx},{miny},{maxx},{maxy},{DEFAULT_CRS}",
        "count": "500",
    }
    url = f"{base_url}?{urllib.parse.urlencode(params)}"
    raw = _http_get_bytes(url, timeout=timeout)
    payload = _decode_json_bytes(raw)
    if not isinstance(payload, dict):
        return []

    results: List[Dict[str, object]] = []
    for feat in payload.get("features") or []:
        if not isinstance(feat, dict):
            continue
        geom = feat.get("geometry") or {}
        pts = _iter_coords(geom.get("coordinates"))
        if not pts:
            continue

        # Nearest vertex distance (exact for points, accurate approximation for lines/polygons)
        best_dist = float("inf")
        best_pt = pts[0]
        for px, py in pts:
            d = math.hypot(px - center_x, py - center_y)
            if d < best_dist:
                best_dist = d
                best_pt = (px, py)

        if best_dist > radius_m:
            continue

        props = feat.get("properties") or {}
        name = _pick_prop(
            props,
            ("nome_popular", "nome", "sigla", "tipo", "denominacao", "descricao"),
        ) or display_name
        street = _pick_prop(props, ("nome_logradouro", "logradouro", "endereco"))
        num = _pick_prop(props, ("numero_imovel", "numero"))
        bairro = _pick_prop(props, ("bairro", "nome_bairro"))
        addr_parts = [p for p in (f"{street}, {num}".strip(", ") if street else "", bairro) if p]
        address = " - ".join(addr_parts) if addr_parts else "-"

        results.append(
            {
                "category": display_name,
                "name": name,
                "address": address,
                "distance_m": round(best_dist, 1),
                "x": best_pt[0],
                "y": best_pt[1],
            }
        )

    results.sort(key=lambda item: float(item["distance_m"]))
    return results


def create_buffer_layer(
    center_x: float,
    center_y: float,
    radius_m: float,
    label: str = "Raio de Entorno",
) -> QgsVectorLayer:
    """Create a styled memory polygon layer representing a circular buffer in EPSG:31983."""
    layer = QgsVectorLayer(f"Polygon?crs={DEFAULT_CRS}", label, "memory")
    provider = layer.dataProvider()

    ring = []
    segments = 48
    for i in range(segments):
        angle = (2.0 * math.pi * i) / segments
        ring.append(
            QgsPointXY(
                center_x + radius_m * math.cos(angle),
                center_y + radius_m * math.sin(angle),
            )
        )
    ring.append(ring[0])

    feat = QgsFeature()
    feat.setGeometry(QgsGeometry.fromPolygonXY([ring]))
    provider.addFeatures([feat])
    layer.updateExtents()

    symbol = QgsFillSymbol.createSimple(
        {
            "color": "15,118,110,35",
            "outline_color": "#0f766e",
            "outline_width": "0.8",
            "outline_style": "dash",
        }
    )
    if layer.renderer() is not None:
        layer.renderer().setSymbol(symbol)
    layer.triggerRepaint()
    return layer


def export_buffer_results_csv(results: List[Dict[str, object]], out_path: str) -> None:
    """Export radius analysis results to UTF-8 BOM CSV for Excel."""
    with open(out_path, "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh, delimiter=";")
        writer.writerow(["Categoria", "Nome", "Endereco", "Distancia_m", "X_31983", "Y_31983"])
        for row in results:
            writer.writerow(
                [
                    row.get("category", ""),
                    row.get("name", ""),
                    row.get("address", ""),
                    row.get("distance_m", ""),
                    row.get("x", ""),
                    row.get("y", ""),
                ]
            )


def choose_best_category_field(layer: QgsVectorLayer) -> Optional[str]:
    """Pick the best categorical attribute field for auto-styling a vector layer."""
    fields = [f.name() for f in layer.fields() if f.name().lower() not in ("geom", "geometria", "geometry", "fid", "id")]
    if not fields:
        return None

    def score_field(name: str) -> Tuple[int, int]:
        low = name.lower()
        kw_rank = len(_STYLE_FIELD_PRIORITY)
        for idx, kw in enumerate(_STYLE_FIELD_PRIORITY):
            if kw in low:
                kw_rank = idx
                break
        idx_field = layer.fields().indexFromName(name)
        uniques = layer.uniqueValues(idx_field, 35)
        n_uniq = len(uniques)
        usable = 0 if 2 <= n_uniq <= 30 else 1
        return (usable, kw_rank)

    return sorted(fields, key=score_field)[0]


def _color_for_index(idx: int, total: int) -> QColor:
    if idx < len(_PALETTE_HEX):
        return QColor(_PALETTE_HEX[idx])
    hue = int((idx * 360) / max(total, 1)) % 360
    return QColor.fromHsl(hue, 185, 130)


def auto_style_vector_layer(
    layer: QgsVectorLayer,
    field_name: Optional[str] = None,
) -> Tuple[str, int]:
    """Apply a categorized color renderer to a vector layer."""
    target_field = field_name or choose_best_category_field(layer)
    if not target_field:
        raise ValueError("A camada não possui atributos disponíveis para categorização.")

    field_idx = layer.fields().indexFromName(target_field)
    if field_idx < 0:
        raise ValueError(f"Campo '{target_field}' não encontrado na camada.")

    raw_values = sorted(
        {v for v in layer.uniqueValues(field_idx, 50) if v not in (None, "")},
        key=lambda val: str(val),
    )
    if not raw_values:
        raise ValueError(f"O campo '{target_field}' não possui valores preenchidos na área carregada.")

    categories: List[QgsRendererCategory] = []
    total = len(raw_values)
    for idx, val in enumerate(raw_values):
        symbol = QgsSymbol.defaultSymbol(layer.geometryType())
        color = _color_for_index(idx, total)
        symbol.setColor(color)
        if symbol.symbolLayerCount() > 0:
            s_layer = symbol.symbolLayer(0)
            if hasattr(s_layer, "setStrokeColor"):
                s_layer.setStrokeColor(QColor("#1e293b"))
        categories.append(QgsRendererCategory(val, symbol, str(val)))

    renderer = QgsCategorizedSymbolRenderer(target_field, categories)
    layer.setRenderer(renderer)
    layer.triggerRepaint()
    return target_field, len(categories)


def export_quick_layout(
    project: QgsProject,
    map_extent: QgsRectangle,
    map_crs: QgsCoordinateReferenceSystem,
    layers: list,
    output_path: str,
    title: str,
    subtitle: str = "IDE-BHGeo / PBH",
) -> Tuple[bool, str]:
    """Build an A4 Landscape print layout with map, legend, scalebar, north arrow and export to PDF/PNG."""
    layout = QgsPrintLayout(project)
    layout.initializeDefaults()
    layout.setName("IDE-BHGeo Prancha Rápida")

    # Title
    title_item = QgsLayoutItemLabel(layout)
    title_item.setText(title or "Mapa Temático - Belo Horizonte")
    title_item.setFont(QFont("Segoe UI", 16, QFont.Weight.Bold))
    title_item.attemptMove(QgsLayoutPoint(10, 6, QgsUnitTypes.LayoutUnit.LayoutMillimeters))
    title_item.attemptResize(QgsLayoutSize(277, 10, QgsUnitTypes.LayoutUnit.LayoutMillimeters))
    layout.addLayoutItem(title_item)

    # Subtitle
    sub_item = QgsLayoutItemLabel(layout)
    sub_item.setText(subtitle or "IDE-BHGeo / PBH")
    sub_item.setFont(QFont("Segoe UI", 9))
    sub_item.setFontColor(QColor("#475569"))
    sub_item.attemptMove(QgsLayoutPoint(10, 15, QgsUnitTypes.LayoutUnit.LayoutMillimeters))
    sub_item.attemptResize(QgsLayoutSize(277, 7, QgsUnitTypes.LayoutUnit.LayoutMillimeters))
    layout.addLayoutItem(sub_item)

    # Map
    map_item = QgsLayoutItemMap(layout)
    map_item.setRect(20, 20, 20, 20)
    map_item.attemptMove(QgsLayoutPoint(10, 24, QgsUnitTypes.LayoutUnit.LayoutMillimeters))
    map_item.attemptResize(QgsLayoutSize(215, 166, QgsUnitTypes.LayoutUnit.LayoutMillimeters))
    map_item.setCrs(map_crs)
    map_item.setExtent(map_extent)
    if layers:
        map_item.setLayers(layers)
    map_item.setFrameEnabled(True)
    layout.addLayoutItem(map_item)

    # Legend
    legend_item = QgsLayoutItemLegend(layout)
    legend_item.setTitle("Legenda")
    legend_item.setLinkedMap(map_item)
    legend_item.setLegendFilterByMapEnabled(True)
    legend_item.attemptMove(QgsLayoutPoint(230, 24, QgsUnitTypes.LayoutUnit.LayoutMillimeters))
    legend_item.attemptResize(QgsLayoutSize(57, 130, QgsUnitTypes.LayoutUnit.LayoutMillimeters))
    legend_item.setFrameEnabled(True)
    layout.addLayoutItem(legend_item)

    # Scale bar
    scale_item = QgsLayoutItemScaleBar(layout)
    scale_item.setStyle("Single Box")
    scale_item.setLinkedMap(map_item)
    scale_item.setUnits(QgsUnitTypes.DistanceUnit.DistanceMeters)
    scale_item.setNumberOfSegments(3)
    scale_item.setNumberOfSegmentsLeft(0)
    scale_item.update()
    scale_item.attemptMove(QgsLayoutPoint(10, 193, QgsUnitTypes.LayoutUnit.LayoutMillimeters))
    layout.addLayoutItem(scale_item)

    # North arrow
    north_item = QgsLayoutItemPicture(layout)
    north_item.setPicturePath(":/images/north_arrows/layout_default_north_arrow.svg")
    north_item.attemptMove(QgsLayoutPoint(272, 162, QgsUnitTypes.LayoutUnit.LayoutMillimeters))
    north_item.attemptResize(QgsLayoutSize(14, 18, QgsUnitTypes.LayoutUnit.LayoutMillimeters))
    layout.addLayoutItem(north_item)

    # Footer
    footer_item = QgsLayoutItemLabel(layout)
    crs_auth = map_crs.authid() if map_crs.isValid() else DEFAULT_CRS
    footer_item.setText(f"SRC: {crs_auth}  |  Fonte: IDE-BHGeo / PBH")
    footer_item.setFont(QFont("Segoe UI", 8))
    footer_item.setFontColor(QColor("#64748b"))
    footer_item.attemptMove(QgsLayoutPoint(175, 196, QgsUnitTypes.LayoutUnit.LayoutMillimeters))
    footer_item.attemptResize(QgsLayoutSize(112, 8, QgsUnitTypes.LayoutUnit.LayoutMillimeters))
    layout.addLayoutItem(footer_item)

    exporter = QgsLayoutExporter(layout)
    lower = output_path.lower()
    if lower.endswith(".pdf"):
        settings = QgsLayoutExporter.PdfExportSettings()
        res = exporter.exportToPdf(output_path, settings)
    else:
        settings = QgsLayoutExporter.ImageExportSettings()
        settings.dpi = 200
        res = exporter.exportToImage(output_path, settings)

    if res == QgsLayoutExporter.ExportResult.Success:
        return True, output_path
    return False, f"Falha na exportação (código {int(res)})."


# ----------------------------------------------------------------------
# Raio-X do Lote (Lote CTM + Lei 11.181 + Riscos & Restrições)
# ----------------------------------------------------------------------
XRAY_LAYERS: List[Tuple[str, str, str, Tuple[str, ...]]] = [
    ("Identificação", "Lote CTM", "LOTE_CTM", ("NULOTCTM", "AREA_M2")),
    ("Identificação", "Lote Aprovado", "LOTE_APROVADO", ("LOTE", "QUARTEIRAO", "PLANTA_CP", "ZONA_FISCAL")),
    ("Identificação", "Bairro Popular", "BAIRRO_POPULAR", ("NOME",)),
    ("Identificação", "Regional", "REGIONAL", ("NOME", "SIGLA")),
    ("Legislação Urbanística (Lei 11.181)", "Zoneamento", "ZONEAMENTO_11181", ("SIGLA_TIPO_ZONEAMENTO", "DESC_TIPO_ZONEAMENTO")),
    ("Legislação Urbanística (Lei 11.181)", "Taxa de Permeabilidade", "TAXA_PERMEABILIDADE_11181", ("TAXA_PERMEABILIDADE", "MENSAGEM_PERM")),
    ("Legislação Urbanística (Lei 11.181)", "ADE", "ADE_11181", ("NOME_ADE",)),
    ("Legislação Urbanística (Lei 11.181)", "AEIS Ambiental", "AEIS_INTERESSE_AMBIENTAL_11181", ("NOME_AEIS_INTERESSE_AMBIENT",)),
    ("Legislação Urbanística (Lei 11.181)", "Zona Homogênea IPTU", "ZONA_HOMOGENEA_IPTU", ("CODIGO_ZH",)),
    ("Riscos e Restrições", "Zoneamento Geotécnico", "ZON_GEOTECNICO_PL", ("SIGLA_ZONA_GEOTECNICA", "DESC_ZONA_GEOTECNICA", "PREV_COMPORTAMENTO_FUNDACOES")),
    ("Riscos e Restrições", "Área de Preservação Permanente (APP)", "AREA_PRESERVACAO_PERMANENTE", ("CLASSIFICACAO_APP",)),
    ("Riscos e Restrições", "Risco de Escorregamento", "AREA_RISCO_ESCORREGAMENTO", ("RISCO_GEOLOGICO",)),
    ("Riscos e Restrições", "Risco de Erosão / Assoreamento", "AREA_RISCO_EROSAO_ASSOREAMENTO", ("RISCO_GEOLOGICO",)),
    ("Riscos e Restrições", "Risco Associado a Escavações", "AREA_RISCO_ASSOCIADO_ESCAVACOES", ("RISCO_GEOLOGICO",)),
    ("Riscos e Restrições", "Contaminação Lençol Freático", "AREA_RISCO_CONTAMINACAO_LENCOL_FREATICO", ("RISCO_GEOLOGICO",)),
    ("Riscos e Restrições", "Proteção Cultural (CDPCM-BH)", "AREA_PROTECAO_CULTURAL_CDPCM-BH", ("NOME_AREA_PROTECAO", "DESC_TIPO_AREA_PROTECAO")),
    ("Riscos e Restrições", "Proteção Cultural (IEPHA-MG)", "AREA_PROTECAO_CULTURAL_IEPHA", ("NOME_AREA_PROTECAO", "DESC_TIPO_AREA_PROTECAO")),
    ("Riscos e Restrições", "Proteção Cultural (IPHAN)", "AREA_PROTECAO_CULTURAL_IPHAN", ("NOME_AREA_PROTECAO", "DESC_TIPO_AREA_PROTECAO")),
]


def _query_wfs_geojson(
    typename: str,
    params_extra: Dict[str, str],
    use_proxy_endpoint: bool = False,
    timeout: int = 15,
) -> dict:
    full_type = typename if ":" in typename else f"ide_bhgeo:{typename}"
    base_url = PROXY_WFS_URL if use_proxy_endpoint else GEOSERVER_IDE_WFS_URL
    params = {
        "service": "WFS",
        "version": "2.0.0",
        "request": "GetFeature",
        "typeName": full_type,
        "outputFormat": "application/json",
        "srsName": DEFAULT_CRS,
    }
    params.update(params_extra)
    url = f"{base_url}?{urllib.parse.urlencode(params)}"
    raw = _http_get_bytes(url, timeout=timeout)
    payload = _decode_json_bytes(raw)
    return payload if isinstance(payload, dict) else {}


def query_lot_by_code(
    code: str,
    use_proxy_endpoint: bool = False,
    timeout: int = 20,
) -> Optional[Dict[str, object]]:
    """Find a lot in ide_bhgeo:LOTE_CTM by NULOTCTM / IPTU code and return its centroid & geometry."""
    cleaned = re.sub(r"[^A-Za-z0-9]", "", (code or "").strip())
    if not cleaned:
        return None

    payload = _query_wfs_geojson(
        "LOTE_CTM",
        {"CQL_FILTER": f"NULOTCTM LIKE '%{cleaned}%'", "count": "5"},
        use_proxy_endpoint=use_proxy_endpoint,
        timeout=timeout,
    )
    features = payload.get("features") or []
    if not features:
        return None

    feat = features[0]
    geom = feat.get("geometry") or {}
    pts = _iter_coords(geom.get("coordinates"))
    if not pts:
        return None
    cx = sum(p[0] for p in pts) / len(pts)
    cy = sum(p[1] for p in pts) / len(pts)
    return {
        "x": cx,
        "y": cy,
        "properties": feat.get("properties") or {},
        "geometry": geom,
    }


def _point_in_ring(x: float, y: float, ring: list) -> bool:
    inside = False
    n = len(ring)
    if n < 3:
        return False
    j = n - 1
    for i in range(n):
        xi, yi = float(ring[i][0]), float(ring[i][1])
        xj, yj = float(ring[j][0]), float(ring[j][1])
        if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def _point_in_geojson(x: float, y: float, geom: dict) -> Optional[bool]:
    if not isinstance(geom, dict):
        return None
    gtype = str(geom.get("type") or "")
    coords = geom.get("coordinates")
    if not coords:
        return None
    if gtype == "Polygon":
        return _point_in_ring(x, y, coords[0]) and not any(_point_in_ring(x, y, h) for h in coords[1:])
    if gtype == "MultiPolygon":
        for poly in coords:
            if poly and _point_in_ring(x, y, poly[0]) and not any(_point_in_ring(x, y, h) for h in poly[1:]):
                return True
        return False
    return None


def _query_xray_single_layer(
    section: str,
    label: str,
    typename: str,
    fields_to_show: Tuple[str, ...],
    x: float,
    y: float,
    use_proxy_endpoint: bool,
    timeout: int,
) -> Tuple[str, Dict[str, object], Optional[dict]]:
    lot_geom = None
    try:
        payload = _query_wfs_geojson(
            typename,
            {"bbox": f"{x - 0.5},{y - 0.5},{x + 0.5},{y + 0.5},{DEFAULT_CRS}", "count": "10"},
            use_proxy_endpoint=use_proxy_endpoint,
            timeout=timeout,
        )

        all_features = payload.get("features") or []
        exact_features = [
            f for f in all_features if _point_in_geojson(x, y, f.get("geometry") or {}) is True
        ]
        features = exact_features if exact_features else all_features

        entries: List[str] = []
        for feat in features:
            props = feat.get("properties") or {}
            if typename == "LOTE_CTM" and lot_geom is None:
                lot_geom = feat.get("geometry")
            lower_props = {str(k).lower(): v for k, v in props.items()}
            entry = _format_xray_feature(typename, fields_to_show, lower_props, props)
            if entry and entry not in entries:
                entries.append(entry)

        return section, {"label": label, "values": entries, "error": ""}, lot_geom
    except Exception as exc:
        return section, {"label": label, "values": [], "error": str(exc)}, None


def _format_xray_feature(
    typename: str,
    fields_to_show: Tuple[str, ...],
    lower_props: Dict[str, object],
    raw_props: Dict[str, object],
) -> str:
    """Format a single WFS feature cleanly without raw database column prefixes."""
    def _val(key: str) -> str:
        v = lower_props.get(key.lower())
        return str(v).strip() if v not in (None, "") else ""

    if typename == "LOTE_CTM":
        code = _val("NULOTCTM")
        area = _val("AREA_M2")
        if code and area:
            return f"{code} ({area} m²)"
        return code or area

    if typename == "LOTE_APROVADO":
        lote = _val("LOTE")
        quart = _val("QUARTEIRAO")
        planta = _val("PLANTA_CP")
        zf = _val("ZONA_FISCAL")
        bits = [
            f"Lote {lote}" if lote else "",
            f"Q.{quart}" if quart else "",
            f"Planta {planta}" if planta else "",
            f"ZF {zf}" if zf else "",
        ]
        return " | ".join(b for b in bits if b)

    if typename == "TAXA_PERMEABILIDADE_11181":
        taxa = _val("TAXA_PERMEABILIDADE")
        msg = _val("MENSAGEM_PERM")
        if taxa and msg:
            return f"{taxa}% — {msg}"
        return f"{taxa}%" if taxa else msg

    parts = [_val(f_name) for f_name in fields_to_show]
    parts = [p for p in parts if p]
    if not parts and raw_props:
        parts = [str(v).strip() for _, v in list(raw_props.items())[:3] if v not in (None, "")]
    return " — ".join(parts)


def run_lot_xray(
    x: float,
    y: float,
    use_proxy_endpoint: bool = False,
    timeout: int = 15,
) -> Dict[str, object]:
    """Cross-query all XRAY_LAYERS at (x, y) in EPSG:31983 in parallel."""
    sections: Dict[str, List[Dict[str, object]]] = {}
    for sec, _, _, _ in XRAY_LAYERS:
        sections.setdefault(sec, [])

    results_by_idx: Dict[int, Tuple[str, Dict[str, object], Optional[dict]]] = {}
    with ThreadPoolExecutor(max_workers=3) as pool:
        future_map = {
            pool.submit(
                _query_xray_single_layer,
                sec,
                lbl,
                tp,
                flds,
                x,
                y,
                use_proxy_endpoint,
                timeout,
            ): idx
            for idx, (sec, lbl, tp, flds) in enumerate(XRAY_LAYERS)
        }
        for fut in as_completed(future_map):
            idx = future_map[fut]
            results_by_idx[idx] = fut.result()

    lot_geometry = None
    for idx in range(len(XRAY_LAYERS)):
        sec, item, geom = results_by_idx[idx]
        sections[sec].append(item)
        if geom is not None and lot_geometry is None:
            lot_geometry = geom

    return {
        "x": x,
        "y": y,
        "lot_geometry": lot_geometry,
        "sections": sections,
    }


def create_lot_highlight_layer(
    geojson_geom: dict,
    label: str = "Lote Consultado",
) -> Optional[QgsVectorLayer]:
    """Create a highlighted memory polygon layer from a GeoJSON Polygon/MultiPolygon."""
    if not isinstance(geojson_geom, dict):
        return None
    gtype = str(geojson_geom.get("type") or "")
    coords = geojson_geom.get("coordinates")
    if not coords:
        return None

    polygons = []
    if gtype == "Polygon":
        polygons = [coords]
    elif gtype == "MultiPolygon":
        polygons = coords
    else:
        return None

    layer = QgsVectorLayer(f"Polygon?crs={DEFAULT_CRS}", label, "memory")
    provider = layer.dataProvider()
    feats = []
    for poly_rings in polygons:
        qgs_rings = []
        for ring in poly_rings:
            qgs_rings.append([QgsPointXY(float(pt[0]), float(pt[1])) for pt in ring if len(pt) >= 2])
        if qgs_rings and qgs_rings[0]:
            feat = QgsFeature()
            feat.setGeometry(QgsGeometry.fromPolygonXY(qgs_rings))
            feats.append(feat)
    if not feats:
        return None

    provider.addFeatures(feats)
    layer.updateExtents()
    symbol = QgsFillSymbol.createSimple(
        {
            "color": "245,158,11,55",
            "outline_color": "#d97706",
            "outline_width": "1.1",
        }
    )
    if layer.renderer() is not None:
        layer.renderer().setSymbol(symbol)
    layer.triggerRepaint()
    return layer


def format_xray_report(
    xray: Dict[str, object],
    header_label: str = "",
    compact_pdf: bool = False,
) -> Tuple[str, str]:
    """Format Raio-X do Lote result as (plain_text, html_report)."""
    x = float(xray.get("x", 0.0))
    y = float(xray.get("y", 0.0))
    sections = xray.get("sections") or {}

    title = header_label or "Raio-X do Lote — IDE-BHGeo"
    plain_lines = [
        title,
        f"Coordenadas ({DEFAULT_CRS}): E={x:.2f}, N={y:.2f}",
        "",
    ]

    font_px = "8.5px" if compact_pdf else "10px"
    pad_cell = "1px 6px 1px 0" if compact_pdf else "1.5px 6px 1.5px 0"
    pad_val = "1px 0" if compact_pdf else "1.5px 0"
    label_w = "31%" if compact_pdf else "36%"
    sec_top = "3px" if compact_pdf else "5px"

    html_parts = [f'<div style="font-family:Segoe UI,sans-serif;font-size:{font_px};">']
    if not compact_pdf:
        html_parts.extend(
            [
                f'<div style="font-weight:700;font-size:11px;color:#0f766e;">{html.escape(title)}</div>',
                f'<div style="color:#475569;margin-bottom:5px;">Coordenadas ({DEFAULT_CRS}): E={x:.2f}, N={y:.2f}</div>',
            ]
        )

    for sec_name, items in sections.items():
        plain_lines.append(f"=== {sec_name} ===")
        html_parts.append(
            f'<div style="font-weight:700;color:#1e293b;margin-top:{sec_top};'
            f'border-bottom:1px solid #cbd5e1;padding-bottom:1px;">{html.escape(sec_name)}</div>'
            '<table style="border-collapse:collapse;width:100%;margin-top:1px;">'
        )
        for item in items:
            lbl = str(item.get("label") or "")
            vals = item.get("values") or []
            err = str(item.get("error") or "")
            if err:
                val_txt = f"Erro na consulta ({err})"
                color = "#b91c1c"
            elif vals:
                val_txt = "; ".join(vals)
                color = "#0f172a"
            else:
                val_txt = "Sem incidência registrada"
                color = "#64748b"

            plain_lines.append(f"- {lbl}: {val_txt}")
            html_parts.append(
                f'<tr><td style="font-weight:600;padding:{pad_cell};color:#334155;'
                f'width:{label_w};vertical-align:top;">{html.escape(lbl)}:</td>'
                f'<td style="padding:{pad_val};color:{color};">{html.escape(val_txt)}</td></tr>'
            )
        plain_lines.append("")
        html_parts.append("</table>")

    html_parts.append("</div>")
    return "\n".join(plain_lines), "".join(html_parts)


def export_vector_clip(
    layer: QgsVectorLayer,
    extent: QgsRectangle,
    extent_crs: QgsCoordinateReferenceSystem,
    output_path: str,
    project: QgsProject,
) -> Tuple[bool, str]:
    """Export the active vector layer clipped to extent in GPKG, DXF, XLSX, or KML."""
    ext = os.path.splitext(output_path)[1].lower()
    driver_map = {
        ".gpkg": "GPKG",
        ".dxf": "DXF",
        ".xlsx": "XLSX",
        ".kml": "KML",
    }
    driver = driver_map.get(ext, "GPKG")

    clip_extent = QgsRectangle(extent)
    if extent_crs.isValid() and layer.crs().isValid() and extent_crs != layer.crs():
        xform = QgsCoordinateTransform(extent_crs, layer.crs(), project)
        clip_extent = xform.transformBoundingBox(clip_extent)

    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = driver
    options.fileEncoding = "UTF-8"
    options.filterExtent = clip_extent

    if driver == "DXF":
        options.skipAttributeCreation = True
    elif driver == "KML":
        wgs84 = QgsCoordinateReferenceSystem("EPSG:4326")
        if layer.crs().isValid() and layer.crs() != wgs84:
            options.ct = QgsCoordinateTransform(layer.crs(), wgs84, project)

    err_code, err_msg, *_ = QgsVectorFileWriter.writeAsVectorFormatV3(
        layer,
        output_path,
        project.transformContext(),
        options,
    )
    if err_code == QgsVectorFileWriter.WriterError.NoError:
        return True, output_path
    return False, err_msg or f"Erro ao exportar ({int(err_code)})"


def export_lot_dossier_pdf(
    project: QgsProject,
    xray: Dict[str, object],
    map_extent: QgsRectangle,
    map_crs: QgsCoordinateReferenceSystem,
    layers: list,
    output_path: str,
    header_label: str = "",
    buffer_summary: str = "",
) -> Tuple[bool, str]:
    """Generate an A4 Portrait executive PDF dossier for a consulted lot."""
    layout = QgsPrintLayout(project)
    layout.initializeDefaults()
    layout.setName("IDE-BHGeo Dossiê do Lote")

    page = layout.pageCollection().page(0)
    if page is not None:
        page.setPageSize("A4", QgsLayoutItemPage.Orientation.Portrait)

    # Header
    title_item = QgsLayoutItemLabel(layout)
    title_item.setText("DOSSIÊ TÉCNICO DO LOTE — BELO HORIZONTE")
    title_item.setFont(QFont("Segoe UI", 14, QFont.Weight.Bold))
    title_item.setFontColor(QColor("#0f766e"))
    title_item.attemptMove(QgsLayoutPoint(10, 8, QgsUnitTypes.LayoutUnit.LayoutMillimeters))
    title_item.attemptResize(QgsLayoutSize(190, 9, QgsUnitTypes.LayoutUnit.LayoutMillimeters))
    layout.addLayoutItem(title_item)

    now_str = datetime.datetime.now().strftime("%d/%m/%Y %H:%M")
    sub_text = f"{header_label or 'Consulta IDE-BHGeo'}  |  Emitido em {now_str}  |  SRC: {DEFAULT_CRS}"
    sub_item = QgsLayoutItemLabel(layout)
    sub_item.setText(sub_text)
    sub_item.setFont(QFont("Segoe UI", 9))
    sub_item.setFontColor(QColor("#475569"))
    sub_item.attemptMove(QgsLayoutPoint(10, 16, QgsUnitTypes.LayoutUnit.LayoutMillimeters))
    sub_item.attemptResize(QgsLayoutSize(190, 7, QgsUnitTypes.LayoutUnit.LayoutMillimeters))
    layout.addLayoutItem(sub_item)

    # Map frame (strictly bounded at y=23..103 mm)
    map_item = QgsLayoutItemMap(layout)
    map_item.setRect(20, 20, 20, 20)
    map_item.attemptMove(QgsLayoutPoint(10, 23, QgsUnitTypes.LayoutUnit.LayoutMillimeters))
    map_item.attemptResize(QgsLayoutSize(190, 80, QgsUnitTypes.LayoutUnit.LayoutMillimeters))
    if map_crs.isValid():
        map_item.setCrs(map_crs)
    map_item.zoomToExtent(map_extent)
    if layers:
        map_item.setLayers(layers)
    map_item.setBackgroundEnabled(True)
    map_item.setBackgroundColor(QColor("#f8fafc"))
    map_item.setFrameEnabled(True)
    layout.addLayoutItem(map_item)

    # Scale bar over map bottom-left (fitted cleanly in meters)
    scale_item = QgsLayoutItemScaleBar(layout)
    scale_item.setStyle("Single Box")
    scale_item.setLinkedMap(map_item)
    scale_item.setUnits(QgsUnitTypes.DistanceUnit.DistanceMeters)
    scale_item.setUnitLabel("m")
    scale_item.setSegmentSizeMode(QgsScaleBarSettings.SegmentSizeMode.FitWidth)
    scale_item.setMinimumBarWidth(25)
    scale_item.setMaximumBarWidth(55)
    scale_item.setNumberOfSegments(2)
    scale_item.setNumberOfSegmentsLeft(0)
    scale_item.setBackgroundEnabled(True)
    scale_item.setBackgroundColor(QColor(255, 255, 255, 215))
    scale_item.update()
    scale_item.attemptMove(QgsLayoutPoint(13, 92, QgsUnitTypes.LayoutUnit.LayoutMillimeters))
    layout.addLayoutItem(scale_item)

    # North arrow over map top-right
    north_item = QgsLayoutItemPicture(layout)
    north_item.setPicturePath(":/images/north_arrows/layout_default_north_arrow.svg")
    north_item.attemptMove(QgsLayoutPoint(184, 26, QgsUnitTypes.LayoutUnit.LayoutMillimeters))
    north_item.attemptResize(QgsLayoutSize(12, 15, QgsUnitTypes.LayoutUnit.LayoutMillimeters))
    layout.addLayoutItem(north_item)

    # Technical HTML report box (y=106..282 mm, opaque white background)
    _, html_body = format_xray_report(xray, header_label=header_label, compact_pdf=True)
    if buffer_summary and "Total encontrado:" in buffer_summary:
        html_body += (
            '<div style="font-family:Segoe UI,sans-serif;font-size:8.5px;margin-top:4px;'
            'padding-top:2px;border-top:1px solid #cbd5e1;">'
            '<b>Entorno analisado:</b> ' + html.escape(buffer_summary) + '</div>'
        )

    report_item = QgsLayoutItemLabel(layout)
    report_item.setMode(QgsLayoutItemLabel.Mode.ModeHtml)
    report_item.setText(html_body)
    report_item.setMarginX(2.5)
    report_item.setMarginY(2.0)
    report_item.setBackgroundEnabled(True)
    report_item.setBackgroundColor(QColor("#ffffff"))
    report_item.setFrameEnabled(True)
    report_item.attemptMove(QgsLayoutPoint(10, 106, QgsUnitTypes.LayoutUnit.LayoutMillimeters))
    report_item.attemptResize(QgsLayoutSize(190, 176, QgsUnitTypes.LayoutUnit.LayoutMillimeters))
    layout.addLayoutItem(report_item)

    # Footer (strictly below report box at y=285..291 mm)
    footer_item = QgsLayoutItemLabel(layout)
    footer_item.setText("Fonte: IDE-BHGeo / Prefeitura de Belo Horizonte (CC BY)  |  Gerado via IDE-BHGeo Browser (QGIS)")
    footer_item.setFont(QFont("Segoe UI", 8))
    footer_item.setFontColor(QColor("#64748b"))
    footer_item.attemptMove(QgsLayoutPoint(10, 285, QgsUnitTypes.LayoutUnit.LayoutMillimeters))
    footer_item.attemptResize(QgsLayoutSize(190, 6, QgsUnitTypes.LayoutUnit.LayoutMillimeters))
    layout.addLayoutItem(footer_item)

    exporter = QgsLayoutExporter(layout)
    res = exporter.exportToPdf(output_path, QgsLayoutExporter.PdfExportSettings())
    if res == QgsLayoutExporter.ExportResult.Success:
        return True, output_path
    return False, f"Falha ao gerar Dossiê PDF (código {int(res)})."

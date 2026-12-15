"""HTTP/OGC client for BHMap / IDE-BHGeo and Geocoder PBH."""

from __future__ import annotations

import html
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

DEFAULT_CRS = "EPSG:31983"
BH_EXTENT = (597047.388, 7780676.822, 620699.397, 7813928.383)

METACAMADA_URL = "https://bhmap.pbh.gov.br/v2/api/metacamada/contexto/idebhgeo"
PROXY_WMS_URL = "https://bhmap.pbh.gov.br/v2/api/idebhgeo/wms"
PROXY_WFS_URL = "https://bhmap.pbh.gov.br/v2/api/idebhgeo/wfs"
GEOSERVER_IDE_WMS_URL = "https://geoservicos.pbh.gov.br/geoserver/ide_bhgeo/wms"
GEOSERVER_IDE_WFS_URL = "https://geoservicos.pbh.gov.br/geoserver/ide_bhgeo/wfs"
GEOSERVER_WMS_CAPS_URL = (
    "https://geoservicos.pbh.gov.br/geoserver/ide_bhgeo/ows"
    "?service=WMS&request=GetCapabilities"
)
GEOCODER_ADDRESS_URL = "https://geocoder.pbh.gov.br/geocoder/v2/address"
STREETS_XYZ_URI = "type=xyz&url=https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/%7Bz%7D/%7By%7D/%7Bx%7D&zmax=19&zmin=0"
ESRI_SAT_XYZ_URI = "type=xyz&url=https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/%7Bz%7D/%7By%7D/%7Bx%7D&zmax=19&zmin=0"

_USER_AGENT = "QGIS-IDE-BHGeo-Browser/1.0"
_WKT_POINT_RE = re.compile(r"POINT\s*\(\s*([-+]?\d+(?:\.\d+)?)\s+([-+]?\d+(?:\.\d+)?)\s*\)", re.IGNORECASE)


@dataclass
class BhgeoLayer:
    """Represents a layer entry from BHMap metacamada."""

    id: str
    display_name: str
    category: str
    private: bool
    wms_name: str = ""
    wms_url: str = ""
    wms_tiled: bool = True
    wms_base_layer: bool = False
    wfs_typename: str = ""
    wfs_workspace: str = ""
    wfs_url: str = ""
    wfs_geom: str = ""
    attributes: Dict[str, str] = field(default_factory=dict)

    @property
    def full_wfs_typename(self) -> str:
        """Return workspace-qualified WFS typename."""
        if not self.wfs_typename:
            return ""
        if ":" in self.wfs_typename or not self.wfs_workspace:
            return self.wfs_typename
        return f"{self.wfs_workspace}:{self.wfs_typename}"

    @property
    def has_wms(self) -> bool:
        return bool(self.wms_name)

    @property
    def has_wfs(self) -> bool:
        return bool(self.wfs_typename)

    @property
    def services_label(self) -> str:
        parts = []
        if self.has_wms:
            parts.append("WMS")
        if self.has_wfs:
            parts.append("WFS")
        return " / ".join(parts) if parts else "-"


@dataclass
class GeocoderResult:
    """Represents a geocoded address from PBH Geocoder v2."""

    label: str
    logradouro: str
    numero: str
    bairro: str
    cep: str
    regional: str
    x: float
    y: float


def _build_opener() -> urllib.request.OpenerDirector:
    """Build urllib opener respecting QGIS proxy settings when available."""
    try:
        from qgis.PyQt.QtCore import QSettings

        settings = QSettings()
        enabled = settings.value("proxy/proxyEnabled", False, type=bool)
        if enabled:
            host = (settings.value("proxy/proxyHost", "", type=str) or "").strip()
            port = (settings.value("proxy/proxyPort", "", type=str) or "").strip()
            user = (settings.value("proxy/proxyUser", "", type=str) or "").strip()
            password = (settings.value("proxy/proxyPassword", "", type=str) or "").strip()
            if host:
                netloc = f"{host}:{port}" if port else host
                if user:
                    auth = f"{urllib.parse.quote(user)}:{urllib.parse.quote(password)}@"
                    proxy_url = f"http://{auth}{netloc}"
                else:
                    proxy_url = f"http://{netloc}"
                handler = urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url})
                return urllib.request.build_opener(handler)
    except Exception:
        pass
    return urllib.request.build_opener()


def _http_get_bytes(url: str, timeout: int = 20) -> bytes:
    """Perform an HTTP GET returning raw bytes with QGIS proxy support."""
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    opener = _build_opener()
    with opener.open(req, timeout=timeout) as resp:
        return resp.read()


def _decode_json_bytes(raw: bytes) -> object:
    """Decode JSON bytes strictly as UTF-8 first (PBH omits charset header)."""
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("latin-1", errors="replace")
    return json.loads(text)


def _parse_metacamada_items(raw_items: list) -> List[BhgeoLayer]:
    """Parse raw metacamada JSON list into BhgeoLayer instances."""
    layers: List[BhgeoLayer] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        servicos = item.get("servicos") or {}
        wms = servicos.get("wms") or {}
        wfs = servicos.get("wfs") or {}
        attrs = wfs.get("attributes") if isinstance(wfs.get("attributes"), dict) else {}

        layer = BhgeoLayer(
            id=str(item.get("id") or ""),
            display_name=str(item.get("display_name") or item.get("id") or "Sem nome"),
            category=str(item.get("categ") or "Sem categoria"),
            private=bool(item.get("privado", False)),
            wms_name=str(wms.get("name") or ""),
            wms_url=str(wms.get("url") or ""),
            wms_tiled=bool(wms.get("tiled", True)),
            wms_base_layer=bool(wms.get("base_layer", False)),
            wfs_typename=str(wfs.get("typename") or ""),
            wfs_workspace=str(wfs.get("workspace") or ""),
            wfs_url=str(wfs.get("url") or ""),
            wfs_geom=str(wfs.get("geom") or ""),
            attributes={str(k): str(v) for k, v in attrs.items()},
        )
        if layer.has_wms or layer.has_wfs:
            layers.append(layer)
    return layers


def fetch_catalog(
    cache_path: Optional[str] = None,
    force_refresh: bool = False,
    timeout: int = 25,
) -> Tuple[List[BhgeoLayer], str]:
    """Fetch BHMap layer catalog from metacamada API with local JSON cache fallback."""
    if not force_refresh and cache_path and os.path.isfile(cache_path):
        try:
            with open(cache_path, "rb") as fh:
                data = _decode_json_bytes(fh.read())
            if isinstance(data, list) and data:
                return _parse_metacamada_items(data), "cache"
        except Exception:
            pass

    try:
        raw = _http_get_bytes(METACAMADA_URL, timeout=timeout)
        data = _decode_json_bytes(raw)
        if not isinstance(data, list):
            raise ValueError("Resposta inesperada da API metacamada (esperado JSON list).")
        if cache_path:
            os.makedirs(os.path.dirname(cache_path), exist_ok=True)
            tmp_path = f"{cache_path}.tmp"
            with open(tmp_path, "wb") as fh:
                fh.write(raw)
            os.replace(tmp_path, cache_path)
        return _parse_metacamada_items(data), "online"
    except Exception:
        if cache_path and os.path.isfile(cache_path):
            with open(cache_path, "rb") as fh:
                data = _decode_json_bytes(fh.read())
            if isinstance(data, list):
                return _parse_metacamada_items(data), "cache_fallback"
        raise


def check_service_health(use_proxy_endpoint: bool = False, timeout: int = 6) -> Tuple[bool, str]:
    """Check whether BHMap WMS GetCapabilities responds with HTTP 200."""
    url = (
        f"{PROXY_WMS_URL}?service=WMS&request=GetCapabilities"
        if use_proxy_endpoint
        else GEOSERVER_WMS_CAPS_URL
    )
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    opener = _build_opener()
    try:
        with opener.open(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 200)
            if 200 <= status < 300:
                return True, f"Online (HTTP {status})"
            return False, f"Indisponível (HTTP {status})"
    except urllib.error.HTTPError as exc:
        return False, f"Indisponível (HTTP {exc.code})"
    except Exception as exc:
        return False, f"Indisponível ({type(exc).__name__})"


def search_address(
    logradouro: str,
    numero: str = "",
    bairro: str = "",
    timeout: int = 15,
) -> List[GeocoderResult]:
    """Query PBH Geocoder v2 for an address and return EPSG:31983 coordinates."""
    street = (logradouro or "").strip()
    if not street:
        return []

    params = {"logradouro": street}
    if (numero or "").strip():
        params["numero"] = numero.strip()
    if (bairro or "").strip():
        params["bairro"] = bairro.strip()

    url = f"{GEOCODER_ADDRESS_URL}?{urllib.parse.urlencode(params)}"
    raw = _http_get_bytes(url, timeout=timeout)
    payload = _decode_json_bytes(raw)
    if not isinstance(payload, dict) or payload.get("status") != "ok":
        return []

    results: List[GeocoderResult] = []
    for item in payload.get("endereco") or []:
        if not isinstance(item, dict):
            continue
        wkt = str(item.get("wkt") or "")
        match = _WKT_POINT_RE.search(wkt)
        if not match:
            continue
        x = float(match.group(1))
        y = float(match.group(2))

        tipo = str(item.get("tipologradouro") or "").strip()
        nome = str(item.get("nomelogradouro") or "").strip()
        num = str(item.get("numero") or "").strip()
        letra = str(item.get("letra") or "").strip()
        bairropop = str(item.get("bairropopular") or "").strip()
        cep = str(item.get("cep") or "").strip()
        regional = str(item.get("nomeregional") or "").strip()

        full_num = f"{num}{letra}".strip()
        street_part = " ".join(p for p in (tipo, nome) if p)
        if full_num:
            street_part = f"{street_part}, {full_num}"
        extra_parts = [p for p in (bairropop, f"CEP {cep}" if cep else "", regional) if p]
        label = f"{street_part} — {' | '.join(extra_parts)}" if extra_parts else street_part

        results.append(
            GeocoderResult(
                label=label,
                logradouro=f"{tipo} {nome}".strip(),
                numero=full_num,
                bairro=bairropop,
                cep=cep,
                regional=regional,
                x=x,
                y=y,
            )
        )
    return results


def _normalize_direct_url(raw_url: str, service: str) -> str:
    """Prefer workspace-scoped ide_bhgeo endpoint over hanging geowebcache or root ows."""
    url = (raw_url or "").strip().rstrip("/")
    lower = url.lower()
    if (
        not url
        or "geowebcache" in lower
        or lower.endswith("/geoserver/wms")
        or lower.endswith("/geoserver/wfs")
    ):
        return GEOSERVER_IDE_WMS_URL if service == "wms" else GEOSERVER_IDE_WFS_URL
    return raw_url


def build_wms_uri(
    layer: BhgeoLayer,
    use_proxy_endpoint: bool = False,
    crs: str = DEFAULT_CRS,
) -> str:
    """Build a QGIS WMS data source URI for the given layer."""
    if not layer.wms_name:
        raise ValueError(f"Camada '{layer.display_name}' não possui serviço WMS.")
    base_url = (
        PROXY_WMS_URL
        if use_proxy_endpoint
        else _normalize_direct_url(layer.wms_url, "wms")
    )
    layer_name = layer.wms_name
    if "/ide_bhgeo/" in base_url.lower() and layer_name.lower().startswith("ide_bhgeo:"):
        layer_name = layer_name.split(":", 1)[1]
    params = {
        "contextualWMSLegend": "0",
        "crs": crs,
        "dpiMode": "7",
        "format": "image/png",
        "layers": layer_name,
        "styles": "",
        "url": base_url,
    }
    return urllib.parse.urlencode(params)


def build_wfs_uri(
    layer: BhgeoLayer,
    use_proxy_endpoint: bool = False,
    restrict_to_bbox: bool = True,
    crs: str = DEFAULT_CRS,
) -> str:
    """Build a QGIS WFS 2.0.0 data source URI for the given layer."""
    typename = layer.full_wfs_typename
    if not typename:
        raise ValueError(f"Camada '{layer.display_name}' não possui serviço WFS.")
    base_url = (
        PROXY_WFS_URL
        if use_proxy_endpoint
        else _normalize_direct_url(layer.wfs_url, "wfs")
    )
    bbox_flag = "1" if restrict_to_bbox else "0"
    return (
        f"pagingEnabled='true' "
        f"preferCoordinatesForWfsT11='false' "
        f"restrictToRequestBBOX='{bbox_flag}' "
        f"srsname='{crs}' "
        f"typename='{typename}' "
        f"url='{base_url}' "
        f"version='2.0.0'"
    )


_PRIORITY_KEYWORDS = (
    "nome",
    "tipo",
    "logradouro",
    "numero",
    "complemento",
    "bairro",
    "cep",
    "regional",
    "situacao",
    "endereco",
)


def _attr_priority(label: str, field_name: str) -> Tuple[int, str]:
    text = f"{label} {field_name}".lower()
    for idx, kw in enumerate(_PRIORITY_KEYWORDS):
        if kw in text:
            return idx, label.lower()
    return len(_PRIORITY_KEYWORDS), label.lower()


def build_map_tip_html(
    layer: BhgeoLayer,
    available_fields: Optional[List[str]] = None,
) -> str:
    """Build a QGIS Map Tip HTML card prioritizing address and name fields."""
    fields_list = available_fields or []
    field_lookup = {f.lower(): f for f in fields_list}

    selected_pairs: List[Tuple[str, str]] = []
    seen_fields = set()

    if layer.attributes:
        ordered = sorted(
            layer.attributes.items(),
            key=lambda kv: _attr_priority(kv[0], kv[1]),
        )
        for label, raw_field in ordered:
            real_field = field_lookup.get(raw_field.lower(), raw_field if not fields_list else "")
            if not real_field or real_field.lower() in seen_fields:
                continue
            seen_fields.add(real_field.lower())
            selected_pairs.append((label, real_field))
            if len(selected_pairs) >= 8:
                break

    if not selected_pairs and fields_list:
        for f in fields_list:
            if f.lower() in ("geom", "geometria", "geometry", "the_geom"):
                continue
            selected_pairs.append((f, f))
            if len(selected_pairs) >= 6:
                break

    rows_html = []
    for label, field_name in selected_pairs:
        safe_label = html.escape(label)
        safe_field = field_name.replace('"', '""')
        rows_html.append(
            f'<tr><td style="font-weight:600;padding:2px 8px 2px 0;color:#334155;'
            f'vertical-align:top;">{safe_label}:</td>'
            f'<td style="padding:2px 0;color:#0f172a;">[% coalesce("{safe_field}", \'-\') %]</td></tr>'
        )

    title_html = html.escape(layer.display_name)
    body = "".join(rows_html) if rows_html else '<tr><td>Sem atributos disponíveis</td></tr>'
    return (
        f'<div style="font-family:Segoe UI,sans-serif;font-size:12px;max-width:360px;">'
        f'<div style="font-weight:700;color:#0f766e;margin-bottom:4px;'
        f'border-bottom:1px solid #cbd5e1;padding-bottom:3px;">{title_html}</div>'
        f'<table style="border-collapse:collapse;">{body}</table>'
        f'</div>'
    )

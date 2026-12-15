"""Dockable widget for browsing IDE-BHGeo layers, geocoding, and quick filters."""

from __future__ import annotations

import json
import logging
import os
from typing import Dict, List, Optional

_LOGGER = logging.getLogger(__name__)

from qgis.PyQt.QtCore import QThread, Qt, pyqtSignal
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDockWidget,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)
from qgis.core import (
    Qgis,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsPointXY,
    QgsProject,
    QgsRasterLayer,
    QgsRectangle,
    QgsVectorFileWriter,
    QgsVectorLayer,
)
from qgis.gui import QgsMapToolEmitPoint, QgsVertexMarker

from .pbh_client import (
    BH_EXTENT,
    DEFAULT_CRS,
    ESRI_SAT_XYZ_URI,
    GEOSERVER_IDE_WMS_URL,
    STREETS_XYZ_URI,
    BhgeoLayer,
    GeocoderResult,
    build_map_tip_html,
    build_wfs_uri,
    build_wms_uri,
    check_service_health,
    fetch_catalog,
    reverse_geocode,
    search_address,
)
from .tools import (
    DEFAULT_BUFFER_TARGETS,
    auto_style_vector_layer,
    create_buffer_layer,
    create_lot_highlight_layer,
    export_buffer_results_csv,
    export_lot_dossier_pdf,
    export_quick_layout,
    export_vector_clip,
    format_xray_report,
    query_lot_by_code,
    query_wfs_within_radius,
    run_lot_xray,
)


class CatalogWorker(QThread):
    """Background worker to load BHMap metacamada catalog."""

    finished_ok = pyqtSignal(list, str)
    failed = pyqtSignal(str)

    def __init__(self, cache_path: str, force_refresh: bool = False):
        super().__init__()
        self.cache_path = cache_path
        self.force_refresh = force_refresh

    def run(self) -> None:
        try:
            layers, source = fetch_catalog(
                cache_path=self.cache_path,
                force_refresh=self.force_refresh,
            )
            self.finished_ok.emit(layers, source)
        except Exception as exc:
            self.failed.emit(str(exc))


class ReverseGeocodeWorker(QThread):
    """Background worker to reverse geocode a map-clicked coordinate."""

    finished_ok = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, x_31983: float, y_31983: float, lon_4326: float, lat_4326: float):
        super().__init__()
        self.x_31983 = x_31983
        self.y_31983 = y_31983
        self.lon_4326 = lon_4326
        self.lat_4326 = lat_4326

    def run(self) -> None:
        try:
            res = reverse_geocode(self.x_31983, self.y_31983, self.lon_4326, self.lat_4326)
            self.finished_ok.emit(res)
        except Exception as exc:
            self.failed.emit(str(exc))


class HealthWorker(QThread):
    """Background worker to test PBH WMS GetCapabilities."""

    finished_ok = pyqtSignal(bool, str)

    def __init__(self, use_proxy_endpoint: bool):
        super().__init__()
        self.use_proxy_endpoint = use_proxy_endpoint

    def run(self) -> None:
        ok, msg = check_service_health(use_proxy_endpoint=self.use_proxy_endpoint)
        self.finished_ok.emit(ok, msg)


class GeocoderWorker(QThread):
    """Background worker to query PBH Geocoder v2."""

    finished_ok = pyqtSignal(list)
    failed = pyqtSignal(str)

    def __init__(self, logradouro: str, numero: str, bairro: str):
        super().__init__()
        self.logradouro = logradouro
        self.numero = numero
        self.bairro = bairro

    def run(self) -> None:
        try:
            results = search_address(self.logradouro, self.numero, self.bairro)
            self.finished_ok.emit(results)
        except Exception as exc:
            self.failed.emit(str(exc))


class ReverseGeocodeWorker(QThread):
    """Background worker to reverse geocode a map-clicked coordinate."""

    finished_ok = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, x_31983: float, y_31983: float, lon_4326: float, lat_4326: float):
        super().__init__()
        self.x_31983 = x_31983
        self.y_31983 = y_31983
        self.lon_4326 = lon_4326
        self.lat_4326 = lat_4326

    def run(self) -> None:
        try:
            res = reverse_geocode(self.x_31983, self.y_31983, self.lon_4326, self.lat_4326)
            self.finished_ok.emit(res)
        except Exception as exc:
            self.failed.emit(str(exc))


class BufferAnalysisWorker(QThread):
    """Background worker to query multiple BHMap WFS layers within a radius."""

    finished_ok = pyqtSignal(list, dict)
    failed = pyqtSignal(str)

    def __init__(
        self,
        targets: list,
        center_x: float,
        center_y: float,
        radius_m: float,
        use_proxy_endpoint: bool,
    ):
        super().__init__()
        self.targets = targets
        self.center_x = center_x
        self.center_y = center_y
        self.radius_m = radius_m
        self.use_proxy_endpoint = use_proxy_endpoint

    def run(self) -> None:
        all_rows = []
        counts = {}
        try:
            for label, typename in self.targets:
                rows = query_wfs_within_radius(
                    typename=typename,
                    display_name=label,
                    center_x=self.center_x,
                    center_y=self.center_y,
                    radius_m=self.radius_m,
                    use_proxy_endpoint=self.use_proxy_endpoint,
                )
                counts[label] = len(rows)
                all_rows.extend(rows)
            all_rows.sort(key=lambda r: float(r["distance_m"]))
            self.finished_ok.emit(all_rows, counts)
        except Exception as exc:
            self.failed.emit(str(exc))


class ReverseGeocodeWorker(QThread):
    """Background worker to reverse geocode a map-clicked coordinate."""

    finished_ok = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, x_31983: float, y_31983: float, lon_4326: float, lat_4326: float):
        super().__init__()
        self.x_31983 = x_31983
        self.y_31983 = y_31983
        self.lon_4326 = lon_4326
        self.lat_4326 = lat_4326

    def run(self) -> None:
        try:
            res = reverse_geocode(self.x_31983, self.y_31983, self.lon_4326, self.lat_4326)
            self.finished_ok.emit(res)
        except Exception as exc:
            self.failed.emit(str(exc))


class LotXrayWorker(QThread):
    """Background worker to run Raio-X do Lote by coordinates or NULOTCTM code."""

    finished_ok = pyqtSignal(dict, str)
    failed = pyqtSignal(str)

    def __init__(
        self,
        use_proxy_endpoint: bool,
        x: Optional[float] = None,
        y: Optional[float] = None,
        lot_code: str = "",
        header_label: str = "",
    ):
        super().__init__()
        self.use_proxy_endpoint = use_proxy_endpoint
        self.x = x
        self.y = y
        self.lot_code = lot_code
        self.header_label = header_label

    def run(self) -> None:
        try:
            cx, cy = self.x, self.y
            label = self.header_label
            if self.lot_code:
                lot_info = query_lot_by_code(
                    self.lot_code,
                    use_proxy_endpoint=self.use_proxy_endpoint,
                )
                if not lot_info:
                    self.failed.emit(f"Nenhum lote encontrado para o código '{self.lot_code}'.")
                    return
                cx = float(lot_info["x"])
                cy = float(lot_info["y"])
                if not label:
                    label = f"Raio-X do Lote — Cód. {self.lot_code}"

            if cx is None or cy is None:
                self.failed.emit("Coordenadas inválidas para o Raio-X.")
                return

            xray = run_lot_xray(cx, cy, use_proxy_endpoint=self.use_proxy_endpoint)
            self.finished_ok.emit(xray, label)
        except Exception as exc:
            self.failed.emit(str(exc))


class ReverseGeocodeWorker(QThread):
    """Background worker to reverse geocode a map-clicked coordinate."""

    finished_ok = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, x_31983: float, y_31983: float, lon_4326: float, lat_4326: float):
        super().__init__()
        self.x_31983 = x_31983
        self.y_31983 = y_31983
        self.lon_4326 = lon_4326
        self.lat_4326 = lat_4326

    def run(self) -> None:
        try:
            res = reverse_geocode(self.x_31983, self.y_31983, self.lon_4326, self.lat_4326)
            self.finished_ok.emit(res)
        except Exception as exc:
            self.failed.emit(str(exc))


class IdeBhgeoDockWidget(QDockWidget):
    """Main dock widget for the IDE-BHGeo Browser plugin."""

    def __init__(self, iface, plugin_dir: str, parent=None):
        super().__init__("IDE-BHGeo Browser", parent)
        self.iface = iface
        self.plugin_dir = plugin_dir
        self.cache_dir = os.path.join(plugin_dir, "cache")
        self.catalog_cache_path = os.path.join(self.cache_dir, "metacamada_idebhgeo.json")
        self.presets_path = os.path.join(self.cache_dir, "filter_presets.json")

        self._all_layers: List[BhgeoLayer] = []
        self._filtered_layers: List[BhgeoLayer] = []
        self._geocoder_results: List[GeocoderResult] = []
        self._buffer_results: List[dict] = []
        self._buffer_checks: List[tuple] = []
        self._xray_plain_text: str = ""
        self._xray_html_text: str = ""
        self._last_xray: Optional[dict] = None
        self._last_xray_header: str = ""
        self._xray_map_tool: Optional[QgsMapToolEmitPoint] = None
        self._addr_map_tool: Optional[QgsMapToolEmitPoint] = None
        self._prev_map_tool = None
        self._presets: Dict[str, str] = {}
        self._workers: List[QThread] = []
        self._marker: Optional[QgsVertexMarker] = None

        self.setObjectName("IdeBhgeoDockWidget")
        self._build_ui()
        self._load_presets()
        self._connect_signals()
        self._refresh_active_layer_label()
        self.load_catalog(force_refresh=False)
        self.check_health()

    def _build_ui(self) -> None:
        container = QWidget(self)
        root = QVBoxLayout(container)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        # Top status & endpoint bar
        status_row = QHBoxLayout()
        self.lbl_status = QLabel("Status: verificando...")
        self.btn_test_health = QPushButton("Testar")
        self.btn_refresh_catalog = QPushButton("Atualizar Catálogo")
        status_row.addWidget(self.lbl_status, 1)
        status_row.addWidget(self.btn_test_health)
        status_row.addWidget(self.btn_refresh_catalog)
        root.addLayout(status_row)

        endpoint_row = QHBoxLayout()
        endpoint_row.addWidget(QLabel("Endpoint:"))
        self.cmb_endpoint = QComboBox()
        self.cmb_endpoint.addItem("GeoServer Direto (geoservicos.pbh.gov.br)", False)
        self.cmb_endpoint.addItem("Proxy BHMap (bhmap.pbh.gov.br)", True)
        endpoint_row.addWidget(self.cmb_endpoint, 1)
        root.addLayout(endpoint_row)

        # Tabs
        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_catalog_tab(), "Camadas")
        self.tabs.addTab(self._build_geocoder_tab(), "Endereços")
        self.tabs.addTab(self._build_xray_tab(), "Raio-X Lote")
        self.tabs.addTab(self._build_filters_tab(), "Filtros")
        self.tabs.addTab(self._build_style_layout_tab(), "Estilo & Prancha")
        root.addWidget(self.tabs, 1)

        self.setWidget(container)

    def _build_catalog_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(4, 6, 4, 4)
        layout.setSpacing(6)

        filter_row = QHBoxLayout()
        self.txt_search_layer = QLineEdit()
        self.txt_search_layer.setPlaceholderText("Filtrar por nome, categoria ou typename...")
        self.txt_search_layer.setClearButtonEnabled(True)
        filter_row.addWidget(self.txt_search_layer, 1)
        layout.addLayout(filter_row)

        cat_row = QHBoxLayout()
        self.cmb_category = QComboBox()
        self.cmb_category.addItem("Todas as categorias", "")
        self.chk_hide_private = QCheckBox("Ocultar privadas")
        self.chk_hide_private.setChecked(True)
        cat_row.addWidget(self.cmb_category, 1)
        cat_row.addWidget(self.chk_hide_private)
        layout.addLayout(cat_row)

        self.tbl_layers = QTableWidget(0, 3)
        self.tbl_layers.setHorizontalHeaderLabels(["Camada", "Categoria", "Serviços"])
        self.tbl_layers.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl_layers.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tbl_layers.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tbl_layers.setSortingEnabled(False)
        self.tbl_layers.verticalHeader().setVisible(False)
        header = self.tbl_layers.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        self.tbl_layers.setColumnWidth(1, 130)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(self.tbl_layers, 1)

        self.lbl_count = QLabel("0 camadas exibidas")
        layout.addWidget(self.lbl_count)

        self.txt_meta = QTextEdit()
        self.txt_meta.setReadOnly(True)
        self.txt_meta.setMaximumHeight(95)
        self.txt_meta.setPlaceholderText("Selecione uma camada para ver os metadados e atributos...")
        layout.addWidget(self.txt_meta)

        self.chk_bbox_only = QCheckBox("WFS: apenas área visível (recomendado)")
        self.chk_bbox_only.setChecked(True)
        layout.addWidget(self.chk_bbox_only)

        basemap_row = QHBoxLayout()
        self.btn_add_basemap = QPushButton("+ Mapa Base BH")
        self.btn_add_streets = QPushButton("+ Mapa Ruas")
        self.btn_add_sat = QPushButton("+ Satélite (Esri)")
        basemap_row.addWidget(self.btn_add_basemap)
        basemap_row.addWidget(self.btn_add_streets)
        basemap_row.addWidget(self.btn_add_sat)
        layout.addLayout(basemap_row)

        btn_row1 = QHBoxLayout()
        self.btn_add_wms = QPushButton("+ Adicionar WMS")
        self.btn_add_wfs = QPushButton("+ Adicionar WFS")
        btn_row1.addWidget(self.btn_add_wms)
        btn_row1.addWidget(self.btn_add_wfs)
        layout.addLayout(btn_row1)

        self.btn_export_gpkg = QPushButton("Exportar Recorte (GPKG / DXF / XLSX / KML)")
        layout.addWidget(self.btn_export_gpkg)

        return tab

    def _build_geocoder_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(4, 6, 4, 4)
        layout.setSpacing(6)

        self.btn_pick_addr_map = QPushButton("Clicar no Mapa (Pegar Endereço)")
        self.btn_pick_addr_map.setCheckable(True)
        layout.addWidget(self.btn_pick_addr_map)

        form = QFormLayout()
        self.txt_logradouro = QLineEdit()
        self.txt_logradouro.setPlaceholderText("Ex.: Afonso Pena")
        self.txt_numero = QLineEdit()
        self.txt_numero.setPlaceholderText("Opcional (ex.: 1212)")
        self.txt_bairro = QLineEdit()
        self.txt_bairro.setPlaceholderText("Opcional (ex.: Centro)")
        form.addRow("Logradouro:", self.txt_logradouro)
        form.addRow("Número:", self.txt_numero)
        form.addRow("Bairro:", self.txt_bairro)
        layout.addLayout(form)

        search_row = QHBoxLayout()
        self.btn_geocode = QPushButton("Buscar Endereço (PBH)")
        self.btn_clear_marker = QPushButton("Limpar Marcador")
        search_row.addWidget(self.btn_geocode, 1)
        search_row.addWidget(self.btn_clear_marker)
        layout.addLayout(search_row)

        self.lst_geocode = QListWidget()
        self.lst_geocode.setMaximumHeight(95)
        layout.addWidget(self.lst_geocode)

        self.btn_zoom_geocode = QPushButton("Ir para o Local Selecionado")
        layout.addWidget(self.btn_zoom_geocode)

        # Radius / Buffer analysis section
        grp_buf = QGroupBox("Análise de Entorno por Raio")
        buf_layout = QVBoxLayout(grp_buf)
        buf_layout.setContentsMargins(6, 8, 6, 6)
        buf_layout.setSpacing(4)

        radius_row = QHBoxLayout()
        radius_row.addWidget(QLabel("Raio:"))
        self.cmb_radius = QComboBox()
        for meters in (300, 500, 1000, 2000):
            self.cmb_radius.addItem(f"{meters} m", meters)
        self.cmb_radius.setCurrentIndex(1)
        self.btn_run_buffer = QPushButton("Analisar Entorno")
        self.btn_export_buffer_csv = QPushButton("Exportar CSV")
        self.btn_export_buffer_csv.setEnabled(False)
        radius_row.addWidget(self.cmb_radius)
        radius_row.addWidget(self.btn_run_buffer, 1)
        radius_row.addWidget(self.btn_export_buffer_csv)
        buf_layout.addLayout(radius_row)

        grid = QGridLayout()
        grid.setSpacing(2)
        self._buffer_checks = []
        for idx, (label, typename, default_on) in enumerate(DEFAULT_BUFFER_TARGETS):
            chk = QCheckBox(label)
            chk.setChecked(default_on)
            grid.addWidget(chk, idx // 2, idx % 2)
            self._buffer_checks.append((chk, label, typename))
        buf_layout.addLayout(grid)

        self.lbl_buffer_summary = QLabel("Selecione um endereço (ou use o centro do mapa) e clique em Analisar Entorno.")
        self.lbl_buffer_summary.setWordWrap(True)
        buf_layout.addWidget(self.lbl_buffer_summary)

        self.tbl_buffer = QTableWidget(0, 3)
        self.tbl_buffer.setHorizontalHeaderLabels(["Categoria", "Nome / Endereço", "Dist. (m)"])
        self.tbl_buffer.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl_buffer.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tbl_buffer.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tbl_buffer.verticalHeader().setVisible(False)
        b_header = self.tbl_buffer.horizontalHeader()
        b_header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        b_header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        b_header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        buf_layout.addWidget(self.tbl_buffer, 1)

        layout.addWidget(grp_buf, 1)
        return tab

    def _build_filters_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(4, 6, 4, 4)
        layout.setSpacing(6)

        active_row = QHBoxLayout()
        self.lbl_active_layer = QLabel("Camada ativa: nenhuma")
        self.btn_sync_active = QPushButton("Sincronizar")
        active_row.addWidget(self.lbl_active_layer, 1)
        active_row.addWidget(self.btn_sync_active)
        layout.addLayout(active_row)

        layout.addWidget(QLabel("Expressão de filtro (subsetString / SQL):"))
        self.txt_subset = QTextEdit()
        self.txt_subset.setMaximumHeight(85)
        self.txt_subset.setPlaceholderText("Ex.: NOME_BAIRRO_POPULAR = 'Centro'")
        layout.addWidget(self.txt_subset)

        apply_row = QHBoxLayout()
        self.btn_apply_filter = QPushButton("Aplicar Filtro")
        self.btn_clear_filter = QPushButton("Limpar Filtro")
        apply_row.addWidget(self.btn_apply_filter)
        apply_row.addWidget(self.btn_clear_filter)
        layout.addLayout(apply_row)

        layout.addWidget(QLabel("Presets salvos:"))
        self.lst_presets = QListWidget()
        layout.addWidget(self.lst_presets, 1)

        preset_row = QHBoxLayout()
        self.btn_save_preset = QPushButton("Salvar Preset")
        self.btn_apply_preset = QPushButton("Aplicar Preset")
        self.btn_delete_preset = QPushButton("Excluir")
        preset_row.addWidget(self.btn_save_preset)
        preset_row.addWidget(self.btn_apply_preset)
        preset_row.addWidget(self.btn_delete_preset)
        layout.addLayout(preset_row)
        return tab

    def _build_style_layout_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(4, 6, 4, 4)
        layout.setSpacing(8)

        # Auto-styling group
        grp_style = QGroupBox("Estilização Automática (WFS)")
        s_layout = QVBoxLayout(grp_style)
        self.lbl_style_layer = QLabel("Camada ativa: nenhuma")
        s_layout.addWidget(self.lbl_style_layer)

        field_row = QHBoxLayout()
        field_row.addWidget(QLabel("Campo:"))
        self.cmb_style_field = QComboBox()
        self.cmb_style_field.addItem("Automático (melhor atributo)", "")
        field_row.addWidget(self.cmb_style_field, 1)
        s_layout.addLayout(field_row)

        self.btn_auto_style = QPushButton("Categorizar Cores Automaticamente")
        s_layout.addWidget(self.btn_auto_style)
        layout.addWidget(grp_style)

        # Quick Layout export group
        grp_print = QGroupBox("Prancha Rápida (PDF / PNG)")
        p_layout = QFormLayout(grp_print)
        self.txt_layout_title = QLineEdit("Mapa Temático - Belo Horizonte")
        self.txt_layout_subtitle = QLineEdit("IDE-BHGeo / PBH")
        p_layout.addRow("Título:", self.txt_layout_title)
        p_layout.addRow("Subtítulo:", self.txt_layout_subtitle)

        export_row = QHBoxLayout()
        self.btn_export_pdf = QPushButton("Exportar Prancha PDF")
        self.btn_export_png = QPushButton("Exportar Imagem PNG")
        export_row.addWidget(self.btn_export_pdf)
        export_row.addWidget(self.btn_export_png)
        p_layout.addRow(export_row)

        layout.addWidget(grp_print)
        layout.addStretch(1)
        return tab

    def _build_xray_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(4, 6, 4, 4)
        layout.setSpacing(6)

        click_row = QHBoxLayout()
        self.btn_xray_map_click = QPushButton("Clicar no Mapa (Raio-X)")
        self.btn_xray_map_click.setCheckable(True)
        self.btn_xray_from_addr = QPushButton("Usar Endereço Selecionado")
        click_row.addWidget(self.btn_xray_map_click, 1)
        click_row.addWidget(self.btn_xray_from_addr, 1)
        layout.addLayout(click_row)

        code_row = QHBoxLayout()
        self.txt_xray_lot_code = QLineEdit()
        self.txt_xray_lot_code.setPlaceholderText("Código Lote CTM / IPTU (ex.: 0123456)")
        self.btn_xray_by_code = QPushButton("Buscar Lote")
        code_row.addWidget(self.txt_xray_lot_code, 1)
        code_row.addWidget(self.btn_xray_by_code)
        layout.addLayout(code_row)

        self.lbl_xray_status = QLabel("Clique no mapa, use um endereço ou informe o código do lote.")
        self.lbl_xray_status.setWordWrap(True)
        layout.addWidget(self.lbl_xray_status)

        self.txt_xray_report = QTextEdit()
        self.txt_xray_report.setReadOnly(True)
        self.txt_xray_report.setPlaceholderText(
            "O resumo consolidado (Lote, Zoneamento Lei 11.181, ADE, AEIS, Riscos e APP) aparecerá aqui..."
        )
        layout.addWidget(self.txt_xray_report, 1)

        out_row = QHBoxLayout()
        self.btn_xray_pdf = QPushButton("Gerar Dossiê PDF")
        self.btn_xray_copy = QPushButton("Copiar Resumo")
        self.btn_xray_export = QPushButton("Exportar (.html/.txt)")
        self.btn_xray_pdf.setEnabled(False)
        self.btn_xray_copy.setEnabled(False)
        self.btn_xray_export.setEnabled(False)
        out_row.addWidget(self.btn_xray_pdf)
        out_row.addWidget(self.btn_xray_copy)
        out_row.addWidget(self.btn_xray_export)
        layout.addLayout(out_row)
        return tab

    def _connect_signals(self) -> None:
        self.btn_test_health.clicked.connect(self.check_health)
        self.btn_refresh_catalog.clicked.connect(lambda: self.load_catalog(force_refresh=True))
        self.cmb_endpoint.currentIndexChanged.connect(lambda _: self.check_health())

        self.txt_search_layer.textChanged.connect(self._apply_catalog_filter)
        self.cmb_category.currentIndexChanged.connect(self._apply_catalog_filter)
        self.chk_hide_private.toggled.connect(self._apply_catalog_filter)
        self.tbl_layers.itemSelectionChanged.connect(self._update_metadata_preview)

        self.btn_add_basemap.clicked.connect(self._add_basemap)
        self.btn_add_streets.clicked.connect(self._add_streets_basemap)
        self.btn_add_sat.clicked.connect(self._add_satellite_basemap)
        self.btn_add_wms.clicked.connect(self._add_selected_wms)
        self.btn_add_wfs.clicked.connect(self._add_selected_wfs)
        self.btn_export_gpkg.clicked.connect(self._export_active_layer_clip)

        self.btn_pick_addr_map.toggled.connect(self._toggle_addr_map_tool)
        self.btn_geocode.clicked.connect(self._run_geocode)
        self.txt_logradouro.returnPressed.connect(self._run_geocode)
        self.txt_numero.returnPressed.connect(self._run_geocode)
        self.txt_bairro.returnPressed.connect(self._run_geocode)
        self.lst_geocode.itemDoubleClicked.connect(lambda _: self._zoom_to_selected_geocode())
        self.btn_zoom_geocode.clicked.connect(self._zoom_to_selected_geocode)
        self.btn_clear_marker.clicked.connect(self._clear_marker)
        self.btn_run_buffer.clicked.connect(self._run_buffer_analysis)
        self.btn_export_buffer_csv.clicked.connect(self._export_buffer_csv)
        self.tbl_buffer.itemDoubleClicked.connect(lambda _: self._zoom_to_buffer_row())

        self.btn_sync_active.clicked.connect(self._refresh_active_layer_label)
        self.btn_apply_filter.clicked.connect(self._apply_subset_filter)
        self.btn_clear_filter.clicked.connect(self._clear_subset_filter)
        self.btn_save_preset.clicked.connect(self._save_preset)
        self.btn_apply_preset.clicked.connect(self._apply_selected_preset)
        self.btn_delete_preset.clicked.connect(self._delete_selected_preset)
        self.lst_presets.itemDoubleClicked.connect(lambda _: self._apply_selected_preset())

        self.btn_auto_style.clicked.connect(self._run_auto_style)
        self.btn_export_pdf.clicked.connect(lambda: self._export_layout_file("pdf"))
        self.btn_export_png.clicked.connect(lambda: self._export_layout_file("png"))

        self.btn_xray_map_click.toggled.connect(self._toggle_xray_map_tool)
        self.btn_xray_from_addr.clicked.connect(self._run_xray_from_selected_address)
        self.btn_xray_by_code.clicked.connect(self._run_xray_by_code)
        self.txt_xray_lot_code.returnPressed.connect(self._run_xray_by_code)
        self.btn_xray_pdf.clicked.connect(self._export_xray_dossier_pdf)
        self.btn_xray_copy.clicked.connect(self._copy_xray_summary)
        self.btn_xray_export.clicked.connect(self._export_xray_report)

        if self.iface is not None:
            self.iface.currentLayerChanged.connect(self._on_current_layer_changed)

    def _on_current_layer_changed(self, _layer=None) -> None:
        self._refresh_active_layer_label()

    def _track_worker(self, worker: QThread) -> None:
        self._workers.append(worker)
        worker.finished.connect(lambda: self._workers.remove(worker) if worker in self._workers else None)
        worker.start()

    def _use_proxy_endpoint(self) -> bool:
        return bool(self.cmb_endpoint.currentData())

    # ------------------------------------------------------------------
    # Health & Catalog
    # ------------------------------------------------------------------
    def check_health(self) -> None:
        self.lbl_status.setText("Status: verificando...")
        self.btn_test_health.setEnabled(False)
        worker = HealthWorker(self._use_proxy_endpoint())
        worker.finished_ok.connect(self._on_health_finished)
        self._track_worker(worker)

    def _on_health_finished(self, ok: bool, msg: str) -> None:
        self.btn_test_health.setEnabled(True)
        color = "#15803d" if ok else "#b91c1c"
        self.lbl_status.setText(f'Status: <span style="color:{color}; font-weight:600;">{msg}</span>')

    def load_catalog(self, force_refresh: bool = False) -> None:
        self.btn_refresh_catalog.setEnabled(False)
        self.lbl_count.setText("Carregando catálogo...")
        worker = CatalogWorker(self.catalog_cache_path, force_refresh=force_refresh)
        worker.finished_ok.connect(self._on_catalog_loaded)
        worker.failed.connect(self._on_catalog_failed)
        self._track_worker(worker)

    def _on_catalog_loaded(self, layers: List[BhgeoLayer], source: str) -> None:
        self.btn_refresh_catalog.setEnabled(True)
        self._all_layers = sorted(layers, key=lambda item: item.display_name.lower())

        current_cat = self.cmb_category.currentData() or ""
        categories = sorted({layer.category for layer in self._all_layers if layer.category})
        self.cmb_category.blockSignals(True)
        self.cmb_category.clear()
        self.cmb_category.addItem("Todas as categorias", "")
        for cat in categories:
            self.cmb_category.addItem(cat, cat)
        idx = self.cmb_category.findData(current_cat)
        self.cmb_category.setCurrentIndex(idx if idx >= 0 else 0)
        self.cmb_category.blockSignals(False)

        self._apply_catalog_filter()
        source_text = {
            "online": "online",
            "cache": "cache local",
            "cache_fallback": "cache local (fallback offline)",
        }.get(source, source)
        self.lbl_count.setText(f"{len(self._filtered_layers)} de {len(self._all_layers)} camadas ({source_text})")

    def _on_catalog_failed(self, err: str) -> None:
        self.btn_refresh_catalog.setEnabled(True)
        self.lbl_count.setText("Erro ao carregar catálogo")
        self.iface.messageBar().pushMessage(
            "IDE-BHGeo Browser",
            f"Falha ao carregar catálogo: {err}",
            level=Qgis.MessageLevel.Warning,
            duration=6,
        )

    def _apply_catalog_filter(self) -> None:
        term = self.txt_search_layer.text().strip().lower()
        selected_cat = self.cmb_category.currentData() or ""
        hide_private = self.chk_hide_private.isChecked()

        filtered: List[BhgeoLayer] = []
        for layer in self._all_layers:
            if hide_private and layer.private:
                continue
            if selected_cat and layer.category != selected_cat:
                continue
            if term:
                haystack = " ".join(
                    [layer.display_name, layer.category, layer.wms_name, layer.wfs_typename, layer.id]
                ).lower()
                if term not in haystack:
                    continue
            filtered.append(layer)

        self._filtered_layers = filtered
        self.tbl_layers.setRowCount(len(filtered))
        for row, layer in enumerate(filtered):
            name_item = QTableWidgetItem(layer.display_name)
            cat_item = QTableWidgetItem(layer.category)
            srv_item = QTableWidgetItem(layer.services_label)
            self.tbl_layers.setItem(row, 0, name_item)
            self.tbl_layers.setItem(row, 1, cat_item)
            self.tbl_layers.setItem(row, 2, srv_item)

        self.lbl_count.setText(f"{len(filtered)} de {len(self._all_layers)} camadas")
        self._update_metadata_preview()

    def _selected_layer(self) -> Optional[BhgeoLayer]:
        row = self.tbl_layers.currentRow()
        if 0 <= row < len(self._filtered_layers):
            return self._filtered_layers[row]
        return None

    def _update_metadata_preview(self) -> None:
        layer = self._selected_layer()
        if not layer:
            self.txt_meta.clear()
            return
        attrs = ", ".join(layer.attributes.keys()) if layer.attributes else "Não informado"
        priv_str = "Sim (requer token)" if layer.private else "Não (pública)"
        lines = [
            f"Nome: {layer.display_name}",
            f"WMS: {layer.wms_name or '-'} | WFS: {layer.full_wfs_typename or '-'} | CRS: {DEFAULT_CRS}",
            f"Privada: {priv_str}",
            f"Atributos: {attrs}",
        ]
        self.txt_meta.setPlainText("\n".join(lines))

    # ------------------------------------------------------------------
    # Layer Loading & Export
    # ------------------------------------------------------------------
    def _ensure_bh_crs_if_empty(self) -> None:
        project = QgsProject.instance()
        if project.count() == 0:
            bh_crs = QgsCoordinateReferenceSystem(DEFAULT_CRS)
            if bh_crs.isValid():
                project.setCrs(bh_crs)
                canvas = self.iface.mapCanvas()
                if canvas is not None:
                    canvas.setDestinationCrs(bh_crs)
            self._zoom_to_bh()

    def _zoom_to_bh(self) -> None:
        canvas = self.iface.mapCanvas()
        if canvas is None:
            return
        rect = QgsRectangle(*BH_EXTENT)
        src_crs = QgsCoordinateReferenceSystem(DEFAULT_CRS)
        dst_crs = canvas.mapSettings().destinationCrs()
        if src_crs.isValid() and dst_crs.isValid() and src_crs != dst_crs:
            xform = QgsCoordinateTransform(src_crs, dst_crs, QgsProject.instance())
            rect = xform.transformBoundingBox(rect)
        canvas.setExtent(rect)
        canvas.refresh()

    def _add_basemap(self) -> None:
        basemap = next((item for item in self._all_layers if item.wms_name == "ide_bhgeo:MAPA_BASE"), None)
        if basemap is None:
            basemap = BhgeoLayer(
                id="mapa_base",
                display_name="Mapa Base BH (IDE-BHGeo)",
                category="Mapa Base",
                private=False,
                wms_name="ide_bhgeo:MAPA_BASE",
                wms_url=GEOSERVER_IDE_WMS_URL,
            )
        self._load_wms_layer(basemap)

    def _load_xyz_basemap(self, title: str, uri: str) -> None:
        project = QgsProject.instance()
        if project.mapLayersByName(title):
            self._zoom_to_bh()
            return

        was_empty = project.count() == 0
        rlayer = QgsRasterLayer(uri, title, "wms")
        if not rlayer.isValid():
            self.iface.messageBar().pushMessage(
                "IDE-BHGeo Browser",
                f"Não foi possível carregar '{title}'.",
                level=Qgis.MessageLevel.Warning,
                duration=5,
            )
            return

        project.addMapLayer(rlayer, False)
        project.layerTreeRoot().insertLayer(-1, rlayer)
        if was_empty:
            bh_crs = QgsCoordinateReferenceSystem(DEFAULT_CRS)
            if bh_crs.isValid():
                project.setCrs(bh_crs)
                canvas = self.iface.mapCanvas()
                if canvas is not None:
                    canvas.setDestinationCrs(bh_crs)
            self._zoom_to_bh()
        self.iface.messageBar().pushMessage(
            "IDE-BHGeo Browser",
            f"Mapa base carregado: {title}",
            level=Qgis.MessageLevel.Success,
            duration=3,
        )

    def _add_streets_basemap(self) -> None:
        self._load_xyz_basemap("Mapa Base Ruas (Esri)", STREETS_XYZ_URI)

    def _add_satellite_basemap(self) -> None:
        self._load_xyz_basemap("Satélite (Esri World Imagery)", ESRI_SAT_XYZ_URI)

    def _add_selected_wms(self) -> None:
        layer = self._selected_layer()
        if not layer:
            return
        if not layer.has_wms:
            QMessageBox.information(self, "IDE-BHGeo", "Esta camada não possui serviço WMS.")
            return
        self._load_wms_layer(layer)

    def _load_wms_layer(self, layer: BhgeoLayer) -> None:
        self._ensure_bh_crs_if_empty()
        uri = build_wms_uri(layer, use_proxy_endpoint=self._use_proxy_endpoint())
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            rlayer = QgsRasterLayer(uri, layer.display_name, "wms")
        finally:
            QApplication.restoreOverrideCursor()
        if not rlayer.isValid():
            self.iface.messageBar().pushMessage(
                "IDE-BHGeo Browser",
                f"Não foi possível carregar WMS '{layer.display_name}'. Verifique se o GeoServer PBH está online.",
                level=Qgis.MessageLevel.Warning,
                duration=7,
            )
            return
        QgsProject.instance().addMapLayer(rlayer)
        self.iface.messageBar().pushMessage(
            "IDE-BHGeo Browser",
            f"WMS carregado: {layer.display_name}",
            level=Qgis.MessageLevel.Success,
            duration=3,
        )

    def _add_selected_wfs(self) -> None:
        layer = self._selected_layer()
        if not layer:
            return
        if not layer.has_wfs:
            QMessageBox.information(self, "IDE-BHGeo", "Esta camada não possui serviço WFS.")
            return
        self._ensure_bh_crs_if_empty()
        uri = build_wfs_uri(
            layer,
            use_proxy_endpoint=self._use_proxy_endpoint(),
            restrict_to_bbox=self.chk_bbox_only.isChecked(),
        )
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            vlayer = QgsVectorLayer(uri, layer.display_name, "WFS")
        finally:
            QApplication.restoreOverrideCursor()
        if not vlayer.isValid():
            self.iface.messageBar().pushMessage(
                "IDE-BHGeo Browser",
                f"Não foi possível carregar WFS '{layer.display_name}'. Tente alternar o Endpoint ou verifique o servidor.",
                level=Qgis.MessageLevel.Warning,
                duration=7,
            )
            return
        vlayer.setMapTipTemplate(build_map_tip_html(layer, vlayer.fields().names()))
        QgsProject.instance().addMapLayer(vlayer)
        map_tips_action = getattr(self.iface, "actionMapTips", lambda: None)()
        if map_tips_action is not None and not map_tips_action.isChecked():
            map_tips_action.trigger()
        self.iface.messageBar().pushMessage(
            "IDE-BHGeo Browser",
            f"WFS carregado: {layer.display_name} (passe o mouse sobre os pontos para ver o endereço)",
            level=Qgis.MessageLevel.Success,
            duration=4,
        )

    def _export_active_layer_clip(self) -> None:
        layer = self.iface.activeLayer()
        if not isinstance(layer, QgsVectorLayer):
            QMessageBox.information(
                self,
                "IDE-BHGeo",
                "Selecione uma camada vetorial (WFS) no painel de Camadas do QGIS para salvar o recorte.",
            )
            return

        default_name = f"{layer.name().replace(' ', '_')}_recorte.gpkg"
        out_path, selected_filter = QFileDialog.getSaveFileName(
            self,
            "Exportar recorte da extensão visível",
            default_name,
            "GeoPackage (*.gpkg);;AutoCAD DXF (*.dxf);;Excel (*.xlsx);;Google Earth KML (*.kml)",
        )
        if not out_path:
            return
        ext_map = {
            "dxf": ".dxf",
            "xlsx": ".xlsx",
            "kml": ".kml",
            "gpkg": ".gpkg",
        }
        if not os.path.splitext(out_path)[1]:
            chosen_ext = ".gpkg"
            low_flt = selected_filter.lower()
            for key, suffix in ext_map.items():
                if key in low_flt:
                    chosen_ext = suffix
                    break
            out_path = f"{out_path}{chosen_ext}"

        canvas = self.iface.mapCanvas()
        ok, err_msg = export_vector_clip(
            layer=layer,
            extent=canvas.extent(),
            extent_crs=canvas.mapSettings().destinationCrs(),
            output_path=out_path,
            project=QgsProject.instance(),
        )
        if not ok:
            QMessageBox.warning(self, "Erro ao exportar", f"Falha ao salvar recorte: {err_msg}")
            return

        if out_path.lower().endswith((".gpkg", ".kml")):
            reply = QMessageBox.question(
                self,
                "Recorte salvo",
                f"Arquivo salvo em:\n{out_path}\n\nDeseja carregar o arquivo no projeto?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if reply == QMessageBox.StandardButton.Yes:
                offline_layer = QgsVectorLayer(out_path, f"{layer.name()} (Recorte)", "ogr")
                if offline_layer.isValid():
                    QgsProject.instance().addMapLayer(offline_layer)
        else:
            self.iface.messageBar().pushMessage(
                "IDE-BHGeo Browser",
                f"Recorte exportado: {out_path}",
                level=Qgis.MessageLevel.Success,
                duration=5,
            )

    # ------------------------------------------------------------------
    # Geocoder PBH & Reverse Geocode on Map Click
    # ------------------------------------------------------------------
    def _toggle_addr_map_tool(self, checked: bool) -> None:
        canvas = self.iface.mapCanvas()
        if canvas is None:
            return
        if checked:
            if self.btn_xray_map_click.isChecked():
                self.btn_xray_map_click.setChecked(False)
            self._prev_map_tool = canvas.mapTool()
            if self._addr_map_tool is None:
                self._addr_map_tool = QgsMapToolEmitPoint(canvas)
                self._addr_map_tool.canvasClicked.connect(self._on_addr_canvas_clicked)
            canvas.setMapTool(self._addr_map_tool)
            self.lst_geocode.clear()
            self.lst_geocode.addItem("Clique em qualquer local do mapa para preencher o endereço...")
        else:
            if self._addr_map_tool is not None and canvas.mapTool() == self._addr_map_tool:
                if self._prev_map_tool is not None:
                    canvas.setMapTool(self._prev_map_tool)
                else:
                    canvas.unsetMapTool(self._addr_map_tool)

    def _on_addr_canvas_clicked(self, point, _button) -> None:
        canvas = self.iface.mapCanvas()
        if canvas is None:
            return
        src_crs = canvas.mapSettings().destinationCrs()
        crs_31983 = QgsCoordinateReferenceSystem(DEFAULT_CRS)
        crs_4326 = QgsCoordinateReferenceSystem("EPSG:4326")

        pt_click = QgsPointXY(point)
        pt_31983 = pt_click
        if src_crs.isValid() and crs_31983.isValid() and src_crs != crs_31983:
            pt_31983 = QgsCoordinateTransform(src_crs, crs_31983, QgsProject.instance()).transform(pt_click)

        pt_4326 = pt_click
        if src_crs.isValid() and crs_4326.isValid() and src_crs != crs_4326:
            pt_4326 = QgsCoordinateTransform(src_crs, crs_4326, QgsProject.instance()).transform(pt_click)

        self._place_marker(pt_click)
        self.btn_pick_addr_map.setChecked(False)
        self.lst_geocode.clear()
        self.lst_geocode.addItem("Identificando endereço do ponto clicado...")

        worker = ReverseGeocodeWorker(pt_31983.x(), pt_31983.y(), pt_4326.x(), pt_4326.y())
        worker.finished_ok.connect(self._on_reverse_geocode_finished)
        worker.failed.connect(self._on_reverse_geocode_failed)
        self._track_worker(worker)

    def _on_reverse_geocode_finished(self, res) -> None:
        self.lst_geocode.clear()
        if res is None:
            self._geocoder_results = []
            self.lst_geocode.addItem("Endereço não identificado neste ponto.")
            return
        self.txt_logradouro.setText(res.logradouro)
        self.txt_numero.setText(res.numero)
        self.txt_bairro.setText(res.bairro)
        self._geocoder_results = [res]
        self.lst_geocode.addItem(QListWidgetItem(res.label))
        self.lst_geocode.setCurrentRow(0)

    def _on_reverse_geocode_failed(self, err: str) -> None:
        self.lst_geocode.clear()
        self.lst_geocode.addItem(f"Erro ao identificar endereço: {err}")

    def _place_marker(self, pt: QgsPointXY) -> None:
        canvas = self.iface.mapCanvas()
        if canvas is None:
            return
        self._clear_marker()
        marker = QgsVertexMarker(canvas)
        marker.setCenter(pt)
        marker.setColor(QColor("#dc2626"))
        marker.setIconSize(14)
        marker.setIconType(QgsVertexMarker.IconType.ICON_CROSS)
        marker.setPenWidth(3)
        self._marker = marker

    def _run_geocode(self) -> None:
        street = self.txt_logradouro.text().strip()
        if not street:
            QMessageBox.information(self, "Busca PBH", "Informe o nome do logradouro.")
            return
        self.btn_geocode.setEnabled(False)
        self.lst_geocode.clear()
        self.lst_geocode.addItem("Buscando no Geocoder PBH...")
        worker = GeocoderWorker(
            street,
            self.txt_numero.text().strip(),
            self.txt_bairro.text().strip(),
        )
        worker.finished_ok.connect(self._on_geocode_finished)
        worker.failed.connect(self._on_geocode_failed)
        self._track_worker(worker)

    def _on_geocode_finished(self, results: List[GeocoderResult]) -> None:
        self.btn_geocode.setEnabled(True)
        self._geocoder_results = results
        self.lst_geocode.clear()
        if not results:
            self.lst_geocode.addItem("Nenhum endereço encontrado.")
            return
        for res in results:
            item = QListWidgetItem(res.label)
            self.lst_geocode.addItem(item)
        self.lst_geocode.setCurrentRow(0)

    def _on_geocode_failed(self, err: str) -> None:
        self.btn_geocode.setEnabled(True)
        self.lst_geocode.clear()
        self.lst_geocode.addItem(f"Erro na consulta: {err}")

    def _zoom_to_selected_geocode(self) -> None:
        row = self.lst_geocode.currentRow()
        if not (0 <= row < len(self._geocoder_results)):
            return
        res = self._geocoder_results[row]
        canvas = self.iface.mapCanvas()
        if canvas is None:
            return

        src_crs = QgsCoordinateReferenceSystem(DEFAULT_CRS)
        dst_crs = canvas.mapSettings().destinationCrs()
        pt = QgsPointXY(res.x, res.y)
        if src_crs.isValid() and dst_crs.isValid() and src_crs != dst_crs:
            xform = QgsCoordinateTransform(src_crs, dst_crs, QgsProject.instance())
            pt = xform.transform(pt)

        # Zoom to a 160m x 160m box around the point (or small delta in degrees)
        delta = 80.0 if dst_crs.isGeographic() is False else 0.0008
        rect = QgsRectangle(pt.x() - delta, pt.y() - delta, pt.x() + delta, pt.y() + delta)
        canvas.setExtent(rect)
        canvas.refresh()
        self._place_marker(pt)

    def _clear_marker(self) -> None:
        if self._marker is not None:
            canvas = self.iface.mapCanvas()
            if canvas is not None:
                canvas.scene().removeItem(self._marker)
            self._marker = None

    # ------------------------------------------------------------------
    # Radius / Buffer Analysis
    # ------------------------------------------------------------------
    def _get_analysis_center(self) -> Optional[tuple]:
        row = self.lst_geocode.currentRow()
        if 0 <= row < len(self._geocoder_results):
            res = self._geocoder_results[row]
            return res.x, res.y, res.logradouro or "Endereço selecionado"
        canvas = self.iface.mapCanvas()
        if canvas is None:
            return None
        center = canvas.center()
        src_crs = canvas.mapSettings().destinationCrs()
        dst_crs = QgsCoordinateReferenceSystem(DEFAULT_CRS)
        if src_crs.isValid() and dst_crs.isValid() and src_crs != dst_crs:
            xform = QgsCoordinateTransform(src_crs, dst_crs, QgsProject.instance())
            center = xform.transform(center)
        return center.x(), center.y(), "Centro do mapa"

    def _run_buffer_analysis(self) -> None:
        targets = [(lbl, tp) for chk, lbl, tp in self._buffer_checks if chk.isChecked()]
        if not targets:
            QMessageBox.information(self, "Análise de Entorno", "Marque ao menos uma categoria para analisar.")
            return

        center_info = self._get_analysis_center()
        if center_info is None:
            return
        cx, cy, center_label = center_info
        radius_m = float(self.cmb_radius.currentData() or 500)

        # Draw buffer circle layer
        buf_name = f"Raio {int(radius_m)}m - {center_label}"
        buf_layer = create_buffer_layer(cx, cy, radius_m, buf_name)
        QgsProject.instance().addMapLayer(buf_layer)

        canvas = self.iface.mapCanvas()
        if canvas is not None:
            rect = buf_layer.extent()
            dst_crs = canvas.mapSettings().destinationCrs()
            src_crs = QgsCoordinateReferenceSystem(DEFAULT_CRS)
            if src_crs.isValid() and dst_crs.isValid() and src_crs != dst_crs:
                rect = QgsCoordinateTransform(src_crs, dst_crs, QgsProject.instance()).transformBoundingBox(rect)
            rect.scale(1.15)
            canvas.setExtent(rect)
            canvas.refresh()

        self.btn_run_buffer.setEnabled(False)
        self.btn_export_buffer_csv.setEnabled(False)
        self.lbl_buffer_summary.setText(f"Consultando {len(targets)} camada(s) no raio de {int(radius_m)} m...")
        self.tbl_buffer.setRowCount(0)

        worker = BufferAnalysisWorker(targets, cx, cy, radius_m, self._use_proxy_endpoint())
        worker.finished_ok.connect(self._on_buffer_finished)
        worker.failed.connect(self._on_buffer_failed)
        self._track_worker(worker)

    def _on_buffer_finished(self, rows: list, counts: dict) -> None:
        self.btn_run_buffer.setEnabled(True)
        self._buffer_results = rows
        self.btn_export_buffer_csv.setEnabled(bool(rows))

        summary_parts = [f"{k}: {v}" for k, v in counts.items()]
        self.lbl_buffer_summary.setText(
            f"Total encontrado: {len(rows)} | " + " • ".join(summary_parts)
        )

        self.tbl_buffer.setRowCount(len(rows))
        for idx, item in enumerate(rows):
            desc = item["name"] if item["address"] == "-" else f"{item['name']} ({item['address']})"
            self.tbl_buffer.setItem(idx, 0, QTableWidgetItem(str(item["category"])))
            self.tbl_buffer.setItem(idx, 1, QTableWidgetItem(desc))
            self.tbl_buffer.setItem(idx, 2, QTableWidgetItem(f"{item['distance_m']:.0f}"))

    def _on_buffer_failed(self, err: str) -> None:
        self.btn_run_buffer.setEnabled(True)
        self.lbl_buffer_summary.setText(f"Erro na análise de entorno: {err}")

    def _zoom_to_buffer_row(self) -> None:
        row = self.tbl_buffer.currentRow()
        if not (0 <= row < len(self._buffer_results)):
            return
        item = self._buffer_results[row]
        canvas = self.iface.mapCanvas()
        if canvas is None:
            return
        pt = QgsPointXY(float(item["x"]), float(item["y"]))
        src_crs = QgsCoordinateReferenceSystem(DEFAULT_CRS)
        dst_crs = canvas.mapSettings().destinationCrs()
        if src_crs.isValid() and dst_crs.isValid() and src_crs != dst_crs:
            pt = QgsCoordinateTransform(src_crs, dst_crs, QgsProject.instance()).transform(pt)
        delta = 60.0 if not dst_crs.isGeographic() else 0.0006
        canvas.setExtent(QgsRectangle(pt.x() - delta, pt.y() - delta, pt.x() + delta, pt.y() + delta))
        canvas.refresh()

    def _export_buffer_csv(self) -> None:
        if not self._buffer_results:
            return
        out_path, _ = QFileDialog.getSaveFileName(
            self,
            "Exportar Análise de Entorno (CSV)",
            "analise_entorno_bh.csv",
            "CSV (*.csv)",
        )
        if not out_path:
            return
        if not out_path.lower().endswith(".csv"):
            out_path = f"{out_path}.csv"
        export_buffer_results_csv(self._buffer_results, out_path)
        self.iface.messageBar().pushMessage(
            "IDE-BHGeo Browser",
            f"CSV exportado: {out_path}",
            level=Qgis.MessageLevel.Success,
            duration=4,
        )

    # ------------------------------------------------------------------
    # Quick Filters (subsetString) & Auto-Style / Layout
    # ------------------------------------------------------------------
    def _refresh_active_layer_label(self) -> None:
        layer = self.iface.activeLayer()
        if isinstance(layer, QgsVectorLayer):
            self.lbl_active_layer.setText(f"Camada ativa: {layer.name()}")
            self.txt_subset.setPlainText(layer.subsetString())
            if hasattr(self, "lbl_style_layer"):
                self.lbl_style_layer.setText(f"Camada ativa: {layer.name()}")
                self.cmb_style_field.clear()
                self.cmb_style_field.addItem("Automático (melhor atributo)", "")
                for f in layer.fields():
                    self.cmb_style_field.addItem(f.name(), f.name())
        else:
            self.lbl_active_layer.setText("Camada ativa: selecione uma camada vetorial")
            if hasattr(self, "lbl_style_layer"):
                self.lbl_style_layer.setText("Camada ativa: selecione uma camada vetorial")
                self.cmb_style_field.clear()
                self.cmb_style_field.addItem("Automático (melhor atributo)", "")

    def _run_auto_style(self) -> None:
        layer = self.iface.activeLayer()
        if not isinstance(layer, QgsVectorLayer):
            QMessageBox.information(self, "Estilização", "Selecione uma camada vetorial ativa no QGIS.")
            return
        chosen = self.cmb_style_field.currentData() or None
        try:
            used_field, count = auto_style_vector_layer(layer, field_name=chosen)
            canvas = self.iface.mapCanvas()
            if canvas is not None:
                canvas.refresh()
            self.iface.messageBar().pushMessage(
                "IDE-BHGeo Browser",
                f"Estilização aplicada por '{used_field}' ({count} categorias).",
                level=Qgis.MessageLevel.Success,
                duration=4,
            )
        except Exception as exc:
            QMessageBox.warning(self, "Estilização", str(exc))

    def _export_layout_file(self, fmt: str) -> None:
        canvas = self.iface.mapCanvas()
        if canvas is None or QgsProject.instance().count() == 0:
            QMessageBox.information(self, "Prancha Rápida", "Adicione ao menos uma camada ao mapa antes de exportar.")
            return

        ext = "pdf" if fmt == "pdf" else "png"
        flt = "PDF (*.pdf)" if fmt == "pdf" else "Imagem PNG (*.png)"
        out_path, _ = QFileDialog.getSaveFileName(
            self,
            f"Salvar Prancha ({ext.upper()})",
            f"prancha_bhmap.{ext}",
            flt,
        )
        if not out_path:
            return
        if not out_path.lower().endswith(f".{ext}"):
            out_path = f"{out_path}.{ext}"

        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            ok, msg = export_quick_layout(
                project=QgsProject.instance(),
                map_extent=canvas.extent(),
                map_crs=canvas.mapSettings().destinationCrs(),
                layers=canvas.layers(),
                output_path=out_path,
                title=self.txt_layout_title.text().strip(),
                subtitle=self.txt_layout_subtitle.text().strip(),
            )
        finally:
            QApplication.restoreOverrideCursor()

        if ok:
            self.iface.messageBar().pushMessage(
                "IDE-BHGeo Browser",
                f"Prancha exportada com sucesso: {msg}",
                level=Qgis.MessageLevel.Success,
                duration=5,
            )
        else:
            QMessageBox.warning(self, "Erro ao exportar prancha", msg)

    # ------------------------------------------------------------------
    # Raio-X do Lote
    # ------------------------------------------------------------------
    def _toggle_xray_map_tool(self, checked: bool) -> None:
        canvas = self.iface.mapCanvas()
        if canvas is None:
            return
        if checked:
            if self.btn_pick_addr_map.isChecked():
                self.btn_pick_addr_map.setChecked(False)
            self._prev_map_tool = canvas.mapTool()
            if self._xray_map_tool is None:
                self._xray_map_tool = QgsMapToolEmitPoint(canvas)
                self._xray_map_tool.canvasClicked.connect(self._on_xray_canvas_clicked)
            canvas.setMapTool(self._xray_map_tool)
            self.lbl_xray_status.setText("Modo Raio-X ativo: clique em qualquer lote/ponto no mapa...")
        else:
            if self._xray_map_tool is not None and canvas.mapTool() == self._xray_map_tool:
                if self._prev_map_tool is not None:
                    canvas.setMapTool(self._prev_map_tool)
                else:
                    canvas.unsetMapTool(self._xray_map_tool)

    def _on_xray_canvas_clicked(self, point, _button) -> None:
        canvas = self.iface.mapCanvas()
        if canvas is None:
            return
        pt = QgsPointXY(point)
        src_crs = canvas.mapSettings().destinationCrs()
        dst_crs = QgsCoordinateReferenceSystem(DEFAULT_CRS)
        if src_crs.isValid() and dst_crs.isValid() and src_crs != dst_crs:
            pt = QgsCoordinateTransform(src_crs, dst_crs, QgsProject.instance()).transform(pt)

        self.btn_xray_map_click.setChecked(False)
        self._start_xray_worker(x=pt.x(), y=pt.y(), header_label="Raio-X do Ponto Clicado")

    def _run_xray_from_selected_address(self) -> None:
        row = self.lst_geocode.currentRow()
        if not (0 <= row < len(self._geocoder_results)):
            QMessageBox.information(
                self,
                "Raio-X do Lote",
                "Busque e selecione um endereço na aba 'Endereços' primeiro.",
            )
            return
        res = self._geocoder_results[row]
        self._start_xray_worker(
            x=res.x,
            y=res.y,
            header_label=f"Raio-X — {res.label}",
        )

    def _run_xray_by_code(self) -> None:
        code = self.txt_xray_lot_code.text().strip()
        if not code:
            QMessageBox.information(self, "Raio-X do Lote", "Informe o código do lote CTM / IPTU.")
            return
        self._start_xray_worker(lot_code=code, header_label=f"Raio-X — Lote {code}")

    def _start_xray_worker(
        self,
        x: Optional[float] = None,
        y: Optional[float] = None,
        lot_code: str = "",
        header_label: str = "",
    ) -> None:
        self.btn_xray_by_code.setEnabled(False)
        self.btn_xray_from_addr.setEnabled(False)
        self.btn_xray_pdf.setEnabled(False)
        self.btn_xray_copy.setEnabled(False)
        self.btn_xray_export.setEnabled(False)
        self.lbl_xray_status.setText("Consultando Lote, Lei 11.181, ADE, AEIS, Riscos e APP...")
        worker = LotXrayWorker(
            use_proxy_endpoint=self._use_proxy_endpoint(),
            x=x,
            y=y,
            lot_code=lot_code,
            header_label=header_label,
        )
        worker.finished_ok.connect(self._on_xray_finished)
        worker.failed.connect(self._on_xray_failed)
        self._track_worker(worker)

    def _on_xray_finished(self, xray: dict, header_label: str) -> None:
        self.btn_xray_by_code.setEnabled(True)
        self.btn_xray_from_addr.setEnabled(True)

        plain, html_doc = format_xray_report(xray, header_label=header_label)
        self._last_xray = xray
        self._last_xray_header = header_label
        self._xray_plain_text = plain
        self._xray_html_text = html_doc
        self.txt_xray_report.setHtml(html_doc)
        self.btn_xray_pdf.setEnabled(True)
        self.btn_xray_copy.setEnabled(True)
        self.btn_xray_export.setEnabled(True)
        self.lbl_xray_status.setText("Raio-X concluído.")

        lot_geom = xray.get("lot_geometry")
        canvas = self.iface.mapCanvas()
        if lot_geom:
            hl = create_lot_highlight_layer(lot_geom, header_label or "Lote Consultado")
            if hl is not None and hl.isValid():
                QgsProject.instance().addMapLayer(hl)
                if canvas is not None:
                    rect = hl.extent()
                    src_crs = QgsCoordinateReferenceSystem(DEFAULT_CRS)
                    dst_crs = canvas.mapSettings().destinationCrs()
                    if src_crs.isValid() and dst_crs.isValid() and src_crs != dst_crs:
                        rect = QgsCoordinateTransform(src_crs, dst_crs, QgsProject.instance()).transformBoundingBox(rect)
                    rect.scale(1.8)
                    canvas.setExtent(rect)
                    canvas.refresh()

    def _on_xray_failed(self, err: str) -> None:
        self.btn_xray_by_code.setEnabled(True)
        self.btn_xray_from_addr.setEnabled(True)
        self.lbl_xray_status.setText(f"Erro no Raio-X: {err}")

    def _export_xray_dossier_pdf(self) -> None:
        if not self._last_xray:
            return
        canvas = self.iface.mapCanvas()
        if canvas is None:
            return
        out_path, _ = QFileDialog.getSaveFileName(
            self,
            "Gerar Dossiê Técnico do Lote (PDF)",
            "dossie_lote_bh.pdf",
            "PDF (*.pdf)",
        )
        if not out_path:
            return
        if not out_path.lower().endswith(".pdf"):
            out_path = f"{out_path}.pdf"

        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            ok, msg = export_lot_dossier_pdf(
                project=QgsProject.instance(),
                xray=self._last_xray,
                map_extent=canvas.extent(),
                map_crs=canvas.mapSettings().destinationCrs(),
                layers=canvas.layers(),
                output_path=out_path,
                header_label=self._last_xray_header,
                buffer_summary=self.lbl_buffer_summary.text(),
            )
        finally:
            QApplication.restoreOverrideCursor()

        if ok:
            self.iface.messageBar().pushMessage(
                "IDE-BHGeo Browser",
                f"Dossiê PDF gerado com sucesso: {msg}",
                level=Qgis.MessageLevel.Success,
                duration=5,
            )
        else:
            QMessageBox.warning(self, "Erro ao gerar Dossiê PDF", msg)

    def _copy_xray_summary(self) -> None:
        if not self._xray_plain_text:
            return
        QApplication.clipboard().setText(self._xray_plain_text)
        self.iface.messageBar().pushMessage(
            "IDE-BHGeo Browser",
            "Resumo do Raio-X copiado para a área de transferência.",
            level=Qgis.MessageLevel.Success,
            duration=3,
        )

    def _export_xray_report(self) -> None:
        if not self._xray_html_text:
            return
        out_path, selected_filter = QFileDialog.getSaveFileName(
            self,
            "Exportar Relatório Raio-X do Lote",
            "raio_x_lote_bh.html",
            "HTML (*.html);;Texto (*.txt)",
        )
        if not out_path:
            return
        is_txt = out_path.lower().endswith(".txt") or "txt" in selected_filter.lower()
        content = self._xray_plain_text if is_txt else self._xray_html_text
        with open(out_path, "w", encoding="utf-8") as fh:
            fh.write(content)
        self.iface.messageBar().pushMessage(
            "IDE-BHGeo Browser",
            f"Relatório exportado: {out_path}",
            level=Qgis.MessageLevel.Success,
            duration=4,
        )

    def _apply_subset_filter(self) -> None:
        layer = self.iface.activeLayer()
        if not isinstance(layer, QgsVectorLayer):
            QMessageBox.information(self, "Filtros", "Selecione uma camada vetorial ativa no QGIS.")
            return
        expr = self.txt_subset.toPlainText().strip()
        ok = layer.setSubsetString(expr)
        if not ok:
            QMessageBox.warning(
                self,
                "Filtro inválido",
                "A camada recusou a expressão de filtro. Verifique os nomes de campos e a sintaxe SQL.",
            )

    def _clear_subset_filter(self) -> None:
        self.txt_subset.clear()
        layer = self.iface.activeLayer()
        if isinstance(layer, QgsVectorLayer):
            layer.setSubsetString("")

    def _load_presets(self) -> None:
        if os.path.isfile(self.presets_path):
            try:
                with open(self.presets_path, "r", encoding="utf-8") as fh:
                    data = json.load(fh)
                if isinstance(data, dict):
                    self._presets = {str(k): str(v) for k, v in data.items()}
            except (OSError, ValueError) as exc:
                _LOGGER.debug("Presets read skipped: %s", exc)
                self._presets = {}
        self._refresh_presets_list()

    def _save_presets_file(self) -> None:
        os.makedirs(self.cache_dir, exist_ok=True)
        with open(self.presets_path, "w", encoding="utf-8") as fh:
            json.dump(self._presets, fh, ensure_ascii=False, indent=2)

    def _refresh_presets_list(self) -> None:
        self.lst_presets.clear()
        for name, expr in sorted(self._presets.items()):
            self.lst_presets.addItem(f"{name}: {expr}")

    def _save_preset(self) -> None:
        expr = self.txt_subset.toPlainText().strip()
        if not expr:
            QMessageBox.information(self, "Presets", "Digite uma expressão antes de salvar.")
            return
        name, ok = QInputDialog.getText(self, "Salvar Preset", "Nome do preset:")
        if ok and name.strip():
            self._presets[name.strip()] = expr
            self._save_presets_file()
            self._refresh_presets_list()

    def _apply_selected_preset(self) -> None:
        row = self.lst_presets.currentRow()
        keys = sorted(self._presets.keys())
        if 0 <= row < len(keys):
            self.txt_subset.setPlainText(self._presets[keys[row]])
            self._apply_subset_filter()

    def _delete_selected_preset(self) -> None:
        row = self.lst_presets.currentRow()
        keys = sorted(self._presets.keys())
        if 0 <= row < len(keys):
            del self._presets[keys[row]]
            self._save_presets_file()
            self._refresh_presets_list()

    def cleanup(self) -> None:
        """Stop workers and remove canvas markers/map tools on unload."""
        if self.iface is not None:
            try:
                self.iface.currentLayerChanged.disconnect(self._on_current_layer_changed)
            except (TypeError, RuntimeError) as exc:
                _LOGGER.debug("currentLayerChanged disconnect skipped: %s", exc)
        self._clear_marker()
        if self._xray_map_tool is not None and self.iface is not None:
            canvas = self.iface.mapCanvas()
            if canvas is not None and canvas.mapTool() == self._xray_map_tool:
                canvas.unsetMapTool(self._xray_map_tool)
        if self._addr_map_tool is not None and self.iface is not None:
            canvas = self.iface.mapCanvas()
            if canvas is not None and canvas.mapTool() == self._addr_map_tool:
                canvas.unsetMapTool(self._addr_map_tool)
        for worker in list(self._workers):
            if worker.isRunning():
                worker.quit()
                worker.wait(1500)

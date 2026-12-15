"""QGIS plugin entry point for IDE-BHGeo Browser."""


def classFactory(iface):
    """Instantiate the IDE-BHGeo Browser plugin."""
    from .plugin import IdeBhgeoBrowserPlugin

    return IdeBhgeoBrowserPlugin(iface)

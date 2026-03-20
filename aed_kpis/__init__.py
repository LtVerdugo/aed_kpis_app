__all__ = ["config", "io", "isochrones", "map_viz", "utils", "stadtteile"]
# _resolve_hamburg_admin_relation_id está en io.py y es la única
# función autorizada para resolver el relation ID de Hamburgo.
# bezirke.py y water_mask.py la importan directamente de io.py.
__version__ = "0.1.0"
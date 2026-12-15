"""USGS The National Map data access helpers."""

from typing import Any

import arcpy
import requests


PRODUCTS_URL = "https://tnmaccess.nationalmap.gov/api/v1/products"
SAN_DIEGO_BBOX = (-117.35, 32.55, -116.90, 33.15)


def set_map_extent(map_name: str) -> None:
    """Set a named map's default camera extent to the San Diego bounding box."""
    project = arcpy.mp.ArcGISProject("CURRENT")
    map_obj = next(
        (map_item for map_item in project.listMaps() if map_item.name == map_name),
        None,
    )
    if map_obj is None:
        raise ValueError(f"Map not found in the current project: {map_name}")

    map_obj.defaultCamera.setExtent(arcpy.Extent(*SAN_DIEGO_BBOX))


def query_elevation_products() -> Any:
    """Query USGS elevation products covering San Diego, California."""
    response = requests.get(
        PRODUCTS_URL,
        params={
            "bbox": ",".join(str(coordinate) for coordinate in SAN_DIEGO_BBOX),
            "q": "Elevation",
        },
        timeout=30,
    )
    response.raise_for_status()
    return response.json()


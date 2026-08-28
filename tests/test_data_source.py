"""Tests for the data source classes."""

import importlib.util
from importlib.machinery import SourceFileLoader
import sys
import types
from pathlib import Path

import pytest


DATA_SOURCE_FILE = Path(__file__).parents[1] / "data_source.py"


@pytest.fixture
def data_source_module(monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    """Load data_source.py with an isolated ArcPy test double."""
    arcpy = types.ModuleType("arcpy")
    arcpy.Raster = object
    arcpy.FeatureSet = object
    arcpy.management = types.SimpleNamespace(
        Delete=lambda data: None,
        Clip=lambda data, extent, output: ("clipped_raster",),
    )
    arcpy.analysis = types.SimpleNamespace(
        Clip=lambda data, clip_polygon, output: ("clipped_feature",),
    )
    arcpy.env = types.SimpleNamespace(scratchGDB="scratch.gdb")
    arcpy.CreateUniqueName = lambda name, workspace: "unique_output"
    arcpy.Describe = lambda data: types.SimpleNamespace()
    arcpy.Polygon = lambda array, spatial_reference: "clip_polygon"
    arcpy.Array = lambda points: "polygon_points"
    arcpy.Point = lambda x, y: (x, y)
    monkeypatch.setitem(sys.modules, "arcpy", arcpy)

    loader = SourceFileLoader("data_source", str(DATA_SOURCE_FILE))
    spec = importlib.util.spec_from_file_location(
        "data_source", DATA_SOURCE_FILE, loader=loader
    )
    assert spec is not None and spec.loader is not None

    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_data_source_initializes_and_base_fetch_returns_false(
    data_source_module: types.ModuleType,
) -> None:
    """DataSource initializes its identity, extent, and empty data state."""
    source = data_source_module.DataSource("dem", 1, 2, 3, 4)

    assert source.name == "dem"
    assert source.bounding_box == (1, 2, 3, 4)
    assert source.data is None
    assert source.fetch() is False


def test_dem_data_source_can_be_instantiated(
    data_source_module: types.ModuleType,
) -> None:
    """DEMDataSource should inherit the DataSource initialization contract."""
    source = data_source_module.DEMDataSource("dem", 1, 2, 3, 4)

    assert isinstance(source, data_source_module.DataSource)


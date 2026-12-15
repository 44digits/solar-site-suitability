# Implementation Plan — Solar Site Suitability Toolbox

*Automated utility-scale solar site suitability and exclusion pipeline for ArcGIS Pro*

| | |
|---|---|
| **Deliverable** | ArcGIS Pro Python toolbox (`SolarSiteSelection.pyt`) plus a supporting Python package |
| **Runtime** | ArcGIS Pro 3.x, `arcgispro-py3` (Python 3.13), Spatial Analyst extension |
| **Status** | Toolbox shell, parameters, weight validation and `DataSource` base class exist; analysis not yet implemented |
| **Source spec** | [`notes`](notes) |
| **Last updated** | 2026-12-14 |

---

## 1. Purpose

Choosing land for a utility-scale solar farm is usually a manual, analyst-by-analyst exercise: someone downloads elevation, solar resource, grid and land-protection data, clips and reprojects each one by hand, overlays them in a map, and eyeballs where the good land is. The results are slow to produce, hard to reproduce, and hard to defend.

This toolbox replaces that workflow with an **automated, reproducible multi-criteria decision analysis (MCDA)** that runs inside ArcGIS Pro:

1. The user picks a **study area**: an existing polygon layer, or the current map extent.
2. The tool **acquires** four public datasets for that area, either by downloading them or by using layers already in the map:
   - **Terrain:** USGS 3D Elevation Program (3DEP) digital elevation model
   - **Solar resource:** NREL Global Horizontal Irradiance (GHI)
   - **Grid:** HIFLD electric power transmission lines
   - **Environmental exclusions:** USGS PAD-US protected lands and USFWS National Wetlands Inventory
3. It **removes land that can't be built on**: steep slopes, protected areas, wetlands, and transmission-line setbacks.
4. It **scores** the remaining land for terrain, sunshine and grid access, weighted by the user's priorities.
5. It **extracts and ranks** contiguous candidate sites above a minimum size. Optionally, it attaches parcel ownership (Owner, APN, acreage).
6. In a later phase, it **reports** results as a PDF map book and can publish them to ArcGIS Online.

Secondary purpose: the project is also a portfolio and blog piece, *"Building an Enterprise Spatial Pipeline: Automated Utility-Scale Solar Site Suitability with ArcPy & Python Toolboxes"*. It demonstrates ArcPy (`arcpy.sa`, `arcpy.management`), custom `.pyt` toolboxes, REST API ingestion, raster map algebra and production engineering practices.

### Design decisions (2026-12-14)

| Topic | Decision |
|---|---|
| DEM acquisition | Query the USGS TNM Access API for 3DEP tiles, download them, mosaic, then project and clip |
| Study area | User selects an existing **polygon layer** or uses the **current map extent** |
| Coordinate system | **USA Contiguous Albers Equal Area Conic** (ESRI:102003) for all analysis |
| Environmental exclusions | **Hard mask** (0/1) only, with no weight. The remaining factor weights sum to 100 |

---

## 2. How the purpose is accomplished

### 2.1 Pipeline overview

```mermaid
flowchart LR
    A[Study area<br/>polygon layer or map extent] --> B[Acquire data<br/>download or use map layer]
    B --> C[Preprocess<br/>project to Albers · clip · resample · snap]
    C --> D[Hard exclusion mask<br/>slope · setbacks · protected · wetlands]
    C --> E[Factor scoring 1–10<br/>terrain · irradiance · grid proximity]
    D --> F[Weighted overlay<br/>Mask × Σ W·S]
    E --> F
    F --> G[Extract sites<br/>threshold · polygons · min acres]
    G --> H[Rank + parcel join]
    H --> I[Outputs<br/>feature class · map · PDF · AGOL]
```

### 2.2 Suitability model

$$\text{Suitability} = \text{ExclusionMask} \times \frac{\sum_i W_i \times S_i}{100}$$

- `ExclusionMask` is 1 where development is allowed and 0 where it is excluded.
- `Sᵢ` is each factor's score, normalized to a 1–10 scale.
- `Wᵢ` is each factor's weight as a whole percentage; all weights sum to 100.
- The result is a 0–10 raster, where 0 means excluded and 10 means ideal.

### 2.3 Criteria

| Criterion | Source | Role | Method |
|---|---|---|---|
| **Slope** | 3DEP DEM | Hard exclusion above max slope (default 5 %); also scored | `arcpy.sa.Slope(..., "PERCENT_RISE")`, then `RescaleByFunction` (linear: 0 % = 10, max % = 1) |
| **Aspect** | 3DEP DEM | Scored, as part of the terrain factor | `arcpy.sa.Aspect`, then `Reclassify`: S/SW = 10, SE/W = 7, E/NW = 4, N/NE = 1, flat = 10 |
| **Solar irradiance (GHI)** | NREL | Scored factor | `RescaleByFunction` (linear between study-area min and max GHI), or class breaks via `Reclassify` |
| **Grid proximity** | HIFLD transmission | Setback exclusion (default 100 ft); also scored | `analysis.Buffer` for the setback; `EuclideanDistance` + `RescaleByFunction` (exponential decay: near = 10) |
| **Protected lands** | PAD-US | Hard exclusion | Optional `Buffer`, then `FeatureToRaster`, then 0/1 |
| **Wetlands** | NWI | Hard exclusion | Optional `Buffer`, then `FeatureToRaster`, then 0/1 |

The *Method* column names the ArcPy tools used by the ArcGIS backend. The model itself is platform-neutral (see section 4).

The terrain factor score is the mean of the slope score and the aspect score. Their relative split is a constant in `config.py` and can be tuned later.

### 2.4 Outputs

- **Candidate sites:** a feature class in the output geodatabase, added to the map. Fields: `site_id`, `rank`, `mean_score`, `max_score`, `acres` and, if parcels are supplied, `owner`, `apn` and `parcel_acres`.
- **Intermediate rasters:** exclusion mask, factor scores and suitability. These are saved, so results can be inspected and explained.
- **Run log:** a text log of parameters, data sources, timings and warnings.
- **Phase 5:** a PDF summary report and an ArcGIS Online feature layer.

---

## 3. Toolbox interface

The current 12 parameters (4 layers, 4 download flags, 4 weights) are replaced by the following:

| # | Display name | Name | Datatype | Type | Default / filter |
|---|---|---|---|---|---|
| 0 | Study area source | `study_area_source` | GPString | Required | Value list: `Polygon layer`, `Current map extent`; default `Polygon layer` |
| 1 | Study area layer | `study_area_layer` | GPFeatureLayer | Optional | Polygon geometry filter; enabled only for `Polygon layer` |
| 2 | Digital Elevation Model | `digital_elevation_model` | GPRasterLayer | Optional | — |
| 3 | Solar Irradiance (GHI/DNI) | `solar_irradiance` | GPRasterLayer | Optional | — |
| 4 | Electrical Transmission Infrastructure | `electrical_transmission_infrastructure` | GPFeatureLayer | Optional | Polyline |
| 5 | Environmental Exclusions | `environmental_exclusions` | GPFeatureLayer (multi-value) | Optional | Polygon; accepts both PAD-US and NWI |
| 6–9 | Download {criterion} | `download_*` | GPBoolean | Required | `False` |
| 10 | Weight of Terrain (slope + aspect) | `weight_terrain` | GPLong | Required | Range 0–100, default 30 |
| 11 | Weight of Solar Irradiance | `weight_solar_irradiance` | GPLong | Required | Range 0–100, default 40 |
| 12 | Weight of Grid Proximity | `weight_grid_proximity` | GPLong | Required | Range 0–100, default 30 |
| 13 | Maximum slope (%) | `max_slope_percent` | GPDouble | Required | 5 |
| 14 | Transmission line setback | `transmission_setback` | GPLinearUnit | Required | `100 Feet` |
| 15 | Exclusion buffer distance | `exclusion_buffer` | GPLinearUnit | Optional | `0 Feet` |
| 16 | Minimum site area (acres) | `min_site_acres` | GPDouble | Required | 100 |
| 17 | Minimum suitability score | `score_threshold` | GPDouble | Required | Range 1–10, default 8 |
| 18 | Cell size (meters) | `cell_size` | GPDouble | Required | 30 |
| 19 | Parcels | `parcels` | GPFeatureLayer | Optional | Polygon |
| 20 | Output workspace | `output_workspace` | DEWorkspace | Required | Project default geodatabase |
| 21 | Candidate sites | `candidate_sites` | DEFeatureClass | Derived | Added to map |

Parameters are grouped with `parameter.category` into *Study Area*, *Input Data*, *Weights*, *Constraints* and *Output*, so the dialog stays readable.

### 3.1 Validation

- **`updateParameters`:** enable or disable `study_area_layer` based on `study_area_source`. Compute the derived output path from `output_workspace`.
- **`updateMessages`:**
  - The three weights must sum to 100. The error goes on the first weight, as the current code does.
  - Each criterion needs either a layer or its download box checked.
  - `Polygon layer` requires `study_area_layer`.
  - Numeric parameters must be positive.
  - Warn when the study area is so large that downloads would be very big.
- **`isLicensed`:** returns `arcpy.CheckExtension("Spatial") == "Available"`.
- The tool label changes from "Tool" to **"Solar Site Suitability"**, and the class is renamed `SolarSiteSuitabilityTool`.

Parameters are looked up **by name** (a `{p.name: p for p in parameters}` helper), not by index, so reordering them never breaks validation.

The rules themselves live in `core/validation.py` as pure functions. They take plain values and return `(parameter name, message)` pairs. `updateMessages` passes in the current values and attaches the returned messages with `setErrorMessage` or `setWarningMessage`. Another platform's UI can reuse the same rules.

---

## 4. Code architecture

### Coding style: portable, modular layers

All functions live in separate, well-organized modules, each with one responsibility. ArcGIS Pro code is kept apart from the logic, so the tool can easily be moved to another platform (for example QGIS, a command line, or a cloud job). The code is split into three layers:

| Layer | Contains | May import arcpy? |
|---|---|---|
| **Core** (`solar_suitability/core`, `acquisition`, `analysis`) | Parameter and result types, validation rules, study-area math, data downloads (`requests`), scoring rules, pipeline orchestration | **No** |
| **GIS backend** (`solar_suitability/backends/arcgis/`) | Every raster and vector operation (project, clip, mosaic, slope, distance, map algebra, polygon conversion), implementing one `GeoBackend` interface | Yes, this is the only place |
| **Platform adapter** (`SolarSiteSelection.pyt`, later `cli.py` or a QGIS plugin) | UI parameters, mapping them to and from the core types, messages and progress, adding outputs to the map | Yes, for its own platform only |

Rules:
- **The `.pyt` file holds no analysis logic.** It defines parameters, calls `core.validation` for messages, builds a `ToolParameters` object, and calls `pipeline.run(params, backend, reporter)`.
- **Core modules never import `arcpy`.** They talk to GIS operations only through `GeoBackend` (a `typing.Protocol`), and to the UI only through a `Reporter` protocol (`info`, `warning`, `error`, `progress`).
- **Data passes between layers as plain values:** dataset paths, `BBox` and `CRS` dataclasses, and numbers, never `arcpy` objects.
- **Porting** means writing a new backend (for example GDAL/rasterio + GeoPandas under `backends/open_source/`) and a new adapter. Core code and its tests don't change.
- **One concern per module,** with small functions, type hints and docstrings throughout.

ArcGIS adds the `.pyt` file's folder to `sys.path`, so the package placed beside the toolbox can be imported directly.

```
solar-site-suitability/
├── SolarSiteSelection.pyt            # ArcGIS Pro adapter ONLY: parameters, messages, glue
├── solar_suitability/
│   ├── __init__.py
│   ├── core/                         # platform-neutral, no arcpy
│   │   ├── config.py                 # target CRS, endpoints, defaults, scoring constants, dirs
│   │   ├── types.py                  # BBox, CRS, ToolParameters, Weights, SiteResult dataclasses
│   │   ├── validation.py             # pure validation rules → list of (param name, message)
│   │   ├── study_area.py             # StudyArea value object, bbox reprojection helpers
│   │   ├── interfaces.py             # GeoBackend and Reporter protocols
│   │   └── logging_setup.py          # file logging + Reporter bridge
│   ├── acquisition/                  # downloads, no arcpy
│   │   ├── http.py                   # session, retries, streamed download, cache
│   │   ├── tnm.py                    # TNM products query, paging, tile selection
│   │   ├── feature_service.py        # ArcGIS REST extent query + paging → GeoJSON/Esri JSON files
│   │   └── sources.py                # DataSource classes (DEM, irradiance, transmission, PAD-US, NWI)
│   ├── analysis/                     # model logic expressed via GeoBackend, no arcpy
│   │   ├── preprocessing.py          # project, clip, resample sequence
│   │   ├── exclusions.py             # build_exclusion_mask()
│   │   ├── scoring.py                # score_* functions, weighted_overlay()
│   │   └── sites.py                  # extract_sites(), rank_sites(), join_parcels()
│   ├── pipeline.py                   # run(params, backend, reporter)
│   ├── reporting/                    # phase 5
│   │   └── summary.py                # platform-neutral report data; layout export lives in backend
│   └── backends/
│       └── arcgis/                   # the ONLY arcpy code outside the .pyt
│           ├── backend.py            # ArcGISBackend(GeoBackend)
│           ├── raster_ops.py         # project/clip/mosaic/slope/aspect/rescale/map algebra
│           ├── vector_ops.py         # import JSON, buffer, clip, dissolve, spatial join
│           ├── study_area.py         # study area from a layer or the current map extent
│           └── layout.py             # phase 5: PDF layout export, publishing
├── tests/
│   ├── conftest.py                   # FakeBackend, FakeReporter, .pyt loader + arcpy stub
│   ├── unit/                         # core, acquisition, analysis with FakeBackend (no arcpy)
│   ├── integration/                  # @pytest.mark.arcgis: ArcGISBackend + real arcpy
│   └── fixtures/                     # sample TNM JSON, tiny rasters
├── downloads/                        # cache (git-ignored)
└── logs/                             # run logs (git-ignored)
```

### 4.1 Reuse and migration

| Existing | Becomes |
|---|---|
| `data_source.py` → `DataSource`, `DEMDataSource` | `solar_suitability/acquisition/sources.py`; arcpy clip/delete code moves to `backends/arcgis/` |
| `_old/usgs.py` → `PRODUCTS_URL`, `query_elevation_products()` | `acquisition/tnm.py` (bbox from `StudyArea`, paging, dataset filter); `PRODUCTS_URL` → `core/config.py` |
| `_old/usgs.py` → `SAN_DIEGO_BBOX` | Test fixture for integration tests |
| `_old/usgs.py` → `set_map_extent()` | Dropped; `backends/arcgis/study_area.py` builds the study area from the current map extent instead |
| Weight check in `SolarSiteSelection.pyt` `updateMessages` | Rule moves to `core/validation.py`; the `.pyt` only shows its messages |
| `_old/san_diego_bbox.geojson` | `tests/fixtures/` study-area polygon |
| `tests/test_toolbox.py` `FakeParameter` and `.pyt` loader fixture | Moved to `tests/conftest.py` and reused |
| `tests/test_data_source.py` arcpy stub | Moved to `tests/conftest.py` and extended |
| Empty `src/` directory | Removed |

### 4.2 Key types

```python
# core/types.py — plain values, no arcpy
@dataclass(frozen=True)
class BBox:
    xmin: float; ymin: float; xmax: float; ymax: float
    crs: CRS                                  # e.g. CRS(epsg=4326) or CRS(esri=102003)

@dataclass(frozen=True)
class StudyArea:
    boundary_path: str                        # polygon dataset in the target CRS (written by the backend)
    bbox: BBox                                # target CRS (Albers), for extent settings
    wgs84_bbox: BBox                          # for REST APIs

# core/interfaces.py
class GeoBackend(Protocol):
    def project_raster(self, src: str, crs: CRS, cell_size: float, out: str) -> str: ...
    def clip_raster(self, src: str, boundary: str, out: str) -> str: ...
    def mosaic(self, tiles: list[str], out: str) -> str: ...
    def slope_percent(self, dem: str, out: str) -> str: ...
    def euclidean_distance(self, features: str, out: str) -> str: ...
    # … one method per GIS operation the analysis needs

class Reporter(Protocol):
    def info(self, msg: str) -> None: ...
    def warning(self, msg: str) -> None: ...
    def error(self, msg: str) -> None: ...
    def progress(self, step: int, total: int, label: str) -> None: ...
```

The ArcGIS adapter builds the `StudyArea` with `backends/arcgis/study_area.py`. From a polygon layer, it dissolves the features (or the current selection) and projects them. From the current map extent, it reads `ArcGISProject("CURRENT").activeView.camera.getExtent()`. Either way, the core receives only plain values.

---

## 5. Data acquisition

### 5.1 `DataSource` base class (revised)

```python
# acquisition/sources.py — no arcpy
class DataSource(ABC):
    def __init__(self, name: str, study_area: StudyArea, backend: GeoBackend,
                 cache_dir: Path, layer: str | None = None) -> None: ...

    def prepare(self) -> str:
        """Template method: use the supplied layer or fetch(); then project(); then clip()."""

    @abstractmethod
    def fetch(self) -> list[Path]: ...  # download raw files into the cache (requests only)

    def project(self) -> None: ...      # self.backend.project_raster / project_features
    def clip(self) -> None: ...         # self.backend.clip_raster / clip_features
    def delete(self) -> None: ...       # self.backend.delete
```

Changes from the current class:
- The constructor takes a `StudyArea` instead of four raw coordinates. This fixes a current bug: `clip()` builds its clip polygon from latitude/longitude numbers but labels it with the dataset's own coordinate system, so clipping goes wrong once data is projected.
- All GIS work goes through `backend`. In the ArcGIS backend, raster clip uses `arcpy.management.Clip(..., clipping_geometry="ClippingGeometry")` and vector clip uses `arcpy.analysis.Clip`. `fetch()` only downloads files, so the class has no arcpy dependency.
- `fetch()` becomes abstract, so the base class can't be instantiated by mistake.
- Downloads are cached under `downloads/<source>/` and reused when present.

### 5.2 `DEMDataSource`: TNM API, download, mosaic

1. **Query:** `GET https://tnmaccess.nationalmap.gov/api/v1/products` with:
   - `bbox` = `xmin,ymin,xmax,ymax`, taken from `study_area.wgs84_bbox`
   - `datasets` = `National Elevation Dataset (NED) 1/3 arc-second`
   - `prodFormats` = `GeoTIFF`
   - `max` = 100, paging with `offset` until `total` is reached
   - Timeout of 30 s, and `response.raise_for_status()`
2. **Select:** one item per 1° × 1° tile; keep the newest by `publicationDate` and drop duplicates.
3. **Download:** stream each `downloadURL` with `requests` into `downloads/dem/<tile>.tif`. Use `.part` temp files with an atomic rename, retry 3× with backoff, and skip tiles already cached.
Steps 1–3 are plain Python in `acquisition/tnm.py` and `acquisition/http.py`. Steps 4–7 are `GeoBackend` calls; the ArcPy tools named are the ArcGIS backend's implementation.

4. **Mosaic:** `arcpy.management.MosaicToNewRaster` (32-bit float, 1 band, mosaic method `MEAN`) into the scratch geodatabase.
5. **Project:** `arcpy.management.ProjectRaster` to ESRI:102003 at `cell_size`, using bilinear resampling.
6. **Clip** to the study area. The result becomes the **snap raster** for every later step.
7. **Derive:** `Slope` (percent rise) and `Aspect` from the projected DEM.

### 5.3 Other sources

| Source | Class | Acquisition |
|---|---|---|
| Solar irradiance (GHI) | `IrradianceDataSource(FeatureServiceDataSource)` | Extent query of NREL PSM v3 annual-average GHI polygons (4 km cells, field `ghi_mean`), then `PolygonToRaster` on `ghi_mean` at the 4 km native size, `ProjectRaster` (bilinear) to `cell_size`, and clip |
| Transmission lines | `TransmissionDataSource(FeatureServiceDataSource)` | Extent query of HIFLD transmission lines (field `VOLTAGE`, plus optional minimum-voltage filter) |
| PAD-US | `ProtectedLandsDataSource(FeatureServiceDataSource)` | Extent query of the PAD-US 4.1 Fee layer with `where="GAP_Sts IN ('1','2')"` (optionally `'3'`) |
| NWI wetlands | `WetlandsDataSource(FeatureServiceDataSource)` | Extent query of the USFWS Wetlands layer (optionally excluding `WETLAND_TYPE` values such as `Riverine`) |

`FeatureServiceDataSource` sends the WGS84 envelope as `geometry` with `geometryType=esriGeometryEnvelope`, `inSR=4326` and `spatialRel=esriSpatialRelIntersects`. It pages with `resultOffset`/`resultRecordCount` when the layer's `advancedQueryCapabilities.supportsPagination` is true. Otherwise it fetches `returnIdsOnly` and then requests features in `maxRecordCount`-sized `objectIds` batches. Pages are saved as Esri JSON files in the cache, with no arcpy needed. The backend then imports them; in the ArcGIS backend this uses `arcpy.conversion.JSONToFeatures`.

### 5.4 Verified endpoints (tested 2026-12-14, San Diego bbox `-117.35, 32.55, -116.90, 33.15`)

| Input | Endpoint (goes in `config.py`) | Result |
|---|---|---|
| **DEM** | `https://tnmaccess.nationalmap.gov/api/v1/products` with `datasets=National Elevation Dataset (NED) 1/3 arc-second`, `prodFormats=GeoTIFF` | ✅ 18 products across 2 tiles (`n33w117`, `n33w118`) and later editions of the same tiles. Newest edition is 2026-09-15. Tiles are GeoTIFFs on `prd-tnm.s3.amazonaws.com`, about 60–480 MB each; a test HEAD request to one returned 200 |
| DEM (fallback) | `https://elevation.nationalmap.gov/arcgis/rest/services/3DEPElevation/ImageServer` | ✅ Live. Usable with `arcpy.management.MakeImageServerLayer` + `CopyRaster` if tile downloads fail |
| **Solar irradiance** | `https://services.arcgis.com/cJ9YHowT8TU7DUyn/ArcGIS/rest/services/SolarRenewableResource/FeatureServer/0` | ✅ 148 polygons. `ghi_mean` is the annual average daily GHI in kWh/m²/day (for example 5.45). NREL PSM v3, 1998–2019, 0.038° cells. Last edited 2022-01-30; hosted on ArcGIS Online by a third party, not by NREL itself |
| **Transmission lines** | `https://arcgis.netl.doe.gov/server/rest/services/Hosted/Energy_Transition_Atlas_493d6/FeatureServer/18` (DOE NETL copy of HIFLD) | ✅ 167 lines, last edited 2026-04-18; same schema as HIFLD (`VOLTAGE`, `VOLT_CLASS`, `OWNER`, `SUB_1`, `SUB_2`) |
| Transmission (fallback) | `https://services1.arcgis.com/Hp6G80Pky0om7QvQ/arcgis/rest/services/Electric_Power_Transmission_Lines/FeatureServer/0` (original HIFLD Open) | ⚠️ Still answers, but last edited 2023-09-05 and returns only 39 lines for the same area, so it is incomplete or stale |
| **Protected lands** | `https://edits.nationalmap.gov/arcgis/rest/services/PAD-US/PAD_US_4_1/MapServer/0` (USGS, `PADUS4_1Fee`) | ✅ 1,277 polygons; has `GAP_Sts`, `Own_Type`, `Mang_Name`, `Des_Tp`, `Pub_Access`. Only the Fee layer is published; easements are not included |
| **Wetlands** | `https://fwspublicservices.wim.usgs.gov/wetlandsmapservice/rest/services/Wetlands/MapServer/0` (USFWS NWI) | ✅ 14,774 polygons; fields `ATTRIBUTE`, `WETLAND_TYPE`, `ACRES`. `maxRecordCount` is 500, so this area needs about 30 requests |

Rejected candidates:
- `www.nrel.gov/gis/...` no longer resolves. NREL was renamed the National Laboratory of the Rockies (NLR) in December 2025, and the old GIS download pages, including `nsrdbv3_ghi.zip`, return 404 at `www.nlr.gov`.
- Virginia DEQ's GHI image service covers Virginia only.
- NRCan's North America GHI layer offers only 0.5 kWh classes.
- The EIA Energy Atlas URL tried returned "Invalid URL".
- The ArcGIS Online "USGS_ProtectedAreas" layer was not found.

> **Risk:** the irradiance and transmission sources are copies hosted by third parties (an ArcGIS Online organization and DOE NETL), not the original publishers, so they can move or go stale without notice. Every URL lives only in `config.py`, an integration test checks each one, and for every criterion the user can supply a layer from the map instead. A longer-term irradiance option is the NLR NSRDB API (`developer.nlr.gov`), which needs a free API key and returns point time series rather than a raster.

---

## 6. Processing details

The analysis modules (`analysis/*.py`) describe *what* to compute and call `GeoBackend` methods. The ArcPy tool names below say *how* `ArcGISBackend` (`backends/arcgis/`) carries out each step. Another backend would map the same methods to GDAL, rasterio or GeoPandas.

### 6.1 Analysis environment (`ArcGISBackend.analysis_environment()`)

The core asks for an environment through `backend.analysis_environment(crs, cell_size, snap_raster, bbox, boundary)`, a context manager. The ArcGIS backend implements it as:

```python
arcpy.env.outputCoordinateSystem = arcpy.SpatialReference(102003)
arcpy.env.cellSize = cell_size
arcpy.env.snapRaster = dem_projected
arcpy.env.extent = study_area.extent
arcpy.env.mask = study_area.polygon
arcpy.env.scratchWorkspace = <project scratch gdb>
arcpy.env.parallelProcessingFactor = "75%"
arcpy.env.overwriteOutput = True
```

The environment is set inside an `arcpy.EnvManager(...)` context, so the user's session settings are left as they were. Intermediate rasters and features go to `memory/` where possible.

### 6.2 Exclusion mask (`exclusions.build_exclusion_mask`)

```python
slope_ok     = Con(slope <= max_slope, 1, 0)
setback_ok   = mask_outside(buffer(transmission, setback))         # 1 outside buffer, 0 inside
protected_ok = mask_outside(buffer(protected_lands, exclusion_buffer))
wetland_ok   = mask_outside(buffer(wetlands, exclusion_buffer))
exclusion_mask = slope_ok * setback_ok * protected_ok * wetland_ok
```

Each call above is a `GeoBackend` method (`backend.threshold`, `backend.buffer`, `backend.mask_outside`, `backend.multiply`). In the ArcGIS backend, `mask_outside` runs `FeatureToRaster` with a constant field, followed by `Con(IsNull(r), 1, 0)`. NoData outside the features therefore becomes "allowed".

### 6.3 Scoring (`scoring.py`)

| Function | Output (1–10) |
|---|---|
| `score_slope(slope, max_slope)` | `RescaleByFunction(slope, TfLinear(0, max_slope), 10, 1)` |
| `score_aspect(aspect)` | `Reclassify` by compass sector, flat (−1) = 10 |
| `score_terrain(slope_s, aspect_s)` | `slope_s * TERRAIN_SLOPE_SHARE + aspect_s * (1 - TERRAIN_SLOPE_SHARE)` (default 0.5) |
| `score_irradiance(ghi)` | `RescaleByFunction(ghi, TfLinear(ghi.min, ghi.max), 1, 10)` |
| `score_grid_proximity(lines)` | `EuclideanDistance` → `RescaleByFunction(dist, TfExponential, 10, 1)`, reaching 1 at `MAX_GRID_DISTANCE` (default 10 mi) |
| `weighted_overlay(mask, scores, weights)` | `mask * (Σ w·s) / 100` |

### 6.4 Site extraction and ranking (`sites.py`)

1. `Con(suitability >= score_threshold, 1)` → `RasterToPolygon` (`simplify="NO_SIMPLIFY"`).
2. `Dissolve`, then `MultipartToSinglepart` to get contiguous patches.
3. `CalculateGeometryAttributes` → `acres` (`AREA_GEODESIC`, acres); keep patches with `acres >= min_site_acres`.
4. `ZonalStatisticsAsTable` (MEAN, MAX) of suitability per site, then `JoinField`.
5. Rank by `mean_score` (descending), then `acres` (descending); write `rank` and `site_id`.
6. If parcels were given: `SpatialJoin` (`INTERSECT`, one-to-many) to attach `owner`, `apn` and `parcel_acres`, using a field map with configurable source field names.
7. Write `candidate_sites` to `output_workspace` and add it to the active map with a graduated symbology layer file.

### 6.5 Orchestration (`pipeline.run`)

```python
# pipeline.py — no arcpy
def run(params: ToolParameters, backend: GeoBackend, reporter: Reporter) -> str:
    study_area = params.study_area                       # built by the platform adapter
    sources = build_sources(params, study_area, backend)  # DEM first (snap raster)
    dem = sources[0].prepare()
    with backend.analysis_environment(TARGET_CRS, params.cell_size, dem,
                                      study_area.bbox, study_area.boundary_path):
        prepared = {s.name: s.prepare() for s in sources}
        mask = build_exclusion_mask(prepared, params, backend)
        scores = build_scores(prepared, params, backend)
        suitability = weighted_overlay(mask, scores, params.weights, backend)
        sites = extract_sites(suitability, params, backend)
        return finalize_outputs(sites, params, backend, reporter)
```

The ArcGIS adapter (`SolarSiteSelection.pyt`) does four things in `execute()`:
1. Converts the ArcGIS parameter list into `ToolParameters`.
2. Builds the `StudyArea` with `backends/arcgis/study_area.py`.
3. Creates an `ArcGISBackend` and a `Reporter` that forwards to `arcpy.AddMessage`.
4. Calls `run()`, then adds the result to the map.

Neither the pipeline nor the analysis modules touch ArcGIS objects, so they are tested in plain pytest with a `FakeBackend` that records the calls.

---

## 7. Error handling, logging and performance

- **Logging:** the standard `logging` module writes to `logs/run_<timestamp>.log`. A handler forwards records to the platform's `Reporter`. In ArcGIS Pro, that reporter calls `arcpy.AddMessage`, `AddWarning` and `AddError`, so messages appear in the geoprocessing pane. Each step logs its parameters, timing and output.
- **Errors:**
  - Network failures raise `DataAcquisitionError`, naming the source and suggesting the user supply a map layer instead.
  - `arcpy.ExecuteError` messages are surfaced in full.
  - Validation errors are caught before `execute()`.
- **Cleanup:** scratch data is deleted in `finally`; the download cache is kept on purpose.
- **Performance:**
  - Rasters and features stay in the `memory/` workspace.
  - Parallel processing factor is set to 75 %.
  - Downloads are cached tile by tile, so reruns are fast.
  - Rasters are processed at the user's cell size only.
  - Statewide runs may need chunking; that is noted as future work.
- **Progress:** `arcpy.SetProgressor("step", ...)` advances one step per pipeline stage.

---

## 8. Testing strategy

| Level | Scope | How |
|---|---|---|
| **Unit** | Parameters and validation, `StudyArea` math, TNM query building/paging/tile selection, `DataSource.prepare()` flow, scoring expressions, ranking logic | Run in plain pytest with no arcpy at all. Core, acquisition and analysis tests use `FakeBackend` and `FakeReporter`. Only the `.pyt` adapter tests keep the arcpy stub (the existing `FakeParameter` pattern, moved to `conftest.py`). `requests.get` is mocked with `monkeypatch` and fixtures in `tests/fixtures/*.json` |
| **Integration** | Real ArcPy runs over the small San Diego extent `(-117.35, 32.55, -116.90, 33.15)` | Marked `@pytest.mark.arcgis` and skipped automatically without arcpy, Spatial Analyst or network access. Covers DEM download → mosaic → slope, and a full pipeline run on tiny fixture rasters |
| **Acceptance** | ArcGIS Pro UI | Toolbox opens, the dialog shows the parameter groups, validation messages appear, and an end-to-end run adds ranked candidate sites to the map |

Run with:

```powershell
& "C:/Users/win/AppData/Local/Programs/ArcGIS/Pro/bin/Python/envs/arcgispro-py3/python.exe" -m pytest            # all
& "C:/Users/win/AppData/Local/Programs/ArcGIS/Pro/bin/Python/envs/arcgispro-py3/python.exe" -m pytest -m "not arcgis"
```

Development follows the project's existing test-first approach: write a failing test, implement, then refactor.

---

## 9. Implementation phases

Each phase is developed test-first and ends with all tests passing and a commit.

| Phase | Scope | Done when |
|---|---|---|
| **0. Housekeeping** | Commit the current `DEMDataSource`. Create the `solar_suitability/` package with its `core`, `acquisition`, `analysis` and `backends/arcgis` layers, plus the `GeoBackend` and `Reporter` protocols and `FakeBackend`. Move `DataSource` into it. Restore the `usgs.py` logic and move fixtures. Shared `conftest.py`. Remove `src/` and `_old/`. Add `downloads/` and `logs/` to `.gitignore` | Existing tests pass from the new layout |
| **1. Toolbox interface** | New parameter set (section 3), validation, name-based lookup, licence check, tool rename, `StudyArea` (layer and map extent), `ToolParameters` | Unit tests for every validation rule; the toolbox opens in Pro |
| **2. DEM end to end** | TNM query with paging, tile selection, cached download, mosaic, project, clip, slope, aspect | Integration test produces a clipped Albers slope raster for San Diego |
| **3. Remaining sources** | `FeatureServiceDataSource`; transmission, PAD-US, NWI, NREL GHI; user-layer fallback for every source | Each source prepares projected, clipped data for San Diego |
| **4. Analysis** | Exclusion mask, scoring, weighted overlay, site extraction, ranking, parcel join, `pipeline.run()` wired into `execute()` | Full tool run in Pro outputs ranked candidate sites |
| **5. Reporting and publishing** | `arcpy.mp` layout export to PDF (map, legend, top-5 table); optional publishing via `arcgis.gis` as a hosted feature layer | PDF generated; layer visible in ArcGIS Online |
| **6. Hardening and write-up** | Logging polish, performance on larger areas, README and toolbox help metadata, blog article with architecture diagram | Documentation complete; clean run on a county-sized area |

---

## 10. Open items

| Item | Notes |
|---|---|
| Dataset endpoints and licensing | Endpoints verified 2026-12-14 (section 5.4). Still to confirm: terms of use for the third-party irradiance and transmission copies; whether the 2022 GHI copy is recent enough |
| Scoring defaults | Proposed: weights 30/40/30, max slope 5 %, 100 ft setback, 10 mi grid decay, score ≥ 8, ≥ 100 acres. To be tuned after the first full runs |
| PAD-US GAP statuses | Decide whether GAP 3 lands (multiple use) are excluded |
| Parcel data | County-specific and user-supplied; source field names are configurable |
| Substations | Notes mention proximity to substations as well as lines; a substation dataset could be added as a further factor later |
| Enterprise extensions | Docker or serverless (AWS Lambda / Azure Functions) packaging and an Operations Dashboard are described in `notes` as future work |

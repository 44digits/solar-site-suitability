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

---

## 4. Code architecture

ArcGIS adds the `.pyt` file's folder to `sys.path`, so a package placed beside the toolbox can be imported directly. The `.pyt` file stays a thin GUI layer; all logic lives in a package that can be tested on its own.

```
solar-site-suitability/
├── SolarSiteSelection.pyt        # GUI: parameters, validation, execute() → pipeline.run()
├── solar_suitability/
│   ├── __init__.py
│   ├── config.py                 # target SR, endpoints, scoring constants, cache/log dirs
│   ├── study_area.py             # StudyArea: polygon + extents in Albers and WGS84
│   ├── data_sources/
│   │   ├── __init__.py
│   │   ├── base.py               # DataSource (abstract) – moved from data_source.py
│   │   ├── dem.py                # DEMDataSource – TNM API, download, mosaic
│   │   ├── irradiance.py         # IrradianceDataSource – NREL GHI raster
│   │   ├── feature_service.py    # FeatureServiceDataSource – ArcGIS REST extent query
│   │   ├── transmission.py       # HIFLD transmission lines
│   │   ├── protected_lands.py    # PAD-US
│   │   └── wetlands.py           # NWI
│   ├── preprocessing.py          # analysis environment, project, clip, resample
│   ├── exclusions.py             # build_exclusion_mask()
│   ├── scoring.py                # score_* functions, weighted_overlay()
│   ├── sites.py                  # extract_sites(), rank_sites(), join_parcels()
│   ├── pipeline.py               # run(): orchestration, logging, cleanup
│   └── reporting.py              # phase 5: layout PDF, AGOL publishing
├── tests/
│   ├── conftest.py               # shared arcpy stub + module loaders
│   ├── unit/
│   ├── integration/              # @pytest.mark.arcgis
│   └── fixtures/                 # sample TNM JSON, tiny rasters
├── downloads/                    # cache (git-ignored)
└── logs/                         # run logs (git-ignored)
```

### 4.1 Reuse and migration

| Existing | Becomes |
|---|---|
| `data_source.py` → `DataSource`, `DEMDataSource` | `solar_suitability/data_sources/base.py` and `dem.py` |
| `_old/usgs.py` → `PRODUCTS_URL`, `query_elevation_products()` | Generalized into `dem.py` (bbox from `StudyArea`, paging, dataset filter) |
| `_old/usgs.py` → `SAN_DIEGO_BBOX` | Test fixture for integration tests |
| `_old/usgs.py` → `set_map_extent()` | Dropped; `StudyArea.from_map_extent()` replaces it |
| `_old/san_diego_bbox.geojson` | `tests/fixtures/` study-area polygon |
| `tests/test_toolbox.py` `FakeParameter` and `.pyt` loader fixture | Moved to `tests/conftest.py` and reused |
| `tests/test_data_source.py` arcpy stub | Moved to `tests/conftest.py` and extended |
| Empty `src/` directory | Removed |

### 4.2 Key types

```python
@dataclass(frozen=True)
class StudyArea:
    polygon: arcpy.Polygon            # in target SR (Albers)
    extent: arcpy.Extent              # Albers, for env.extent
    wgs84_bbox: tuple[float, float, float, float]   # xmin, ymin, xmax, ymax for REST APIs

    @classmethod
    def from_layer(cls, layer, target_sr) -> "StudyArea": ...
    @classmethod
    def from_map_extent(cls, target_sr) -> "StudyArea": ...   # ArcGISProject("CURRENT").activeView.camera.getExtent()
```

`from_layer` dissolves every feature (or the current selection) into one polygon. Each extent is projected with `Geometry.projectAs()`.

---

## 5. Data acquisition

### 5.1 `DataSource` base class (revised)

```python
class DataSource(ABC):
    def __init__(self, name: str, study_area: StudyArea, workspace: str,
                 cache_dir: Path, layer: str | None = None) -> None: ...

    def prepare(self) -> str:
        """Template method: use the supplied layer or fetch(); then project(); then clip()."""

    @abstractmethod
    def fetch(self) -> bool: ...      # download into cache, set self.data

    def project(self) -> None: ...    # to ESRI:102003 (ProjectRaster / Project)
    def clip(self) -> None: ...       # to study_area.polygon
    def delete(self) -> None: ...     # existing behaviour kept
```

Changes from the current class:
- The constructor takes a `StudyArea` instead of four raw coordinates. This fixes a current bug: `clip()` builds its clip polygon from latitude/longitude numbers but labels it with the dataset's own coordinate system, so clipping goes wrong once data is projected.
- Raster clip uses `arcpy.management.Clip(in, "#", out, study_area.polygon, clipping_geometry="ClippingGeometry")`. Vector clip uses `arcpy.analysis.Clip`.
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

`FeatureServiceDataSource` sends the WGS84 envelope as `geometry` with `geometryType=esriGeometryEnvelope`, `inSR=4326` and `spatialRel=esriSpatialRelIntersects`. It pages with `resultOffset`/`resultRecordCount` when the layer's `advancedQueryCapabilities.supportsPagination` is true. Otherwise it fetches `returnIdsOnly` and then requests features in `maxRecordCount`-sized `objectIds` batches. Features are written with `arcpy.conversion.JSONToFeatures`.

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

### 6.1 Analysis environment (`preprocessing.configure_environment`)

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

`mask_outside` runs `FeatureToRaster` with a constant field, followed by `Con(IsNull(r), 1, 0)`. NoData outside the features therefore becomes "allowed".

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
def run(params: ToolParameters, messenger) -> str:
    study_area = build_study_area(params)
    with analysis_environment(study_area, params.cell_size):
        sources = build_sources(params, study_area)     # DEM first (snap raster)
        prepared = {s.name: s.prepare() for s in sources}
        mask = build_exclusion_mask(prepared, params)
        scores = build_scores(prepared, params)
        suitability = weighted_overlay(mask, scores, params.weights)
        sites = extract_sites(suitability, params)
        return finalize_outputs(sites, params)
```

`ToolParameters` is a dataclass built from the ArcGIS parameter list in `execute()`. The pipeline never touches ArcGIS parameter objects directly, which keeps it testable.

---

## 7. Error handling, logging and performance

- **Logging:** the standard `logging` module writes to `logs/run_<timestamp>.log`. A custom handler forwards records to `arcpy.AddMessage`, `AddWarning` and `AddError`, so messages appear in the geoprocessing pane. Each step logs its parameters, timing and output.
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
| **Unit** | Parameters and validation, `StudyArea` math, TNM query building/paging/tile selection, `DataSource.prepare()` flow, scoring expressions, ranking logic | Run in plain pytest with an arcpy stub (the existing `FakeParameter` and stub-module pattern, moved to `conftest.py`). `requests.get` is mocked with `monkeypatch` and fixtures in `tests/fixtures/*.json` |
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
| **0. Housekeeping** | Commit the current `DEMDataSource`. Create the `solar_suitability/` package and move `DataSource` into it. Restore the `usgs.py` logic and move fixtures. Shared `conftest.py`. Remove `src/` and `_old/`. Add `downloads/` and `logs/` to `.gitignore` | Existing tests pass from the new layout |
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

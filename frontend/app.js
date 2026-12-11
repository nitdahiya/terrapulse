/* TerraPulse Interactive Web GIS Frontend (Leaflet + Leaflet.draw + Chart.js) */

(() => {
  "use strict";

  // -------------------------------------------------------------------------
  // State
  // -------------------------------------------------------------------------
  let presets = [];
  let currentData = null;
  let customGeoJSON = null;
  let pickPointMode = false;

  let activeMode = "single"; // 'single' | 'swipe'
  let activeLayerKey = "stress";
  let swipeFraction = 0.5;
  let gradientTab = "slope"; // 'slope' | 'elev'

  // Leaflet references
  let map;
  let drawnItems;
  let previewLayer = null;
  let aoiResultLayer = null;
  let singleOverlay = null;
  let swipeBeforeOverlay = null;
  let swipeAfterOverlay = null;

  // Chart.js instances
  let chartAspect = null;
  let chartTimeSeries = null;
  let chartGradient = null;

  // Legend metadata per raster layer
  const LAYER_META = {
    stress: {
      title: "Composite Vegetation Stress (0–100)",
      gradient: "linear-gradient(90deg, rgb(22,163,74), rgb(132,204,22), rgb(234,179,8), rgb(249,115,22), rgb(185,28,28))",
      ticks: ["0 (Healthy)", "50 (Moderate)", "100 (Severe)"],
      desc: "Weighted canopy stress combining Topo-EVI vigor, NDMI moisture, NDRE chlorophyll, and 3-yr seasonal departure.",
    },
    evi_corr: {
      title: "Topo-Corrected EVI (SCS+C Normalized)",
      gradient: "linear-gradient(90deg, rgb(140,81,10), rgb(216,179,101), rgb(246,232,195), rgb(166,217,106), rgb(26,152,80), rgb(0,68,27))",
      ticks: ["0.05 (Sparse)", "0.35 (Moderate)", "0.65+ (Dense)"],
      desc: "Enhanced Vegetation Index after canopy-stratified 30m DEM topographic illumination normalization.",
    },
    evi_raw: {
      title: "Raw Uncorrected EVI",
      gradient: "linear-gradient(90deg, rgb(140,81,10), rgb(216,179,101), rgb(246,232,195), rgb(166,217,106), rgb(26,152,80), rgb(0,68,27))",
      ticks: ["0.05 (Sparse)", "0.35 (Moderate)", "0.65+ (Dense)"],
      desc: "Standard EVI prior to 30m Copernicus DEM illumination normalization.",
    },
    evi_diff: {
      title: "Topographic Adjustment ΔEVI (Corrected − Raw)",
      gradient: "linear-gradient(90deg, rgb(178,24,43), rgb(239,138,98), rgb(247,247,247), rgb(103,169,207), rgb(33,102,172))",
      ticks: ["-0.10", "0.00 (Flat / No Bias)", "+0.10"],
      desc: "Blue = shaded slope boosted; Red = coarse-DEM over-brightening reduced; White = zero change (flat terrain).",
    },
    ndvi: {
      title: "Normalized Difference Vegetation Index (NDVI)",
      gradient: "linear-gradient(90deg, rgb(140,81,10), rgb(216,179,101), rgb(246,232,195), rgb(166,217,106), rgb(26,152,80), rgb(0,68,27))",
      ticks: ["0.05 (Bare)", "0.45 (Shrub/Crop)", "0.85 (Forest)"],
      desc: "Photosynthetic greenness ratio (B08 − B04) / (B08 + B04).",
    },
    ndmi: {
      title: "Canopy Moisture Index (NDMI — NIR/SWIR1)",
      gradient: "linear-gradient(90deg, rgb(158,1,66), rgb(244,109,67), rgb(254,224,139), rgb(224,243,248), rgb(69,117,180), rgb(8,48,107))",
      ticks: ["-0.15 (Water Stress)", "0.15 (Moist)", "0.45 (High Turgor)"],
      desc: "Detects leaf water content & drought stress via SWIR1 absorption before chlorophyll drops.",
    },
    ndre: {
      title: "Red-Edge Chlorophyll Index (NDRE — B8A/B05)",
      gradient: "linear-gradient(90deg, rgb(140,81,10), rgb(216,179,101), rgb(246,232,195), rgb(166,217,106), rgb(26,152,80), rgb(0,68,27))",
      ticks: ["0.05 (Low Chl)", "0.30 (Healthy)", "0.55+ (Vigorous)"],
      desc: "Sensitive to early canopy chlorophyll decline, nitrogen deficiency, and dense-forest health.",
    },
    anomaly: {
      title: "3-Year Same-Season Historical Anomaly",
      gradient: "linear-gradient(90deg, rgb(178,24,43), rgb(239,138,98), rgb(247,247,247), rgb(103,169,207), rgb(33,102,172))",
      ticks: ["-0.20 (Deficit)", "0.00 (Normal)", "+0.20 (Surplus)"],
      desc: "Departure of current NDVI + NDMI from the 3-year historical average for this exact calendar window.",
    },
    rgb_corr: {
      title: "Sentinel-2 True Color Composite (Topo-Normalized)",
      gradient: "linear-gradient(90deg, #1e293b, #4d7c0f, #ecfccb)",
      ticks: ["Dark Canopy", "Mid Reflectance", "Bright Surface"],
      desc: "Natural-color B04/B03/B02 composite after 30m terrain normalization.",
    },
    slope: {
      title: "Terrain Slope Steepness (° — Copernicus DEM 30m)",
      gradient: "linear-gradient(90deg, rgb(30,41,59), rgb(14,165,233), rgb(250,204,21), rgb(249,115,22), rgb(220,38,38))",
      ticks: ["0° (Flat)", "21° (Moderate-Steep)", "42°+ (Cliff/Ridge)"],
      desc: "Derived via Horn's 3×3 finite-difference operator in local metric UTM coordinates.",
    },
    hillshade: {
      title: "Solar Incidence Cosine (cos i)",
      gradient: "linear-gradient(90deg, #090d16, #64748b, #f8fafc)",
      ticks: ["0.0 (Grazing/Shadow)", "0.5 (Oblique)", "1.0 (Direct Sun)"],
      desc: "Exact local solar illumination geometry at the moment of Sentinel-2 overpass.",
    },
  };

  // -------------------------------------------------------------------------
  // Map Setup
  // -------------------------------------------------------------------------
  function initMap() {
    const esriSat = L.tileLayer(
      "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
      { maxZoom: 18, attribution: "Tiles &copy; Esri" }
    );
    const openTopo = L.tileLayer(
      "https://{s}.tile.opentopomap.org/{z}/{x}/{y}.png",
      { maxZoom: 17, attribution: "&copy; OpenTopoMap contributors" }
    );
    const cartoDark = L.tileLayer(
      "https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png",
      { maxZoom: 19, attribution: "&copy; OpenStreetMap &copy; CARTO" }
    );

    map = L.map("map", {
      center: [30.482, 79.215],
      zoom: 12,
      layers: [esriSat],
      zoomControl: true,
    });

    L.control.layers(
      {
        "Satellite Imagery (Esri)": esriSat,
        "Topographic Contours (OpenTopoMap)": openTopo,
        "Dark GIS Canvas (CARTO)": cartoDark,
      },
      null,
      { position: "topright" }
    ).addTo(map);

    L.control.scale({ metric: true, imperial: false, position: "bottomright" }).addTo(map);

    // Draw Layer & Controls
    drawnItems = new L.FeatureGroup();
    map.addLayer(drawnItems);

    const drawControl = new L.Control.Draw({
      position: "topleft",
      draw: {
        polygon: {
          allowIntersection: false,
          showArea: true,
          shapeOptions: { color: "#38bdf8", weight: 2, fillOpacity: 0.1 },
        },
        rectangle: {
          shapeOptions: { color: "#38bdf8", weight: 2, fillOpacity: 0.1 },
        },
        polyline: false,
        circle: false,
        marker: false,
        circlemarker: false,
      },
      edit: {
        featureGroup: drawnItems,
        remove: true,
      },
    });
    map.addControl(drawControl);

    map.on(L.Draw.Event.CREATED, (e) => {
      drawnItems.clearLayers();
      drawnItems.addLayer(e.layer);
      customGeoJSON = e.layer.toGeoJSON().geometry;
      if (previewLayer) {
        map.removeLayer(previewLayer);
        previewLayer = null;
      }
      document.getElementById("customPolyNotice").classList.remove("hidden");
      const center = e.layer.getBounds().getCenter();
      document.getElementById("inputLat").value = center.lat.toFixed(4);
      document.getElementById("inputLon").value = center.lng.toFixed(4);
    });

    map.on(L.Draw.Event.DELETED, () => {
      if (drawnItems.getLayers().length === 0) {
        clearCustomPolygon();
      }
    });

    map.on("click", (e) => {
      if (!pickPointMode) return;
      pickPointMode = false;
      document.getElementById("btnPickMapPoint").classList.remove("active");
      map.getContainer().style.cursor = "";
      clearCustomPolygon(false);
      document.getElementById("inputLat").value = e.latlng.lat.toFixed(4);
      document.getElementById("inputLon").value = e.latlng.lng.toFixed(4);
      updatePreviewFootprint(true);
    });

    map.on("move zoom zoomanim viewreset resize", updateSwipeClip);
  }

  function clearCustomPolygon(redrawPreview = true) {
    customGeoJSON = null;
    drawnItems.clearLayers();
    document.getElementById("customPolyNotice").classList.add("hidden");
    if (redrawPreview) updatePreviewFootprint(false);
  }

  function updatePreviewFootprint(panTo = false) {
    if (customGeoJSON) return;
    const lat = parseFloat(document.getElementById("inputLat").value);
    const lon = parseFloat(document.getElementById("inputLon").value);
    const radiusKm = parseFloat(document.getElementById("inputRadius").value);
    const shapeType = document.getElementById("inputShape").value;
    if (Number.isNaN(lat) || Number.isNaN(lon)) return;

    if (previewLayer) {
      map.removeLayer(previewLayer);
      previewLayer = null;
    }

    if (shapeType === "circle") {
      previewLayer = L.circle([lat, lon], {
        radius: radiusKm * 1000,
        color: "#38bdf8",
        weight: 2,
        dashArray: "6 5",
        fillOpacity: 0.06,
      }).addTo(map);
    } else {
      const dLat = radiusKm / 111.32;
      const dLon = radiusKm / (111.32 * Math.max(Math.cos((lat * Math.PI) / 180), 0.1));
      const bounds = [
        [lat - dLat, lon - dLon],
        [lat + dLat, lon + dLon],
      ];
      previewLayer = L.rectangle(bounds, {
        color: "#38bdf8",
        weight: 2,
        dashArray: "6 5",
        fillOpacity: 0.06,
      }).addTo(map);
    }

    if (panTo) {
      map.fitBounds(previewLayer.getBounds().pad(0.35));
    }
  }

  // -------------------------------------------------------------------------
  // Presets Loading
  // -------------------------------------------------------------------------
  async function loadPresets() {
    try {
      const res = await fetch("api/presets");
      const data = await res.json();
      presets = data.presets || [];
      const sel = document.getElementById("presetSelect");
      sel.innerHTML = "";

      const groups = {};
      presets.forEach((p) => {
        if (!groups[p.category]) groups[p.category] = [];
        groups[p.category].push(p);
      });

      Object.entries(groups).forEach(([cat, items]) => {
        const optgroup = document.createElement("optgroup");
        optgroup.label = cat;
        items.forEach((p) => {
          const opt = document.createElement("option");
          opt.value = p.id;
          opt.textContent = p.name;
          optgroup.appendChild(opt);
        });
        sel.appendChild(optgroup);
      });

      if (presets.length > 0) {
        applyPreset(presets[0].id);
      }
    } catch (err) {
      console.error("Failed to load presets:", err);
    }
  }

  function resetDateSelection() {
    document.getElementById("inputDate").value = "";
    const histSel = document.getElementById("sceneHistorySelect");
    histSel.disabled = true;
    histSel.innerHTML = '<option value="">Run analysis first</option>';
  }

  function showError(msg) {
    const el = document.getElementById("errorBanner");
    if (!msg) {
      el.textContent = "";
      el.classList.add("hidden");
      return;
    }
    el.textContent = msg;
    el.classList.remove("hidden");
  }

  function applyPreset(presetId) {
    const p = presets.find((x) => x.id === presetId);
    if (!p) return;
    clearCustomPolygon(false);
    resetDateSelection();
    showError("");
    document.getElementById("inputLat").value = p.lat.toFixed(4);
    document.getElementById("inputLon").value = p.lon.toFixed(4);
    document.getElementById("inputRadius").value = p.radius_km;
    document.getElementById("radiusVal").textContent = p.radius_km.toFixed(1);
    document.getElementById("presetDesc").innerHTML = `<strong>${p.elevation_range}:</strong> ${p.description}`;
    updatePreviewFootprint(true);
  }

  // -------------------------------------------------------------------------
  // Run Analysis
  // -------------------------------------------------------------------------
  async function runAnalysis(overrideDate = null) {
    const btn = document.getElementById("btnAnalyze");
    const btnText = document.getElementById("btnAnalyzeText");
    const loading = document.getElementById("loadingOverlay");

    const lat = parseFloat(document.getElementById("inputLat").value);
    const lon = parseFloat(document.getElementById("inputLon").value);
    const radiusKm = parseFloat(document.getElementById("inputRadius").value);
    const shapeType = document.getElementById("inputShape").value;
    const sensor = document.getElementById("sensorSelect").value;
    const targetDate = overrideDate !== null ? overrideDate : (document.getElementById("inputDate").value || null);
    const includeHistorical = document.getElementById("chkHistorical").checked;

    const payload = {
      sensor,
      radius_km: radiusKm,
      shape_type: shapeType,
      target_date: targetDate,
      include_historical: includeHistorical,
      use_cache: true,
    };

    if (customGeoJSON) {
      payload.aoi_geojson = customGeoJSON;
    } else {
      payload.lat = lat;
      payload.lon = lon;
    }

    showError("");
    btn.disabled = true;
    btnText.textContent = "Analyzing Satellite & DEM...";
    const isLandsatReq = sensor === "landsat-c2-l2";
    document.getElementById("loadingTitle").textContent = isLandsatReq
      ? "Fetching USGS Landsat 8/9 C2 L2 & Copernicus DEM..."
      : "Fetching Sentinel-2 L2A & Copernicus DEM...";
    document.getElementById("loadingSub").textContent = isLandsatReq
      ? "Running QA_PIXEL cloud masking, Horn 30m slope/aspect & full primary SCS+C topographic normalization"
      : "Running SCL cloud masking, Horn slope/aspect & 30m Copernicus DEM topographic normalization";
    loading.classList.remove("hidden");

    try {
      const resp = await fetch("api/analyze", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });

      if (!resp.ok) {
        const rawText = await resp.text();
        let detail = "";
        try {
          detail = JSON.parse(rawText).detail;
        } catch (_) {
          detail = resp.status === 502 || resp.status === 504
            ? `Gateway HTTP ${resp.status} — ensure TerraPulse container is up or check /api/selfcheck`
            : `HTTP ${resp.status}`;
        }
        throw new Error(detail || `HTTP ${resp.status}`);
      }

      const data = await resp.json();
      currentData = data;
      renderAnalysisResult(data);
    } catch (err) {
      showError(`Analysis Error: ${err.message}`);
      document.getElementById("sceneStatusPill").textContent = `Error: ${err.message}`;
    } finally {
      btn.disabled = false;
      btnText.textContent = "Run Terrain-Aware Analysis";
      loading.classList.add("hidden");
    }
  }

  // -------------------------------------------------------------------------
  // Render Map Overlays & Swipe Comparison
  // -------------------------------------------------------------------------
  function clearRasterOverlays() {
    [singleOverlay, swipeBeforeOverlay, swipeAfterOverlay, aoiResultLayer].forEach((lyr) => {
      if (lyr && map.hasLayer(lyr)) map.removeLayer(lyr);
    });
    singleOverlay = null;
    swipeBeforeOverlay = null;
    swipeAfterOverlay = null;
    aoiResultLayer = null;
  }

  function getOpacity() {
    return parseInt(document.getElementById("opacityRange").value, 10) / 100;
  }

  function renderMapLayers() {
    if (!currentData) return;
    clearRasterOverlays();
    if (previewLayer && map.hasLayer(previewLayer)) {
      map.removeLayer(previewLayer);
    }

    const bounds = currentData.aoi.leaflet_bounds;
    const opacity = getOpacity();
    const ov = currentData.overlays;

    // Draw crisp AOI outline
    aoiResultLayer = L.geoJSON(currentData.aoi.geojson, {
      style: { color: "#38bdf8", weight: 2, fillOpacity: 0.0 },
    }).addTo(map);

    const swipeUI = document.getElementById("swipeOverlayUI");

    if (activeMode === "single") {
      swipeUI.classList.add("hidden");
      const key = ov[activeLayerKey] ? activeLayerKey : "stress";
      singleOverlay = L.imageOverlay(ov[key], bounds, { opacity }).addTo(map);
      updateLegend(key);
    } else {
      swipeUI.classList.remove("hidden");
      const pair = document.getElementById("swipePairSelect").value;
      const leftKey = pair === "rgb" ? "rgb_raw" : "evi_raw";
      const rightKey = pair === "rgb" ? "rgb_corr" : "evi_corr";
      const isLandsat = currentData.sensor === "landsat-c2-l2";

      document.getElementById("swipeLabelLeft").textContent =
        pair === "rgb"
          ? (isLandsat ? "RAW LANDSAT RGB (Uncorrected)" : "SEN2COR 90M RGB")
          : (isLandsat ? "RAW LANDSAT EVI (Uncorrected)" : "SEN2COR 90M EVI");
      document.getElementById("swipeLabelRight").textContent =
        pair === "rgb"
          ? (isLandsat ? "SCS+C NORMALIZED RGB" : "30M DEM REFINED RGB")
          : (isLandsat ? "SCS+C TOPO-CORRECTED EVI" : "30M DEM REFINED EVI");

      swipeBeforeOverlay = L.imageOverlay(ov[leftKey], bounds, { opacity }).addTo(map);
      swipeAfterOverlay = L.imageOverlay(ov[rightKey], bounds, { opacity }).addTo(map);
      updateLegend(pair === "rgb" ? "rgb_corr" : "evi_corr");
      requestAnimationFrame(updateSwipeClip);
    }
  }

  function updateSwipeClip() {
    if (activeMode !== "swipe" || !swipeBeforeOverlay || !swipeAfterOverlay) return;
    const beforeEl = swipeBeforeOverlay.getElement();
    const afterEl = swipeAfterOverlay.getElement();
    const lineEl = document.getElementById("swipeLine");
    const stageEl = document.getElementById("map");
    if (!beforeEl || !afterEl || !stageEl) return;

    const mapRect = stageEl.getBoundingClientRect();
    const splitScreenX = mapRect.left + swipeFraction * mapRect.width;
    lineEl.style.left = `${(swipeFraction * 100).toFixed(2)}%`;

    const imgRect = beforeEl.getBoundingClientRect();
    if (imgRect.width <= 0) return;

    const pct = Math.max(0, Math.min(100, ((splitScreenX - imgRect.left) / imgRect.width) * 100));
    beforeEl.style.clipPath = `inset(0 ${(100 - pct).toFixed(2)}% 0 0)`;
    afterEl.style.clipPath = `inset(0 0 0 ${pct.toFixed(2)}%)`;
  }

  function initSwipeDragging() {
    const lineEl = document.getElementById("swipeLine");
    const stageEl = document.getElementById("map");
    let dragging = false;

    const onMove = (clientX) => {
      if (!dragging) return;
      const rect = stageEl.getBoundingClientRect();
      swipeFraction = Math.max(0.04, Math.min(0.96, (clientX - rect.left) / rect.width));
      requestAnimationFrame(updateSwipeClip);
    };

    lineEl.addEventListener("mousedown", (e) => {
      dragging = true;
      e.preventDefault();
      e.stopPropagation();
    });
    window.addEventListener("mousemove", (e) => onMove(e.clientX));
    window.addEventListener("mouseup", () => { dragging = false; });

    lineEl.addEventListener("touchstart", (e) => {
      dragging = true;
      e.stopPropagation();
    }, { passive: true });
    window.addEventListener("touchmove", (e) => {
      if (e.touches.length > 0) onMove(e.touches[0].clientX);
    }, { passive: true });
    window.addEventListener("touchend", () => { dragging = false; });
  }

  function updateLegend(layerKey) {
    const meta = LAYER_META[layerKey] || LAYER_META.stress;
    const leg = document.getElementById("mapLegend");
    leg.classList.remove("hidden");
    document.getElementById("legendTitle").textContent = meta.title;
    document.getElementById("legendGradient").style.background = meta.gradient;
    const ticks = document.getElementById("legendTicks");
    ticks.innerHTML = meta.ticks.map((t) => `<span>${t}</span>`).join("");
    document.getElementById("legendDesc").textContent = meta.desc;
  }

  // -------------------------------------------------------------------------
  // Render Right-Panel KPIs, Validation Card, & Charts
  // -------------------------------------------------------------------------
  function fmt(v, digits = 3) {
    return v === null || v === undefined || Number.isNaN(v) ? "N/A" : Number(v).toFixed(digits);
  }

  function stressLabel(score) {
    if (score === null || score === undefined) return { text: "Non-Veg / N/A", color: "#94a3b8" };
    if (score < 20) return { text: "Healthy Canopy", color: "#22c55e" };
    if (score < 40) return { text: "Mild Watch", color: "#84cc16" };
    if (score < 60) return { text: "Moderate Stress", color: "#eab308" };
    if (score < 80) return { text: "High Stress", color: "#f97316" };
    return { text: "Severe Stress", color: "#ef4444" };
  }

  function renderAnalysisResult(data) {
    const sc = data.scene;
    const ov = data.stats.overall;
    const tv = data.stats.topo_validation;

    // Status pill & resolution badge
    document.getElementById("sceneStatusPill").textContent =
      `${sc.scene_id} • ${sc.date} • Clear AOI: ${sc.aoi_clear_pct}% • ${data.elapsed_sec}s${data.cache_hit ? " (Cached)" : ""}`;
    document.getElementById("resBadge").textContent = `${data.aoi.resolution_m}m UTM`;

    // Populate recent available dates dropdown
    const histSel = document.getElementById("sceneHistorySelect");
    histSel.disabled = false;
    histSel.innerHTML = "";
    (sc.available_dates || []).forEach((d) => {
      const opt = document.createElement("option");
      opt.value = d.date;
      opt.textContent = `${d.date} (Cloud ${d.cloud_cover}%)`;
      if (d.date === sc.date) opt.selected = true;
      histSel.appendChild(opt);
    });

    // Enable anomaly & NDRE layer buttons only when available for this sensor/run
    const anomBtn = document.querySelector('.layer-btn[data-layer="anomaly"]');
    if (anomBtn) {
      anomBtn.disabled = !data.overlays.anomaly;
      anomBtn.style.opacity = data.overlays.anomaly ? "1" : "0.4";
    }
    const ndreBtn = document.querySelector('.layer-btn[data-layer="ndre"]');
    if (ndreBtn) {
      ndreBtn.disabled = !data.overlays.ndre;
      ndreBtn.style.opacity = data.overlays.ndre ? "1" : "0.4";
      if (!data.overlays.ndre && activeLayerKey === "ndre") {
        activeLayerKey = "stress";
        document.querySelectorAll(".layer-btn").forEach((b) => b.classList.toggle("active", b.dataset.layer === "stress"));
      }
    }

    // Zoom map to analyzed AOI
    map.fitBounds(data.aoi.leaflet_bounds, { padding: [28, 28] });
    renderMapLayers();

    // Exports
    const btnTif = document.getElementById("btnExportTif");
    const btnCsv = document.getElementById("btnExportCsv");
    btnTif.href = data.exports.geotiff_url;
    btnCsv.href = data.exports.csv_url;
    btnTif.classList.remove("disabled");
    btnCsv.classList.remove("disabled");

    // Toggle Analytics Panel
    document.getElementById("emptyAnalytics").classList.add("hidden");
    document.getElementById("analyticsContent").classList.remove("hidden");

    // KPIs
    const stInfo = stressLabel(ov.stress_mean);
    const stressModeTag = tv.stress_mode === "seasonal_anomaly_anchored" ? "3-Yr Anomaly" : "Single-Date";
    document.getElementById("kpiStress").textContent = ov.stress_mean !== null ? `${ov.stress_mean.toFixed(1)}` : "N/A";
    const stBadge = document.getElementById("kpiStressBadge");
    stBadge.textContent = `${stInfo.text} (${stressModeTag})`;
    stBadge.style.color = stInfo.color;

    document.getElementById("kpiEvi").textContent = fmt(ov.evi_corr_mean, 3);
    document.getElementById("kpiEviRawSub").textContent = `Input: ${fmt(ov.evi_raw_mean, 3)}`;
    document.getElementById("kpiNdmi").textContent = fmt(ov.ndmi_mean, 3);
    document.getElementById("kpiNdviSub").textContent = `NDVI: ${fmt(ov.ndvi_mean, 3)}`;
    document.getElementById("kpiNdre").textContent = ov.ndre_mean !== null ? fmt(ov.ndre_mean, 3) : "N/A (OLI)";
    const anomVal = ov.anomaly_mean;
    document.getElementById("kpiAnomSub").textContent =
      anomVal !== null && anomVal !== undefined
        ? `3-Yr Δ: ${anomVal >= 0 ? "+" : ""}${anomVal.toFixed(3)}`
        : "3-Yr Δ: Off";

    // SCS+C Validation Card
    const emin = Number(ov.elev_min_m ?? 0);
    const emax = Number(ov.elev_max_m ?? 0);
    const smean = Number(ov.slope_mean_deg ?? 0);
    const sunEl = Number(sc.sun_elevation ?? 0);
    const sunAz = Number(sc.sun_azimuth ?? 0);
    document.getElementById("regimeBadge").textContent = tv.correction_mode || tv.terrain_regime;
    document.getElementById("valElevSlope").textContent =
      `${emin.toFixed(0)}–${emax.toFixed(0)}m | ${smean.toFixed(1)}° avg`;
    document.getElementById("valSunGeom").textContent =
      `${sunEl.toFixed(1)}° elev / ${sunAz.toFixed(1)}° azim`;
    document.getElementById("valCorrBeforeAfter").textContent =
      tv.r_evi_cosi_before !== null && tv.r_evi_cosi_after !== null
        ? `${Number(tv.r_evi_cosi_before).toFixed(3)} → ${Number(tv.r_evi_cosi_after).toFixed(3)}`
        : "N/A (Flat < 3°)";
    document.getElementById("valNsGap").textContent =
      tv.south_minus_north_evi_raw !== null && tv.south_minus_north_evi_corr !== null
        ? `${tv.south_minus_north_evi_raw >= 0 ? "+" : ""}${Number(tv.south_minus_north_evi_raw).toFixed(3)} → ${tv.south_minus_north_evi_corr >= 0 ? "+" : ""}${Number(tv.south_minus_north_evi_corr).toFixed(3)}`
        : "N/A (Flat Terrain)";

    const pctRemoved = Math.max(0, Math.min(100, tv.illumination_bias_reduction_pct || 0));
    document.getElementById("valBiasPct").textContent =
      smean < 3.0 ? "Identity (0.0000 Δ)" : `${pctRemoved.toFixed(1)}%`;
    document.getElementById("valBiasFill").style.width =
      smean < 3.0 ? "100%" : `${pctRemoved}%`;
    document.getElementById("valTopoNote").textContent = tv.topo_note || "";

    // Stacked Stress Bar
    document.getElementById("vegAreaHa").textContent = `${Number(ov.vegetated_area_ha ?? 0).toFixed(1)} ha veg`;
    const barEl = document.getElementById("stressStackBar");
    const legEl = document.getElementById("stressLegendList");
    barEl.innerHTML = "";
    legEl.innerHTML = "";
    (data.stats.stress_classes || []).forEach((cls) => {
      if (cls.pct > 0) {
        const seg = document.createElement("div");
        seg.style.width = `${cls.pct}%`;
        seg.style.background = cls.color;
        seg.title = `${cls.label}: ${cls.pct}%`;
        barEl.appendChild(seg);
      }
      const item = document.createElement("div");
      item.className = "stack-item";
      item.innerHTML = `<span><i class="dot" style="background:${cls.color}"></i>${cls.label}</span><strong class="mono">${cls.pct}%</strong>`;
      legEl.appendChild(item);
    });

    renderAspectChart(data.stats.by_aspect);
    renderTimeSeriesChart(data.historical);
    renderGradientChart();
  }

  // -------------------------------------------------------------------------
  // Charts (Chart.js)
  // -------------------------------------------------------------------------
  Chart.defaults.color = "#94a3b8";
  Chart.defaults.font.family = "'Inter', sans-serif";
  Chart.defaults.font.size = 11;

  function renderAspectChart(byAspect) {
    const ctx = document.getElementById("chartAspect");
    if (chartAspect) chartAspect.destroy();

    const labels = byAspect.map((a) => a.sector);
    const rawEvi = byAspect.map((a) => a.evi_raw);
    const corrEvi = byAspect.map((a) => a.evi_corr);
    const ndmi = byAspect.map((a) => a.ndmi);

    chartAspect = new Chart(ctx, {
      type: "radar",
      data: {
        labels,
        datasets: [
          {
            label: "Topo-EVI (Normalized)",
            data: corrEvi,
            borderColor: "#10b981",
            backgroundColor: "rgba(16, 185, 129, 0.20)",
            borderWidth: 2,
            pointRadius: 2.5,
          },
          {
            label: "Raw EVI",
            data: rawEvi,
            borderColor: "#f59e0b",
            backgroundColor: "transparent",
            borderDash: [4, 3],
            borderWidth: 1.8,
            pointRadius: 2,
          },
          {
            label: "NDMI (Moisture)",
            data: ndmi,
            borderColor: "#38bdf8",
            backgroundColor: "rgba(56, 189, 248, 0.10)",
            borderWidth: 1.6,
            pointRadius: 2,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        scales: {
          r: {
            angleLines: { color: "rgba(148, 163, 184, 0.16)" },
            grid: { color: "rgba(148, 163, 184, 0.16)" },
            pointLabels: { color: "#e2e8f0", font: { weight: "600", size: 11 } },
            ticks: { backdropColor: "transparent", maxTicksLimit: 4 },
          },
        },
        plugins: {
          legend: { position: "bottom", labels: { boxWidth: 10, padding: 8 } },
        },
      },
    });
  }

  function renderTimeSeriesChart(hist) {
    const ctx = document.getElementById("chartTimeSeries");
    if (chartTimeSeries) chartTimeSeries.destroy();

    const ts = hist.time_series || [];
    const refScenes = hist.seasonal_scenes || [];
    document.getElementById("histRefCount").textContent =
      refScenes.length > 0 ? `${refScenes.length} seasonal ref scenes` : "Single-date mode";

    const labels = ts.map((p) => p.date.slice(5)); // MM-DD
    const ndviArr = ts.map((p) => p.ndvi_mean);
    const eviArr = ts.map((p) => p.evi_mean);
    const ndmiArr = ts.map((p) => p.ndmi_mean);

    const datasets = [
      {
        label: "NDVI",
        data: ndviArr,
        borderColor: "#22c55e",
        tension: 0.25,
        borderWidth: 2,
        pointRadius: 3,
      },
      {
        label: "Topo-EVI",
        data: eviArr,
        borderColor: "#eab308",
        tension: 0.25,
        borderWidth: 2,
        pointRadius: 3,
      },
      {
        label: "NDMI",
        data: ndmiArr,
        borderColor: "#38bdf8",
        tension: 0.25,
        borderWidth: 2,
        pointRadius: 3,
      },
    ];

    if (hist.seasonal_ndvi_mean !== null && ts.length > 0) {
      datasets.push({
        label: "3-Yr Seasonal NDVI",
        data: ts.map(() => hist.seasonal_ndvi_mean),
        borderColor: "rgba(248, 250, 252, 0.55)",
        borderDash: [5, 4],
        borderWidth: 1.4,
        pointRadius: 0,
      });
    }

    chartTimeSeries = new Chart(ctx, {
      type: "line",
      data: { labels, datasets },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        scales: {
          x: { grid: { color: "rgba(148, 163, 184, 0.1)" } },
          y: { grid: { color: "rgba(148, 163, 184, 0.1)" } },
        },
        plugins: {
          legend: { position: "bottom", labels: { boxWidth: 10, padding: 8 } },
        },
      },
    });
  }

  function renderGradientChart() {
    if (!currentData) return;
    const ctx = document.getElementById("chartGradient");
    if (chartGradient) chartGradient.destroy();

    const rows = gradientTab === "slope" ? currentData.stats.by_slope : currentData.stats.by_elevation;
    const labels = rows.map((r) => (gradientTab === "slope" ? r.class.split(" ")[0] : r.band));
    const stressVals = rows.map((r) => r.stress);
    const eviVals = rows.map((r) => r.evi_corr);

    chartGradient = new Chart(ctx, {
      type: "bar",
      data: {
        labels,
        datasets: [
          {
            type: "bar",
            label: "Stress (0–100)",
            data: stressVals,
            backgroundColor: "rgba(249, 115, 22, 0.65)",
            borderColor: "#f97316",
            borderWidth: 1,
            yAxisID: "yStress",
          },
          {
            type: "line",
            label: "Topo-EVI",
            data: eviVals,
            borderColor: "#10b981",
            backgroundColor: "#10b981",
            borderWidth: 2,
            tension: 0.25,
            yAxisID: "yEvi",
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        scales: {
          x: { grid: { display: false } },
          yStress: {
            position: "left",
            min: 0,
            max: 100,
            grid: { color: "rgba(148, 163, 184, 0.1)" },
            title: { display: true, text: "Stress" },
          },
          yEvi: {
            position: "right",
            min: 0,
            max: 0.8,
            grid: { display: false },
            title: { display: true, text: "EVI" },
          },
        },
        plugins: {
          legend: { position: "bottom", labels: { boxWidth: 10, padding: 8 } },
        },
      },
    });
  }

  // -------------------------------------------------------------------------
  // Event Wiring
  // -------------------------------------------------------------------------
  function wireEvents() {
    document.getElementById("presetSelect").addEventListener("change", (e) => {
      applyPreset(e.target.value);
    });

    document.getElementById("sensorSelect").addEventListener("change", () => {
      resetDateSelection();
      showError("");
    });

    document.getElementById("btnClearDate").addEventListener("click", () => {
      document.getElementById("inputDate").value = "";
    });

    ["inputLat", "inputLon", "inputShape"].forEach((id) => {
      document.getElementById(id).addEventListener("change", () => {
        clearCustomPolygon(false);
        updatePreviewFootprint(true);
      });
    });

    document.getElementById("inputRadius").addEventListener("input", (e) => {
      document.getElementById("radiusVal").textContent = parseFloat(e.target.value).toFixed(1);
      clearCustomPolygon(false);
      updatePreviewFootprint(false);
    });

    document.getElementById("btnPickMapPoint").addEventListener("click", (e) => {
      pickPointMode = !pickPointMode;
      e.currentTarget.classList.toggle("active", pickPointMode);
      map.getContainer().style.cursor = pickPointMode ? "crosshair" : "";
    });

    document.getElementById("btnClearPoly").addEventListener("click", () => {
      clearCustomPolygon(true);
    });

    document.getElementById("btnAnalyze").addEventListener("click", () => runAnalysis());

    document.getElementById("sceneHistorySelect").addEventListener("change", (e) => {
      if (e.target.value) {
        document.getElementById("inputDate").value = e.target.value;
        runAnalysis(e.target.value);
      }
    });

    // Mode tabs: Single vs Split Swipe
    document.getElementById("tabSingleLayer").addEventListener("click", () => {
      activeMode = "single";
      document.getElementById("tabSingleLayer").classList.add("active");
      document.getElementById("tabSplitSwipe").classList.remove("active");
      document.getElementById("singleLayerControls").classList.remove("hidden");
      document.getElementById("splitSwipeControls").classList.add("hidden");
      renderMapLayers();
    });

    document.getElementById("tabSplitSwipe").addEventListener("click", () => {
      activeMode = "swipe";
      document.getElementById("tabSplitSwipe").classList.add("active");
      document.getElementById("tabSingleLayer").classList.remove("active");
      document.getElementById("splitSwipeControls").classList.remove("hidden");
      document.getElementById("singleLayerControls").classList.add("hidden");
      renderMapLayers();
    });

    document.getElementById("swipePairSelect").addEventListener("change", () => {
      if (activeMode === "swipe") renderMapLayers();
    });

    document.querySelectorAll(".layer-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        if (btn.disabled) return;
        document.querySelectorAll(".layer-btn").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        activeLayerKey = btn.dataset.layer;
        if (activeMode === "single") renderMapLayers();
      });
    });

    document.getElementById("opacityRange").addEventListener("input", (e) => {
      const val = parseInt(e.target.value, 10);
      document.getElementById("opacityVal").textContent = val;
      const op = val / 100;
      if (singleOverlay) singleOverlay.setOpacity(op);
      if (swipeBeforeOverlay) swipeBeforeOverlay.setOpacity(op);
      if (swipeAfterOverlay) swipeAfterOverlay.setOpacity(op);
    });

    // Gradient sub-tabs
    document.getElementById("btnGradSlope").addEventListener("click", () => {
      gradientTab = "slope";
      document.getElementById("btnGradSlope").classList.add("active");
      document.getElementById("btnGradElev").classList.remove("active");
      renderGradientChart();
    });
    document.getElementById("btnGradElev").addEventListener("click", () => {
      gradientTab = "elev";
      document.getElementById("btnGradElev").classList.add("active");
      document.getElementById("btnGradSlope").classList.remove("active");
      renderGradientChart();
    });

    // Methodology modal
    const modal = document.getElementById("methodologyModal");
    document.getElementById("btnMethodology").addEventListener("click", () => modal.classList.remove("hidden"));
    document.getElementById("btnCloseModal").addEventListener("click", () => modal.classList.add("hidden"));
    modal.addEventListener("click", (e) => {
      if (e.target === modal) modal.classList.add("hidden");
    });
  }

  // -------------------------------------------------------------------------
  // Boot
  // -------------------------------------------------------------------------
  document.addEventListener("DOMContentLoaded", () => {
    initMap();
    initSwipeDragging();
    wireEvents();
    loadPresets();
  });
})();

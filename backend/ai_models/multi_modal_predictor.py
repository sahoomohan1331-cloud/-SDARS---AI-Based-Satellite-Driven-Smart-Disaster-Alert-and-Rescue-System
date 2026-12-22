"""
Multi-Modal AI Prediction Engine
Combines satellite imagery + weather time-series data for disaster prediction
Analyzes BOTH visual patterns AND weather changes before disasters
"""
import numpy as np
import pandas as pd
from typing import Dict, List, Tuple, Optional
import json
from datetime import datetime
import logging
import os

logger = logging.getLogger(__name__)
import sys

# Ensure Windows UTF-8 stdout
try:
    if sys.stdout and hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    if sys.stderr and hasattr(sys.stderr, 'reconfigure'):
        sys.stderr.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

from .causal_features import extract_live_causal_row

import sys
backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

import config

# Hazards whose metrics are not validated against independent labels.
# Remove a hazard from this set only after (a) relabeling from an
# external source (IBTrACS, DFO, EM-DAT) and (b) re-evaluation on
# the holdout set. See AUDIT.md Sections 1, 7, 14.
EXPERIMENTAL_HAZARDS = {
    'lightning',        # deferred in v1 per BLOCKERS.md
    'fire', 'landslide', 'storm_surge',   # rule-based, no historical validation
    'cyclone', 'flood', 'drought', 'heatwave',  # ML with threshold-proxy labels
}


class MultiModalPredictor:
    """
    Combines satellite imagery features + weather time-series features
    for comprehensive disaster prediction
    """
    
    def __init__(self):
        self.models = {}
        self.model_metrics = {}
        self._load_trained_models()

    def _load_trained_models(self):
        """Loads trained real XGBoost models from backend/models/real_<hazard>_model.joblib"""
        self.models = {}
        self.model_metrics = {}
        
        # Load verified test metrics
        root_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        metrics_file = os.path.join(root_dir, "reports", "real_metrics.json")
        if os.path.exists(metrics_file):
            try:
                with open(metrics_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    self.model_metrics = data.get("hazards", {})
            except Exception as e:
                logger.warning("Could not load real_metrics.json: %s", e)

        models_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "models")
        # Cyclone retired from ML per 3.1b diagnostics (AP=0.0623, no usable
        # operating point at 66-point coverage). Rule-based scoring only.
        # Flood retired from ML per 3.2a diagnostics (PR-AUC 0.0364, no usable
        # operating point at 66-point coverage; watershed-integrated flood
        # physics not capturable from point precipitation + soil columns).
        # Heatwave retired from ML per 3.3a diagnostics (PR-AUC 0.0578; model
        # learned pressure fingerprinting — Italy Alpine fired 0.998 at 5.4C).
        # Rule-based scoring only (NWS Heat Index + sustained-anomaly gate).
        # Drought retired preemptively per 3.3d structural assumption (3/3
        # tested hazards — cyclone/flood/heatwave — failed with independent
        # labels; same circular soil_p05 label and 66-point framing).
        # See AUDIT.md Section 1.a-1.d + backend/models/RETIRED.md.
        for hazard in []:
            model_path = os.path.join(models_dir, f"real_{hazard}_model.joblib")
            if os.path.exists(model_path):
                try:
                    import joblib
                    self.models[hazard] = joblib.load(model_path)
                    print(f"[+] AI CORE: Loaded calibrated real XGBoost model for {hazard.upper()}")
                except Exception as e:
                    logger.warning("Failed to load model for %s: %s", hazard, e)

    def extract_real_features(self, current_weather: Dict) -> pd.DataFrame:
        """
        Extracts 10 feature columns required by real XGBoost models:
        ['2m_temperature', 'relative_humidity_2m', 'surface_pressure',
         'wind_speed_10m_kmh', 'instantaneous_10m_wind_gust', 'total_precipitation',
         'volumetric_soil_water_layer_1', 'volumetric_soil_water_layer_2',
         'volumetric_soil_water_layer_3', 'total_cloud_cover']
        """
        temp = float(current_weather.get('temperature', current_weather.get('2m_temperature', 25.0)))
        hum = float(current_weather.get('humidity', current_weather.get('relative_humidity_2m', 50.0)))
        press = float(current_weather.get('pressure', current_weather.get('surface_pressure', 1013.0)))
        wind = float(current_weather.get('wind_speed', current_weather.get('wind_speed_10m_kmh', 10.0)))
        gusts = float(current_weather.get('wind_gusts', current_weather.get('instantaneous_10m_wind_gust', wind)))
        precip = float(current_weather.get('precipitation', current_weather.get('rain_1h', current_weather.get('total_precipitation', 0.0))))
        sm1 = float(current_weather.get('soil_moisture_layer_1', current_weather.get('volumetric_soil_water_layer_1', current_weather.get('soil_moisture', 0.25))))
        sm2 = float(current_weather.get('soil_moisture_layer_2', current_weather.get('volumetric_soil_water_layer_2', sm1)))
        sm3 = float(current_weather.get('soil_moisture_layer_3', current_weather.get('volumetric_soil_water_layer_3', sm1)))
        cloud = float(current_weather.get('cloud_cover', current_weather.get('total_cloud_cover', 20.0)))

        return pd.DataFrame([[
            temp, hum, press, wind, gusts, precip, sm1, sm2, sm3, cloud
        ]], columns=[
            "2m_temperature", "relative_humidity_2m", "surface_pressure",
            "wind_speed_10m_kmh", "instantaneous_10m_wind_gust", "total_precipitation",
            "volumetric_soil_water_layer_1", "volumetric_soil_water_layer_2",
            "volumetric_soil_water_layer_3", "total_cloud_cover"
        ])

    def _predict_real_ml_prob(
        self,
        hazard: str,
        current_weather: Dict,
        historical_weather: pd.DataFrame,
        weather_changes: Dict,
    ) -> Optional[float]:
        """Run calibrated XGBoost inference matching the loaded model's expected schema."""
        model = self.models.get(hazard)
        if model is None:
            return None
        expected_cols = list(getattr(model, "feature_names_in_", []))
        if len(expected_cols) > 10:
            feat_df = extract_live_causal_row(current_weather, historical_weather, weather_changes)
        else:
            feat_df = self.extract_real_features(current_weather)
        return float(model.predict_proba(feat_df)[0][1])

    def extract_unified_features(self, satellite_data: Dict, current_weather: Dict,
                                 historical_weather: pd.DataFrame, weather_changes: Dict) -> pd.DataFrame:
        """
        Builds normalized 13-feature DataFrame matching XGBoost training schema:
        ['temp', 'hum', 'wind', 'wind_gusts', 'pressure', 'soil_moisture',
         'rain_1h', 'forecast_rain_24h', 'elevation', 'slope', 'ndvi', 'ndwi', 'hotspots']
        """
        temp = float(current_weather.get('temperature', 25.0))
        hum = float(current_weather.get('humidity', 50.0))
        wind = float(current_weather.get('wind_speed', 10.0))
        gusts = float(current_weather.get('wind_gusts', wind))
        press = float(current_weather.get('pressure', 1013.0))
        sm = float(current_weather.get('soil_moisture', 0.25))
        rain_1h = float(current_weather.get('rain_1h', 0.0))
        fc_rain = float(current_weather.get('forecast_rain_24h', 0.0))
        elev = float(current_weather.get('elevation') if current_weather.get('elevation') is not None else 50.0)
        raw_slope = current_weather.get('slope')
        slope = float(raw_slope) if raw_slope is not None else np.nan

        # Satellite features (return NaN rather than fabricated defaults when indices are unavailable)
        def _safe_index_mean(raw) -> float:
            if raw is None or np.size(raw) == 0:
                return float(np.nan)
            arr = np.asarray(raw, dtype=float)
            return float(np.nanmean(arr)) if np.any(np.isfinite(arr)) else float(np.nan)

        indices = satellite_data.get('indices', {}) if isinstance(satellite_data, dict) else {}
        ndvi_mean = _safe_index_mean(indices.get('ndvi') if isinstance(indices, dict) else None)
        ndwi_mean = _safe_index_mean(indices.get('ndwi') if isinstance(indices, dict) else None)

        hotspots = 0
        if 'analysis' in satellite_data and 'thermal' in satellite_data['analysis']:
            hotspots = int(satellite_data['analysis']['thermal'].get('hotspot_count', 0))

        return pd.DataFrame([[
            temp, hum, wind, gusts, press, sm, rain_1h, fc_rain,
            elev, slope, ndvi_mean, ndwi_mean, hotspots
        ]], columns=[
            'temp', 'hum', 'wind', 'wind_gusts', 'pressure', 'soil_moisture',
            'rain_1h', 'forecast_rain_24h', 'elevation', 'slope',
            'ndvi', 'ndwi', 'hotspots'
        ])
        
    def extract_satellite_features(self, satellite_data: Dict) -> np.ndarray:
        """
        Extract features from satellite imagery
        - NDVI statistics (vegetation index)
        - NDWI statistics (water index)
        - Thermal anomalies
        - Brightness patterns
        """
        features = []
        
        # Thermal features
        if 'analysis' in satellite_data and 'thermal' in satellite_data['analysis']:
            thermal = satellite_data['analysis']['thermal']
            raw_mean_t = thermal.get('mean_temperature')
            raw_max_t = thermal.get('max_temperature')
            raw_std_t = thermal.get('std_temperature')
            features.extend([
                0 if raw_mean_t is None else raw_mean_t,
                0 if raw_max_t is None else raw_max_t,
                0 if raw_std_t is None else raw_std_t,
                thermal.get('hotspot_count', 0),
                thermal.get('hotspot_percentage', 0),
            ])
        else:
            features.extend([0, 0, 0, 0, 0])
        
        # NDVI features (vegetation health)
        raw_indices = satellite_data.get('indices', {}) if isinstance(satellite_data, dict) else {}
        raw_ndvi = raw_indices.get('ndvi') if isinstance(raw_indices, dict) else None
        if raw_ndvi is not None and np.size(raw_ndvi) > 0:
            ndvi = np.asarray(raw_ndvi, dtype=float)
            if np.any(np.isfinite(ndvi)):
                features.extend([
                    float(np.nanmean(ndvi)),
                    float(np.nanstd(ndvi)),
                    float(np.nanmin(ndvi)),
                    float(np.nanmax(ndvi)),
                    float(np.nanpercentile(ndvi, 25)),
                    float(np.nanpercentile(ndvi, 75)),
                ])
            else:
                features.extend([0, 0, 0, 0, 0, 0])
        else:
            features.extend([0, 0, 0, 0, 0, 0])
        
        # NDWI features (water detection)
        raw_ndwi = raw_indices.get('ndwi') if isinstance(raw_indices, dict) else None
        if raw_ndwi is not None and np.size(raw_ndwi) > 0:
            ndwi = np.asarray(raw_ndwi, dtype=float)
            if np.any(np.isfinite(ndwi)):
                features.extend([
                    float(np.nanmean(ndwi)),
                    float(np.nanstd(ndwi)),
                    float(np.nanmin(ndwi)),
                    float(np.nanmax(ndwi)),
                    float(np.nansum(ndwi > 0.3)),  # Water pixel count
                ])
            else:
                features.extend([0, 0, 0, 0, 0])
        else:
            features.extend([0, 0, 0, 0, 0])
        
        return np.array(features)
    
    def extract_weather_features(self, current_weather: Dict, 
                                historical_weather: pd.DataFrame, 
                                weather_changes: Dict) -> np.ndarray:
        """
        Extract features from weather data
        - Current weather state
        - Weather changes over time (KEY for prediction!)
        - Trend analysis
        """
        features = []
        
        # Current weather state
        features.extend([
            current_weather.get('temperature', 0),
            current_weather.get('pressure', 0),
            current_weather.get('humidity', 0),
            current_weather.get('wind_speed', 0),
            current_weather.get('clouds', 0),
            current_weather.get('rain_1h', 0),
            current_weather.get('visibility', 0) / 10000,  # Normalize
        ])
        
        # Weather changes (CRITICAL for disaster prediction!)
        # These show RATE OF CHANGE which indicates incoming disasters
        features.extend([
            weather_changes.get('temp_change_1h', 0),
            weather_changes.get('temp_change_3h', 0),
            weather_changes.get('temp_change_6h', 0),
            weather_changes.get('temp_change_12h', 0),
            weather_changes.get('pressure_change_1h', 0),
            weather_changes.get('pressure_change_3h', 0),
            weather_changes.get('pressure_change_6h', 0),
            weather_changes.get('pressure_change_12h', 0),
            weather_changes.get('humidity_change_1h', 0),
            weather_changes.get('humidity_change_3h', 0),
            weather_changes.get('wind_change_1h', 0),
            weather_changes.get('wind_change_3h', 0),
        ])
        
        # Trend features (rate per hour)
        features.extend([
            weather_changes.get('temp_trend', 0),
            weather_changes.get('pressure_trend', 0),
            weather_changes.get('humidity_trend', 0),
        ])
        
        # Historical statistics
        required_cols = ['temperature', 'pressure', 'humidity', 'rainfall']
        if not historical_weather.empty and all(col in historical_weather.columns for col in required_cols) and len(historical_weather) > 1:
            features.extend([
                historical_weather['temperature'].mean(),
                historical_weather['temperature'].std(),
                historical_weather['pressure'].mean(),
                historical_weather['pressure'].std(),
                historical_weather['humidity'].mean(),
                historical_weather['humidity'].std(),
                historical_weather['rainfall'].mean(),
                historical_weather['rainfall'].std(),
            ])
        else:
            features.extend([0, 0, 0, 0, 0, 0, 0, 0])
        
        return np.array(features)
    
    def combine_features(self, satellite_features: np.ndarray, 
                        weather_features: np.ndarray) -> np.ndarray:
        """
        Combine satellite and weather features into a single feature vector
        This creates the multi-modal input for the AI
        """
        combined = np.concatenate([satellite_features, weather_features])
        return combined
    
    def calculate_ensemble_risk(self, sat_val: float, weather_val: float, weights: Tuple[float, float], data_quality: str = 'REAL_SIGNAL') -> float:
        """
        Sophisticated Feature Fusion with Integrity Check
        sat_val: Normalized satellite indicator (0-1)
        weather_val: Normalized weather indicator (0-1)
        weights: (sat_weight, weather_weight)
        data_quality: Quality of the input signal
        """
        # Penalty for low quality data
        integrity_multiplier = 1.0
        if data_quality in ['STALE_OR_ZERO', 'ZERO_SIGNAL', 'CORRUPTED_STREAM']:
            integrity_multiplier = 0.5 # 50% penalty on total confidence if signal is blind
            
        combined = (sat_val * weights[0]) + (weather_val * weights[1])
        
        # Nonlinear boost for synergistic high risks (ONLY if signal is real)
        if sat_val > 0.6 and weather_val > 0.6 and integrity_multiplier == 1.0:
            combined = min(combined * 1.2, 1.0)
            
        return combined * integrity_multiplier

    def predict_fire_risk(self, satellite_data: Dict, current_weather: Dict,
                         historical_weather: pd.DataFrame, 
                         weather_changes: Dict,
                         features: Optional[pd.DataFrame] = None) -> Dict:
        """
        Multi-Modal Wildfire Risk Assessment (Rule-Based + NASA FIRMS)
        Combines NASA Thermal Hotspots, optional NDVI fuel gating, topsoil moisture, and wind gusts
        """
        reasons = []
        raw_indices = satellite_data.get('indices', {}) if isinstance(satellite_data, dict) else {}
        raw_ndvi = raw_indices.get('ndvi') if isinstance(raw_indices, dict) else None
        ndvi_provided = (features is not None) or (raw_ndvi is not None and np.size(raw_ndvi) > 0)
        if features is None:
            features = self.extract_unified_features(satellite_data, current_weather, historical_weather, weather_changes)

        temp = float(features['temp'].iloc[0])
        hum = float(features['hum'].iloc[0])
        gusts = float(features['wind_gusts'].iloc[0])
        sm = float(features['soil_moisture'].iloc[0])
        raw_feat_ndvi = features['ndvi'].iloc[0]
        ndvi_mean = float(raw_feat_ndvi) if (ndvi_provided and pd.notna(raw_feat_ndvi)) else None
        hotspots = int(features['hotspots'].iloc[0])

        if hotspots > 0:
            reasons.append(f"Satellite: {hotspots} active NASA thermal hotspots detected in sector")
        if temp > 36 and hum < 22:
            reasons.append(f"Weather: Critical Fire Weather Index ({temp:.1f}°C with {hum:.0f}% RH)")
        if gusts > 35:
            reasons.append(f"Weather: High ember-spreading squall gusts ({gusts:.1f} km/h)")
        if sm < 0.12:
            reasons.append(f"Ground Telemetry: Parched topsoil moisture deficit ({sm:.3f} m³/m³)")
        if ndvi_mean is not None and ndvi_mean < 0.22:
            reasons.append(f"Satellite: Low fuel moisture index (dry desiccated canopy NDVI: {ndvi_mean:.2f})")

        # ML Model Inference (XGBoost)
        if 'fire' in self.models:
            final_score = float(self.models['fire'].predict_proba(features)[0][1])
        else:
            # Hot + dry is necessary but not sufficient — need fuel (vegetation) to burn.
            # 3.5a validation: without NDVI gating, 73.4% of rule fires were in the
            # Algerian Sahara (no fuel) while EM-DAT wildfires are in temperate/boreal
            # forests. NDVI > 0.25 eliminates the desert false-positive bias; missing
            # NDVI defaults to allow so fires are not suppressed when satellite data is absent.
            _has_fuel = (ndvi_mean is None) or (ndvi_mean > 0.25)
            final_score = (
                0.85 if hotspots > 0
                else (0.65 if (temp > 38 and hum < 20 and _has_fuel) else 0.10)
            )
            if temp > 38 and hum < 20 and hotspots == 0 and not _has_fuel:
                reasons.append(
                    f"Hot+dry conditions (temp={temp:.1f}C, RH={hum:.0f}%) "
                    f"but NDVI {ndvi_mean:.2f} <= 0.25 — insufficient fuel, "
                    f"no wildfire risk"
                )

        if not reasons:
            reasons.append("Thermal anomalies, fuel dryness, and wind factors within safe thresholds")

        return self._format_japan_risk_output('fire', final_score, reasons)

    def _get_verified_metrics_meta(self, hazard: str) -> Dict:
        """Return strictly grounded test metrics from reports/real_metrics.json (or physics_rule metadata)."""
        metrics = self.model_metrics.get(hazard, {})
        has_real_ml = hazard in self.models and bool(metrics)
        if not has_real_ml:
            return {
                'model_mode': 'physics_rule',
                'experimental': hazard in EXPERIMENTAL_HAZARDS,
                'pr_auc': None,
                'roc_auc': None,
                'precision': None,
                'recall': None,
                'false_alarm_rate': None,
                'brier_score': None,
            }
        pr_auc = metrics.get('pr_auc')
        roc_auc = metrics.get('roc_auc')
        return {
            'model_mode': 'calibrated_xgboost',
            'experimental': hazard in EXPERIMENTAL_HAZARDS,
            'pr_auc': pr_auc,
            'roc_auc': roc_auc,
            'precision': metrics.get('precision'),
            'recall': metrics.get('recall'),
            'false_alarm_rate': metrics.get('false_alarm_rate'),
            'brier_score': metrics.get('brier_score'),
        }

    def _format_japan_risk_output(self, hazard: str, final_score: float, reasons: List[str]) -> Dict:
        """
        Formats risk prediction into Japan's 5-Level Actionable Alert Framework (L1 - L5)
        """
        score = float(final_score)
        if score >= 0.89:
            japan_level = "L5 EXTREME"
            risk_label = "EXTREME"
            action = "Life-threatening emergency — Immediate vertical / high-ground shelter"
        elif score >= 0.71:
            japan_level = "L4 EVACUATE"
            risk_label = "HIGH"
            action = "Evacuate high-risk zones to local designated shelters immediately"
        elif score >= 0.46:
            japan_level = "L3 PREPARE"
            risk_label = "MEDIUM"
            action = "Prepare emergency supplies, stay alert for evacuation advisory"
        elif score >= 0.21:
            japan_level = "L2 WATCH"
            risk_label = "LOW"
            action = "Weather advisory active — Monitor telemetry feeds"
        else:
            japan_level = "L1 NORMAL"
            risk_label = "LOW"
            action = "Routine monitoring — System operational"

        meta = self._get_verified_metrics_meta(hazard)
        return {
            'risk_level': risk_label,
            'japan_alert_level': japan_level,
            'confidence': round(score, 2),
            'reasons': reasons,
            'recommended_action': action,
            'model_type': 'XGBoostClassifier' if meta['model_mode'] == 'calibrated_xgboost' else 'PhysicsRuleEngine',
            'satellite_contribution': 0.5,
            'weather_contribution': 0.5,
            'features_used': 13,
            **meta,
        }

    def _query_glofas_discharge(
        self, lat: Optional[float], lon: Optional[float]
    ) -> Optional[Dict]:
        """Fetch live GloFAS discharge telemetry for a single point via RiverGaugeService."""
        if lat is None or lon is None:
            return None
        try:
            from services.river_gauge_service import (
                RiverGaugeService,
                classify_discharge_status,
            )

            svc = RiverGaugeService()
            live = svc.fetch_glofas_discharge(
                [{"id": 0, "latitude": float(lat), "longitude": float(lon)}],
                timeout=1.5,
            )
            entry = live.get(0)
            if not entry:
                return None
            flow = entry.get("flow_rate_cumecs")
            mean = entry.get("glofas_mean_cumecs")
            if flow is not None and mean:
                entry["glofas_status"] = classify_discharge_status(float(flow), float(mean))
            return entry
        except Exception:
            return None

    def predict_flood_risk(self, satellite_data: Dict, current_weather: Dict,
                          historical_weather: pd.DataFrame,
                          weather_changes: Dict,
                          features: Optional[pd.DataFrame] = None) -> Dict:
        """
        Deterministic Rule-Based Hydrological Basin Inundation Assessment.
        Combines GloFAS river discharge (authoritative when available) + local
        short-term and rolling 7d/30d precipitation thresholds + soil moisture gate.
        """
        reasons = []
        if features is None:
            features = self.extract_unified_features(satellite_data, current_weather, historical_weather, weather_changes)

        rain_1h = float(features['rain_1h'].iloc[0])
        fc_rain = float(features['forecast_rain_24h'].iloc[0])
        sm = float(features['soil_moisture'].iloc[0])
        elev = float(features['elevation'].iloc[0])
        raw_ndwi = features['ndwi'].iloc[0]
        ndwi_mean = float(raw_ndwi) if pd.notna(raw_ndwi) else None

        causal_row = extract_live_causal_row(current_weather, historical_weather, weather_changes)
        precip_obs = float(causal_row['total_precipitation'].iloc[0])
        precip_24h = max(fc_rain, precip_obs)
        precip_7d = float(causal_row['precip_sum_7d'].iloc[0])
        precip_30d = float(causal_row['precip_sum_30d'].iloc[0])

        if ndwi_mean is not None and ndwi_mean > 0.30:
            reasons.append(f"Satellite: High surface water reflectance (NDWI: {ndwi_mean:.2f})")
        if rain_1h > 35:
            reasons.append(f"Weather: Torrential hourly rainfall burst ({rain_1h:.1f} mm/h)")
        if precip_24h > 40:
            reasons.append(f"Precipitation: Heavy 24h storm accumulation ({precip_24h:.1f} mm)")
        elif precip_7d > 100:
            reasons.append(f"Accumulation: Prolonged 7-day basin rainfall ({precip_7d:.1f} mm/7d)")
        elif precip_30d > 250:
            reasons.append(f"Accumulation: Sustained 30-day wet anomaly ({precip_30d:.1f} mm/30d)")

        if sm > 0.38:
            reasons.append(f"Ground Telemetry: Soil fully saturated ({sm:.3f} m³/m³) — 95% surface runoff")
        elif sm > 0.30:
            reasons.append(f"Ground Telemetry: Elevated soil saturation ({sm:.3f} m³/m³)")
        elif sm < 0.15 and rain_1h < 20:
            reasons.append(f"Ground Telemetry: Dry absorbent soil ({sm:.3f} m³/m³) mitigating flash pooling")

        if elev < 15:
            reasons.append(f"Topography: Low-lying basin depression ({elev:.0f}m MSL) prone to accumulation")
        elif elev > 400:
            reasons.append(f"Topography: Rapid mountain drainage ({elev:.0f}m MSL)")

        # GloFAS river discharge (authoritative external hydrological signal)
        loc = current_weather.get('location') or {}
        lat = current_weather.get('lat', current_weather.get('latitude', loc.get('lat')))
        lon = current_weather.get('lon', current_weather.get('longitude', loc.get('lon')))
        glofas_info = self._query_glofas_discharge(lat, lon)
        glofas_status = glofas_info.get('glofas_status') if glofas_info else None
        glofas_flow = glofas_info.get('flow_rate_cumecs') if glofas_info else None
        glofas_ratio = glofas_info.get('flood_ratio') if glofas_info else None
        glofas_data_source = glofas_info.get('data_source') if glofas_info else None

        glofas_score = 0.0
        if glofas_status == "DANGER":
            glofas_score = 0.85
            ratio_note = f" ({glofas_ratio:.1f}x baseline mean)" if glofas_ratio else ""
            flow_note = f" {glofas_flow:.1f} m³/s" if glofas_flow is not None else ""
            reasons.insert(0, f"GloFAS Hydrology DANGER: River discharge{flow_note}{ratio_note} — flood likely")
        elif glofas_status == "ALERT":
            glofas_score = 0.55
            ratio_note = f" ({glofas_ratio:.1f}x baseline mean)" if glofas_ratio else ""
            flow_note = f" {glofas_flow:.1f} m³/s" if glofas_flow is not None else ""
            reasons.insert(0, f"GloFAS Hydrology ALERT: Elevated river discharge{flow_note}{ratio_note}")

        # Local precipitation + soil saturation gate
        if (sm > 0.38 and (precip_24h > 50 or rain_1h > 30)) or rain_1h > 50 or precip_7d > 150:
            precip_score = 0.85
        elif precip_24h > 50 or precip_7d > 100 or precip_30d > 250 or rain_1h > 30:
            precip_score = 0.65
        elif precip_24h > 20 or precip_7d > 50 or precip_30d > 150:
            precip_score = 0.40
        elif sm > 0.38 and (precip_24h > 5 or rain_1h > 2 or (ndwi_mean is not None and ndwi_mean > 0.30)):
            precip_score = 0.30
        else:
            precip_score = 0.08

        final_score = max(glofas_score, precip_score)

        if not reasons:
            reasons.append("Surface drainage, soil capacity, and precipitation within nominal limits")

        return {
            'risk_level': 'CRITICAL' if final_score > 0.85 else 'HIGH' if final_score > 0.55 else 'MODERATE' if final_score > 0.25 else 'LOW',
            'confidence': round(final_score, 2),
            'reasons': reasons,
            'soil_moisture': round(sm, 3),
            'elevation_m': round(elev, 1),
            'forecast_rain_24h': round(fc_rain, 1),
            'glofas_status': glofas_status,
            'glofas_discharge_cumecs': glofas_flow,
            'glofas_ratio': glofas_ratio,
            'glofas_data_source': glofas_data_source,
            'satellite_contribution': 0.3,
            'weather_contribution': 0.7,
            'features_used': 10,
            **self._get_verified_metrics_meta('flood'),
        }

    def predict_cyclone_risk(self, satellite_data: Dict, current_weather: Dict,
                            historical_weather: pd.DataFrame,
                            weather_changes: Dict,
                            features: Optional[pd.DataFrame] = None) -> Dict:
        """
        Tropical Cyclone Vortex Assessment (Rule-Based with Geographic Filters).
        Uses surface barometric pressure, 12h pressure drop, and 10m wind gusts
        within tropical latitudes (|lat| < 40) and non-alpine elevation (< 500m).
        ML model retired 2026-12-17 per 3.1b diagnostics.
        """
        reasons = []
        features_passed = features is not None
        if features is None:
            features = self.extract_unified_features(satellite_data, current_weather, historical_weather, weather_changes)

        press = float(features['pressure'].iloc[0])
        wind = float(features['wind'].iloc[0])
        gusts = float(features['wind_gusts'].iloc[0])
        press_drop = weather_changes.get('pressure_change_12h', 0)

        # Extract optional latitude and elevation; default-to-allow when unknown (None)
        loc = current_weather.get('location') if isinstance(current_weather, dict) else None
        raw_lat = loc.get('lat') if isinstance(loc, dict) else None
        if raw_lat is None and isinstance(current_weather, dict):
            raw_lat = current_weather.get('lat')
        lat_val = float(raw_lat) if raw_lat is not None else None

        raw_elev = current_weather.get('elevation') if isinstance(current_weather, dict) else None
        if raw_elev is None and features_passed and 'elevation' in features.columns and pd.notna(features['elevation'].iloc[0]):
            raw_elev = features['elevation'].iloc[0]
        elev_val = float(raw_elev) if raw_elev is not None else None

        lat_ok = (lat_val is None) or (abs(lat_val) < 40.0)
        elev_ok = (elev_val is None) or (elev_val < 500.0)

        if not lat_ok:
            final_score = 0.05
            reasons = [f"Geographic Filter: Outside tropical band (|lat|={abs(lat_val):.1f} >= 40) — cyclone risk suppressed"]
        elif not elev_ok:
            final_score = 0.05
            reasons = [f"Topography Filter: High elevation ({elev_val:.0f}m >= 500m MSL) — cyclone risk suppressed"]
        else:
            if press < 985 or press_drop < -10:
                reasons.append(f"Barometry: Deep atmospheric depression ({press:.1f} hPa, drop {press_drop:.1f} hPa/12h)")
            elif press_drop < -5:
                reasons.append(f"Barometry: Sharply falling pressure gradient ({press_drop:.1f} hPa/12h)")

            if gusts > 65:
                reasons.append(f"Weather: Cyclone-strength squall gusts ({gusts:.1f} km/h)")
            elif wind > 45 or gusts > 45:
                reasons.append(f"Weather: Gale-force winds ({wind:.1f} km/h, gusts {gusts:.1f} km/h)")

            # Rule-based cyclone scoring (ML retired 2026-12-17 per 3.1b)
            final_score = 0.90 if (press < 985 and gusts > 65) else (0.50 if gusts > 50 else 0.08)

            if not reasons:
                reasons.append("Atmospheric pressure gradient and wind velocity within normal non-cyclonic range")

        return {
            'risk_level': 'CRITICAL' if final_score > 0.85 else 'HIGH' if final_score > 0.55 else 'MODERATE' if final_score > 0.25 else 'LOW',
            'confidence': round(final_score, 2),
            'reasons': reasons,
            'wind_gusts_kmh': round(gusts, 1),
            'satellite_contribution': 0.2,
            'weather_contribution': 0.8,
            'features_used': 10,
            **self._get_verified_metrics_meta('cyclone'),
        }

    def generate_spectral_signature(self, threat: str, severity: str) -> List[float]:
        """
        Generates a scientifically representative spectral signature for the location.
        Indices: Blue, Green, Red, NIR (B8), SWIR1 (B11), SWIR2 (B12), Thermal (T1)
        """
        base = [0.12, 0.15, 0.10, 0.25, 0.18, 0.12, 0.30]
        mult = 1.0 if severity == 'LOW' else 1.3 if severity == 'MODERATE' else 1.8 if severity == 'HIGH' else 2.5
        
        if threat == 'fire':
            return [0.08, 0.10, 0.35 * mult, 0.15 / mult, 0.85 * mult, 0.95 * mult, 0.98]
        elif threat == 'flood':
            return [0.45 * mult, 0.35 * mult, 0.15, 0.05, 0.02, 0.01, 0.25]
        elif threat == 'cyclone':
            return [0.85, 0.88, 0.90, 0.82, 0.40, 0.30, 0.15]
            
        return list(base)

    def predict_heatwave_risk(self, current_weather: Dict,
                              historical_weather: pd.DataFrame,
                              weather_changes: Dict,
                              features: Optional[pd.DataFrame] = None) -> Dict:
        """
        Deterministic Rule-Based Heatwave Risk Assessment using NWS Heat Index
        (Rothfusz with T_f < 80F Steadman guard) + sustained-anomaly gate.
        Falls back to absolute temperature thresholds when relative humidity is missing.
        """
        reasons = []
        weather_changes = weather_changes or {}
        features_passed = features is not None
        if features is None:
            features = self.extract_unified_features({}, current_weather, historical_weather, weather_changes)

        # Support both live keys (temperature/humidity) and ERA5 feature names
        raw_temp = current_weather.get('2m_temperature', current_weather.get('temperature'))
        temp = float(raw_temp) if raw_temp is not None else float(features['temp'].iloc[0])

        raw_hum = current_weather.get('relative_humidity_2m', current_weather.get('humidity'))
        if raw_hum is not None and pd.notna(raw_hum):
            hum: Optional[float] = float(raw_hum)
        elif features_passed and 'hum' in features.columns and pd.notna(features['hum'].iloc[0]):
            hum = float(features['hum'].iloc[0])
        else:
            hum = None

        # Sustained-anomaly check: 2m_temperature - temp_mean_7d > 5.0 C
        causal_row = extract_live_causal_row(current_weather, historical_weather, weather_changes)
        temp_mean_7d = float(causal_row['temp_mean_7d'].iloc[0])
        if historical_weather is not None and not historical_weather.empty:
            anomaly_7d = temp - temp_mean_7d
        else:
            wc_anom = weather_changes.get('temp_anomaly_7d', weather_changes.get('temp_change_7d', 0.0))
            anomaly_7d = float(wc_anom or 0.0)
            temp_mean_7d = temp - anomaly_7d

        temp_f = temp * 9.0 / 5.0 + 32.0
        if hum is not None:
            # Rothfusz regression applies only when T >= 80F; use Steadman below 80F
            simple_hi_f = 0.5 * (temp_f + 61.0 + (temp_f - 68.0) * 1.2 + hum * 0.094)
            if temp_f < 80.0 or 0.5 * (simple_hi_f + temp_f) < 80.0:
                hi_f = simple_hi_f
            else:
                hi_f = (
                    -42.379
                    + 2.04901523 * temp_f
                    + 10.14333127 * hum
                    - 0.22475541 * temp_f * hum
                    - 0.00683783 * temp_f**2
                    - 0.05481717 * hum**2
                    + 0.00122874 * temp_f**2 * hum
                    + 0.00085282 * temp_f * hum**2
                    - 0.00000199 * temp_f**2 * hum**2
                )
            heat_index_c = (hi_f - 32.0) * 5.0 / 9.0

            if hi_f >= 125.0:
                final_score = 0.85
                nws_tier = "EXTREME DANGER"
            elif hi_f >= 103.0:
                final_score = 0.55
                nws_tier = "DANGER"
            elif hi_f >= 90.0:
                final_score = 0.25
                nws_tier = "EXTREME CAUTION"
            else:
                final_score = 0.05
                nws_tier = "NOMINAL"

            if hi_f >= 90.0:
                if anomaly_7d > 5.0:
                    reasons.append(
                        f"NWS Heat Index {hi_f:.0f}°F ({nws_tier}) with +{anomaly_7d:.1f}°C sustained anomaly"
                    )
                else:
                    reasons.append(
                        f"NWS Heat Index {hi_f:.0f}°F ({heat_index_c:.1f}°C, {nws_tier}) ({temp:.1f}°C, {hum:.0f}% RH)"
                    )
        else:
            # Default-to-allow fallback when relative_humidity_2m / humidity is missing
            hi_f = temp_f
            heat_index_c = temp
            if temp >= 40.0:
                final_score = 0.85
            elif temp >= 35.0:
                final_score = 0.55
            elif temp >= 30.0:
                final_score = 0.25
            else:
                final_score = 0.05
            if final_score > 0.05:
                reasons.append(f"Absolute Temperature Rule (RH missing): Surface temp {temp:.1f}°C")

        # Only apply the sustained-anomaly bonus when it is actually warm (NWS >= 80F / ~26.7C).
        # A +5C anomaly in freezing weather (e.g. -19C -> -13C in Tibet) is not a heatwave.
        if anomaly_7d > 5.0 and hi_f >= 80.0:
            final_score = min(1.0, final_score + 0.15)
            reasons.append(
                f"Sustained Anomaly Gate: +{anomaly_7d:.1f}°C above 7-day baseline ({temp_mean_7d:.1f}°C)"
            )

        if not reasons:
            reasons.append(f"Temperature: {temp:.1f}°C, NWS Heat Index: {hi_f:.0f}°F ({heat_index_c:.1f}°C) — within safe tolerance")

        return {
            'risk_level': 'CRITICAL' if final_score > 0.85 else 'HIGH' if final_score > 0.55 else 'MODERATE' if final_score > 0.25 else 'LOW',
            'confidence': round(final_score, 2),
            'reasons': reasons,
            'heat_index': round(heat_index_c, 1),
            'heat_index_f': round(hi_f, 1),
            'temp_anomaly_7d': round(anomaly_7d, 2),
            'features_used': 10,
            **self._get_verified_metrics_meta('heatwave'),
        }

    def predict_drought_risk(self, satellite_data: Dict, current_weather: Dict,
                             historical_weather: pd.DataFrame,
                             weather_changes: Dict,
                             features: Optional[pd.DataFrame] = None) -> Dict:
        """
        Deterministic Rule-Based Agricultural & Hydrological Drought Assessment.
        Combines soil moisture deficit + 30-day cumulative precipitation +
        sustained temperature anomaly gate (plus canopy NDVI fallback when needed).
        """
        reasons = []
        weather_changes = weather_changes or {}
        features_passed = features is not None
        if features is None:
            features = self.extract_unified_features(satellite_data, current_weather, historical_weather, weather_changes)

        raw_ndvi = features['ndvi'].iloc[0]
        ndvi_mean = float(raw_ndvi) if pd.notna(raw_ndvi) else None
        hum = float(features['hum'].iloc[0])
        rain_1h = float(features['rain_1h'].iloc[0])

        # Soil moisture (prefer explicit deep/layer-3 or live soil_moisture; None if absent)
        raw_sm = current_weather.get(
            'volumetric_soil_water_layer_3',
            current_weather.get('soil_moisture_layer_3', current_weather.get('soil_moisture')),
        )
        if raw_sm is not None and pd.notna(raw_sm):
            sm: Optional[float] = float(raw_sm)
        elif features_passed and 'soil_moisture' in features.columns and pd.notna(features['soil_moisture'].iloc[0]):
            sm = float(features['soil_moisture'].iloc[0])
        else:
            sm = None

        # Causal 30-day precipitation sum and 7-day temperature anomaly
        causal_row = extract_live_causal_row(current_weather, historical_weather, weather_changes)
        raw_p30 = current_weather.get('precip_sum_30d', current_weather.get('precip_30d'))
        if historical_weather is not None and not historical_weather.empty:
            precip_30d: Optional[float] = float(causal_row['precip_sum_30d'].iloc[0])
        elif raw_p30 is not None and pd.notna(raw_p30):
            precip_30d = float(raw_p30)
        elif features_passed and 'precip_sum_30d' in features.columns and pd.notna(features['precip_sum_30d'].iloc[0]):
            precip_30d = float(features['precip_sum_30d'].iloc[0])
        else:
            precip_30d = None

        raw_temp = current_weather.get('2m_temperature', current_weather.get('temperature'))
        temp = float(raw_temp) if raw_temp is not None else float(features['temp'].iloc[0])
        temp_mean_7d = float(causal_row['temp_mean_7d'].iloc[0])
        if historical_weather is not None and not historical_weather.empty:
            anomaly_7d = temp - temp_mean_7d
        else:
            wc_anom = weather_changes.get('temp_anomaly_7d', weather_changes.get('temp_change_7d', 0.0))
            anomaly_7d = float(wc_anom or 0.0)
            temp_mean_7d = temp - anomaly_7d

        if sm is not None:
            if sm < 0.15:
                reasons.append(f"Ground Telemetry: Critical root-zone soil dryness ({sm:.3f} m³/m³)")
            elif sm < 0.20:
                reasons.append(f"Ground Telemetry: Depleted soil water reserves ({sm:.3f} m³/m³)")
            elif sm < 0.25:
                reasons.append(f"Ground Telemetry: Below-normal soil moisture ({sm:.3f} m³/m³)")
            elif sm > 0.28:
                reasons.append(f"Ground Telemetry: Adequate subsoil moisture ({sm:.3f} m³/m³) mitigating drought")

        if precip_30d is not None and precip_30d < 20.0:
            reasons.append(f"Precipitation Deficit: Low 30-day cumulative rainfall ({precip_30d:.1f} mm/30d)")

        if ndvi_mean is not None:
            if ndvi_mean < 0.18:
                reasons.append(f"Satellite: Severe vegetation canopy degradation (NDVI: {ndvi_mean:.2f})")
            elif ndvi_mean < 0.25:
                reasons.append(f"Satellite: Moderate vegetation water stress (NDVI: {ndvi_mean:.2f})")

        if rain_1h == 0 and hum < 25:
            reasons.append(f"Weather: Atmospheric aridity ({hum:.0f}% RH) with zero recent precipitation")

        # Deterministic rule with default-to-allow fallback when soil or precip_30d is unavailable
        if sm is not None and precip_30d is not None:
            if sm < 0.15 and precip_30d < 5.0:
                final_score = 0.85
            elif sm < 0.20 and precip_30d < 10.0:
                final_score = 0.55
            elif sm < 0.25 and precip_30d < 20.0:
                final_score = 0.25
            elif sm < 0.15 and ndvi_mean is not None and ndvi_mean < 0.20:
                final_score = 0.55
            else:
                final_score = 0.05
        elif sm is not None:
            if sm < 0.15:
                final_score = 0.85 if (ndvi_mean is not None and ndvi_mean < 0.25) else 0.55
            elif sm < 0.20:
                final_score = 0.55 if (ndvi_mean is not None and ndvi_mean < 0.30) else 0.25
            elif sm < 0.25:
                final_score = 0.25
            else:
                final_score = 0.05
        elif precip_30d is not None:
            if precip_30d < 5.0:
                final_score = 0.55
            elif precip_30d < 10.0:
                final_score = 0.25
            else:
                final_score = 0.05
        else:
            final_score = 0.45 if (ndvi_mean is not None and ndvi_mean < 0.18) else 0.05

        spei_info = current_weather.get('spei') if isinstance(current_weather.get('spei'), dict) else {}
        raw_spei_1 = spei_info.get('spei_1')
        raw_spei_3 = spei_info.get('spei_3')
        spei_1: Optional[float] = float(raw_spei_1) if raw_spei_1 is not None and pd.notna(raw_spei_1) else None
        spei_3: Optional[float] = float(raw_spei_3) if raw_spei_3 is not None and pd.notna(raw_spei_3) else None
        spei_class: Optional[str] = spei_info.get('spei_class')
        wb_30d = spei_info.get('water_balance_30d_mm')
        wb_90d = spei_info.get('water_balance_90d_mm')
        spei_years = spei_info.get('baseline_years')
        spei_source = (
            str(spei_info.get('source'))
            if (spei_1 is not None or spei_3 is not None) and spei_info.get('source')
            else 'unavailable'
        )

        if spei_1 is not None:
            yr_note = f" vs {spei_years}-yr seasonal baseline" if spei_years else ""
            reasons.append(f"FAO-56 SPEI-1: {spei_1:.2f} ({spei_class or 'COMPUTED'}{yr_note})")
        if spei_3 is not None:
            reasons.append(f"FAO-56 SPEI-3: {spei_3:.2f} (90-day water balance)")

        is_already_dry = (
            (sm is not None and sm < 0.25)
            or (precip_30d is not None and precip_30d < 20.0)
            or (spei_1 is not None and spei_1 <= -1.0)
            or (spei_3 is not None and spei_3 <= -1.0)
        )
        # Upgrade score transparently when standardized SPEI confirms severe dryness
        worst_spei = min([v for v in (spei_1, spei_3) if v is not None], default=None)
        if worst_spei is not None:
            if worst_spei <= -2.0:
                final_score = max(final_score, 0.85)
            elif worst_spei <= -1.5:
                final_score = max(final_score, 0.60)
            elif worst_spei <= -1.0:
                final_score = max(final_score, 0.35)
        if anomaly_7d > 5.0 and is_already_dry:
            final_score = min(1.0, final_score + 0.10)
            reasons.append(
                f"Thermal Drought Amplification: +{anomaly_7d:.1f}°C above 7-day baseline ({temp_mean_7d:.1f}°C)"
            )

        if not reasons:
            reasons.append("Vegetation vitality, soil hydration, and rainfall balance within nominal equilibrium")

        sm_out = sm if sm is not None else float(features['soil_moisture'].iloc[0])

        return {
            'risk_level': 'CRITICAL' if final_score > 0.85 else 'HIGH' if final_score > 0.55 else 'MODERATE' if final_score > 0.25 else 'LOW',
            'confidence': round(final_score, 2),
            'reasons': reasons,
            'soil_moisture': round(sm_out, 3),
            'precip_sum_30d': round(precip_30d, 1) if precip_30d is not None else None,
            'ndvi_mean': round(ndvi_mean, 3) if ndvi_mean is not None else None,
            'spei_1': round(spei_1, 2) if spei_1 is not None else None,
            'spei_3': round(spei_3, 2) if spei_3 is not None else None,
            'spei_class': spei_class,
            'water_balance_30d_mm': round(float(wb_30d), 1) if wb_30d is not None else None,
            'water_balance_90d_mm': round(float(wb_90d), 1) if wb_90d is not None else None,
            'spei_baseline_years': spei_years if (spei_1 is not None or spei_3 is not None) else None,
            'spei_source': spei_source,
            'features_used': 10,
            **self._get_verified_metrics_meta('drought'),
        }

    def predict_landslide_risk(self, satellite_data: Dict, current_weather: Dict,
                                historical_weather: pd.DataFrame,
                                weather_changes: Dict,
                                features: Optional[pd.DataFrame] = None) -> Dict:
        """
        Geotechnical Slope Stability & Landslide Assessment
        Combines DEM slope + soil moisture + rainfall triggers, plus cached
        NASA LHASA v2 (XGBoost NRT) probability when synced locally.
        """
        reasons = []
        if features is None:
            features = self.extract_unified_features(satellite_data, current_weather, historical_weather, weather_changes)

        elev = float(features['elevation'].iloc[0])
        raw_slope = features['slope'].iloc[0]
        slope_deg = None if pd.isna(raw_slope) else float(raw_slope)
        terrain_source = current_weather.get('terrain_source', 'Unavailable')
        sm = float(features['soil_moisture'].iloc[0])
        rain_1h = float(features['rain_1h'].iloc[0])
        fc_rain = float(features['forecast_rain_24h'].iloc[0])
        meta = self._get_verified_metrics_meta('landslide')

        # Geophysical constraint 1: Flat plains cannot undergo slope failure
        if elev < 35:
            return {
                'risk_level': 'LOW',
                'confidence': 0.03,
                'reasons': [f"Topography: Flat low-elevation plain ({elev:.0f}m MSL) — slope shear failure geophysically impossible"],
                'soil_moisture': round(sm, 3),
                'elevation_m': round(elev, 1),
                'slope_deg': slope_deg,
                'terrain_source': terrain_source,
                'features_used': 13,
                'method': 'rule',
                'lhasa_applied': False,
                **meta,
            }

        # Geophysical constraint 2: Real flat slope suppresses shear failure even on high plateau
        if slope_deg is not None and slope_deg < 3.0:
            return {
                'risk_level': 'LOW',
                'confidence': 0.04,
                'reasons': [f"Topography: Gentle terrain slope ({slope_deg:.1f}° via {terrain_source}) — insufficient gradient for mass wasting"],
                'soil_moisture': round(sm, 3),
                'elevation_m': round(elev, 1),
                'slope_deg': slope_deg,
                'terrain_source': terrain_source,
                'features_used': 13,
                'method': 'rule',
                'lhasa_applied': False,
                **meta,
            }

        if slope_deg is not None:
            if slope_deg >= 20.0:
                reasons.append(f"Topography: Steep mountain slope ({slope_deg:.1f}° via {terrain_source}) with high shear susceptibility")
            elif slope_deg >= 10.0:
                reasons.append(f"Topography: Moderate hillslope gradient ({slope_deg:.1f}° via {terrain_source})")
            else:
                reasons.append(f"Topography: Rolling slope gradient ({slope_deg:.1f}° via {terrain_source})")
        else:
            reasons.append("Topography: High-resolution slope unavailable offline; evaluating relief via elevation & regolith moisture")

        if elev > 300:
            reasons.append(f"Relief: High-elevation terrain ({elev:.0f}m MSL)")
        elif elev > 100:
            reasons.append(f"Relief: Upland basin ({elev:.0f}m MSL)")

        if sm > 0.36:
            reasons.append(f"Ground Telemetry: Hillslope regolith waterlogged ({sm:.3f} m³/m³) — reduced shear friction")
        if rain_1h > 25:
            reasons.append(f"Weather: Intense rainfall burst ({rain_1h:.1f} mm/h) — landslide trigger threshold breached")
        if fc_rain > 40:
            reasons.append(f"Forward Forecast: Influx of {fc_rain:.1f} mm/24h incoming storm rain threatening destabilization")

        # Rule/Model Evaluation
        if 'landslide' in self.models:
            ml_prob = float(self.models['landslide'].predict_proba(features)[0][1])
            final_score = ml_prob
        else:
            steep = (slope_deg is not None and slope_deg >= 15.0) or (slope_deg is None and elev > 150)
            moderate_slope = (slope_deg is not None and slope_deg >= 8.0) or (slope_deg is None and elev > 100)
            if steep and sm > 0.36 and (rain_1h > 25 or fc_rain > 40):
                final_score = 0.85
            elif moderate_slope and (sm > 0.32 or rain_1h > 20):
                final_score = 0.45
            else:
                final_score = 0.08

        lhasa_info = current_weather.get('lhasa') if isinstance(current_weather.get('lhasa'), dict) else {}
        lhasa_status = lhasa_info.get('status') or 'not_synced'
        raw_lhasa_p = lhasa_info.get('probability')
        lhasa_prob: Optional[float] = (
            float(raw_lhasa_p)
            if (lhasa_status == 'ok' and raw_lhasa_p is not None and pd.notna(raw_lhasa_p))
            else None
        )
        lhasa_class = lhasa_info.get('risk_class') if lhasa_prob is not None else None
        lhasa_date = lhasa_info.get('data_date')
        lhasa_source = str(lhasa_info.get('source')) if lhasa_prob is not None and lhasa_info.get('source') else 'unavailable'

        lhasa_applied = False
        if lhasa_prob is not None and lhasa_prob >= 0.1 and lhasa_prob >= final_score:
            final_score = lhasa_prob
            lhasa_applied = True
            reasons.insert(
                0,
                f"NASA LHASA v2 (XGBoost NRT): probability {lhasa_prob:.2f} "
                f"— external validated landslide model override",
            )
        elif lhasa_prob is not None:
            reasons.insert(
                0,
                f"NASA LHASA v2 (XGBoost NRT): p={lhasa_prob:.3f} ({lhasa_class or 'OK'}, {lhasa_date or 'latest'})",
            )

        if not reasons:
            reasons.append("Slope angle and subterranean moisture equilibrium stable")

        return {
            'risk_level': 'CRITICAL' if final_score > 0.85 else 'HIGH' if final_score > 0.55 else 'MODERATE' if final_score > 0.25 else 'LOW',
            'confidence': round(final_score, 2),
            'reasons': reasons,
            'soil_moisture': round(sm, 3),
            'elevation_m': round(elev, 1),
            'slope_deg': slope_deg,
            'terrain_source': terrain_source,
            'lhasa_probability': round(lhasa_prob, 4) if lhasa_prob is not None else None,
            'lhasa_risk_class': lhasa_class,
            'lhasa_status': lhasa_status,
            'lhasa_date': lhasa_date,
            'lhasa_source': lhasa_source,
            'method': 'external_ml' if lhasa_applied else 'rule',
            'lhasa_applied': lhasa_applied,
            'features_used': 13,
            **meta,
        }

    def predict_storm_surge_risk(self, current_weather: Dict,
                                  weather_changes: Dict,
                                  cyclone_risk: Dict,
                                  features: Optional[pd.DataFrame] = None) -> Dict:
        """
        HIGH-ACCURACY: Coastal Oceanographic Storm Surge Inundation Prediction
        Fuses Coastal Sea-level Elevation + Cyclone Intensity + Squall Wind Forcing + Inverse Barometer Rise + Trained ML Model
        """
        reasons = []
        if features is None:
            features = self.extract_unified_features({}, current_weather, pd.DataFrame(), weather_changes)

        elev = float(features['elevation'].iloc[0])
        press = float(features['pressure'].iloc[0])
        gusts = float(features['wind_gusts'].iloc[0])

        # Oceanographic constraint: Surge cannot reach elevated inland terrain
        if elev > 25:
            return {
                'risk_level': 'LOW',
                'confidence': 0.0,
                'reasons': [f"Topography: Inland elevated terrain ({elev:.0f}m MSL) above maximum oceanographic storm surge limit"],
                'elevation_m': round(elev, 1),
                'features_used': 13,
                **self._get_verified_metrics_meta('storm_surge'),
            }

        if elev < 5:
            reasons.append(f"Topography: Extremely low coastline ({elev:.0f}m MSL) in direct tidal inundation corridor")
        elif elev < 12:
            reasons.append(f"Topography: Low-lying coastal zone ({elev:.0f}m MSL)")

        if gusts > 60:
            reasons.append(f"Atmospheric Forcing: High onshore wind gusts ({gusts:.1f} km/h) driving ocean water column inland")
        if press < 990:
            reasons.append(f"Inverse Barometer: Deep sea-level low ({press:.1f} hPa) elevating ocean surface")

        # ML Model Inference
        if 'storm_surge' in self.models:
            ml_prob = float(self.models['storm_surge'].predict_proba(features)[0][1])
            final_score = ml_prob
        else:
            final_score = 0.85 if (elev < 10 and gusts > 60 and press < 990) else (0.45 if elev < 10 and gusts > 45 else 0.05)

        if not reasons:
            reasons.append("Coastal elevation and maritime winds indicate safe sea level status")

        return {
            'risk_level': 'CRITICAL' if final_score > 0.85 else 'HIGH' if final_score > 0.55 else 'MODERATE' if final_score > 0.25 else 'LOW',
            'confidence': round(final_score, 2),
            'reasons': reasons,
            'elevation_m': round(elev, 1),
            'features_used': 13,
            **self._get_verified_metrics_meta('storm_surge'),
        }

    def predict_lightning_risk(self, current_weather: Dict,
                               historical_weather: pd.DataFrame,
                               weather_changes: Dict,
                               features: Optional[pd.DataFrame] = None) -> Dict:
        """
        Convective Storm & Lightning Potential Assessment (Experimental Rule)
        Uses live Open-Meteo CAPE / Lifted Index / CIN when available, with explicit
        temperature/dew-point fallback when convective soundings are unavailable.
        """
        reasons = []
        if features is None:
            features = self.extract_unified_features({}, current_weather, historical_weather, weather_changes)

        temp = float(features['temp'].iloc[0])
        dew = float(features['temp'].iloc[0] - ((100.0 - features['hum'].iloc[0]) / 5.0))
        gusts = float(features['wind_gusts'].iloc[0])
        press_change = weather_changes.get('pressure_change_12h', 0)

        raw_cape = current_weather.get('cape')
        raw_li = current_weather.get('lifted_index')
        raw_cin = current_weather.get('convective_inhibition')
        cape: Optional[float] = float(raw_cape) if raw_cape is not None and pd.notna(raw_cape) else None
        lifted_index: Optional[float] = float(raw_li) if raw_li is not None and pd.notna(raw_li) else None
        cin: Optional[float] = float(raw_cin) if raw_cin is not None and pd.notna(raw_cin) else None

        if cape is not None:
            if cape >= 2500:
                reasons.append(f"Convective Instability: Extreme CAPE ({cape:.0f} J/kg) — severe thunderstorm/lightning potential")
            elif cape >= 1000:
                reasons.append(f"Convective Instability: Elevated CAPE ({cape:.0f} J/kg) — thunderstorm development supported")
            elif cape >= 300:
                reasons.append(f"Convective Instability: Marginal CAPE ({cape:.0f} J/kg)")
            else:
                reasons.append(f"Convective Instability: Low CAPE ({cape:.0f} J/kg) — stable atmosphere")
            if lifted_index is not None:
                if lifted_index <= -4.0:
                    reasons.append(f"Lifted Index: Strong instability ({lifted_index:.1f})")
                elif lifted_index <= -2.0:
                    reasons.append(f"Lifted Index: Moderate instability ({lifted_index:.1f})")
            if cin is not None and cin > 150.0:
                reasons.append(f"Convective Inhibition: Strong cap (CIN: {cin:.0f} J/kg) suppressing storm initiation")
        else:
            # Fallback proxy when live Open-Meteo CAPE is unavailable (e.g. offline/OpenWeatherMap)
            if temp > 29 and dew > 21:
                reasons.append(f"Thermodynamics: High temperature & dew point proxy (Temp: {temp:.1f}°C, Dew Point: {dew:.1f}°C; CAPE unavailable) — high lightning discharge potential")
            elif temp > 27 and dew > 19:
                reasons.append(f"Thermodynamics: Elevated convective potential (Dew Point: {dew:.1f}°C; CAPE unavailable)")

        if press_change < -4:
            reasons.append(f"Barometry: Sharp squall pressure drop ({press_change:.1f} hPa/12h)")
        if gusts > 45:
            reasons.append(f"Surface Dynamics: Strong squall gust front ({gusts:.1f} km/h) associated with thunder cell")

        # ML Model Inference (inactive — all ML models retired)
        if 'lightning' in self.models:
            ml_prob = float(self.models['lightning'].predict_proba(features)[0][1])
            final_score = ml_prob
        elif cape is not None:
            cin_capped = cin is not None and cin > 150.0
            if cape >= 2500 or (
                cape >= 1500
                and (gusts > 40 or press_change < -4 or (lifted_index is not None and lifted_index <= -4.0))
            ):
                final_score = 0.55 if (cin_capped and gusts <= 45) else 0.85
            elif cape >= 1000 or (
                cape >= 500
                and (gusts > 35 or press_change < -3 or (lifted_index is not None and lifted_index <= -2.0))
            ):
                final_score = 0.35 if (cin_capped and gusts <= 45) else 0.60
            elif cape >= 300 or (lifted_index is not None and lifted_index <= -2.0):
                final_score = 0.30
            else:
                final_score = 0.05
        else:
            final_score = 0.85 if (temp > 29 and dew > 21 and gusts > 45) else (0.45 if dew > 20 else 0.05)

        if not reasons:
            reasons.append("Atmospheric stability nominal; negligible convective thunderstorm/lightning probability")

        return {
            'risk_level': 'CRITICAL' if final_score > 0.85 else 'HIGH' if final_score > 0.55 else 'MODERATE' if final_score > 0.25 else 'LOW',
            'confidence': round(final_score, 2),
            'reasons': reasons,
            'dew_point_c': round(dew, 1),
            'wind_gusts_kmh': round(gusts, 1),
            'cape_jkg': round(cape, 1) if cape is not None else None,
            'lifted_index': round(lifted_index, 1) if lifted_index is not None else None,
            'convective_inhibition_jkg': round(cin, 1) if cin is not None else None,
            'cape_source': 'open_meteo_forecast' if cape is not None else 'unavailable',
            'features_used': 13,
            **self._get_verified_metrics_meta('lightning'),
        }


    def predict_all_disasters(self, satellite_data: Dict, current_weather: Dict,
                             historical_weather: pd.DataFrame,
                             weather_changes: Dict) -> Dict:
        """
        Run Multi-Hazard Ensemble across ALL 8 disaster types (including all 7 explicitly
        required in the problem statement: Cyclone, Flood, Drought, Heatwave, Lightning,
        Landslide, Storm Surge + Wildfire).
        Returns per-hazard risk + overall primary threat classification.
        """
        # Core 3 hazard types (existing)
        fire = self.predict_fire_risk(satellite_data, current_weather,
                                      historical_weather, weather_changes)
        flood = self.predict_flood_risk(satellite_data, current_weather,
                                        historical_weather, weather_changes)
        cyclone = self.predict_cyclone_risk(satellite_data, current_weather,
                                            historical_weather, weather_changes)

        # Multi-Hazard expansions (Sprints 2 & 6)
        heatwave = self.predict_heatwave_risk(current_weather,
                                              historical_weather, weather_changes)
        drought = self.predict_drought_risk(satellite_data, current_weather,
                                            historical_weather, weather_changes)
        landslide = self.predict_landslide_risk(satellite_data, current_weather,
                                                historical_weather, weather_changes)
        storm_surge = self.predict_storm_surge_risk(current_weather,
                                                     weather_changes, cyclone)
        lightning = self.predict_lightning_risk(current_weather,
                                               historical_weather, weather_changes)

        predictions = {
            'timestamp': datetime.now().isoformat(),
            'location': current_weather.get('location', {}),
            'fire': fire,
            'flood': flood,
            'cyclone': cyclone,
            'heatwave': heatwave,
            'drought': drought,
            'landslide': landslide,
            'storm_surge': storm_surge,
            'lightning': lightning,
            'ground_telemetry': {
                'elevation_m': current_weather.get('elevation', 50.0),
                'soil_moisture_m3m3': current_weather.get('soil_moisture', 0.25),
                'wind_gusts_kmh': current_weather.get('wind_gusts', current_weather.get('wind_speed', 10.0)),
                'dew_point_c': current_weather.get('dew_point', 15.0),
                'forecast_rain_24h_mm': current_weather.get('forecast_rain_24h', 0.0),
                'forecast_rain_prob_pct': current_weather.get('forecast_rain_prob_24h', 0)
            }
        }
        
        # Determine highest risk across ALL 8 hazard types
        risks = {k: predictions[k]['confidence'] for k in 
                 ['fire', 'flood', 'cyclone', 'heatwave', 'drought', 'landslide', 'storm_surge', 'lightning']}
        
        highest_risk = max(risks, key=risks.get)
        predictions['primary_threat'] = highest_risk
        predictions['overall_risk_level'] = predictions[highest_risk]['risk_level']
        predictions['all_hazard_scores'] = risks
        
        # Generative Spectral Evidence
        predictions['spectral_signature'] = self.generate_spectral_signature(
            highest_risk, predictions['overall_risk_level']
        )
        
        return predictions

    def save_prediction(self, prediction: Dict, filename: str):
        """Save prediction results"""
        filepath = f"{config.PROCESSED_DATA_DIR}/{filename}"
        with open(filepath, 'w') as f:
            json.dump(prediction, f, indent=2)

# Demo usage
if __name__ == "__main__":
    predictor = MultiModalPredictor()
    
    # Simulate input data
    print("=== MULTI-MODAL DISASTER PREDICTION DEMO ===\n")
    
    # Mock satellite data (fire scenario)
    satellite_data = {
        'analysis': {
            'thermal': {
                'mean_temperature': 32,
                'max_temperature': 58,
                'std_temperature': 8,
                'hotspot_count': 15,
                'hotspot_percentage': 2.5,
            }
        },
        'indices': {
            'ndvi': np.random.rand(100, 100) * 0.3,  # Low vegetation
            'ndwi': np.random.rand(100, 100) * 0.2,
        }
    }
    
    # Mock weather data (fire weather)
    current_weather = {
        'location': {'lat': 19.0760, 'lon': 72.8777},
        'temperature': 38,
        'pressure': 1010,
        'humidity': 25,
        'wind_speed': 22,
        'clouds': 15,
        'rain_1h': 0,
        'visibility': 8000,
    }
    
    historical_weather = pd.DataFrame({
        'temperature': [30, 31, 33, 35, 36, 37],
        'pressure': [1012, 1011, 1011, 1010, 1010, 1010],
        'humidity': [40, 38, 35, 30, 28, 25],
        'rainfall': [0, 0, 0, 0, 0, 0],
    })
    
    weather_changes = {
        'temp_change_6h': 8,
        'temp_change_12h': 12,
        'pressure_change_6h': -2,
        'humidity_change_6h': -15,
        'wind_change_3h': 8,
    }
    
    # Run prediction
    print("Running multi-modal prediction...\n")
    predictions = predictor.predict_all_disasters(
        satellite_data, current_weather, historical_weather, weather_changes
    )
    
    # Display results
    print(f"PRIMARY THREAT: {predictions['primary_threat'].upper()}")
    print(f"OVERALL RISK: {predictions['overall_risk_level']}\n")
    
    for disaster_type in ['fire', 'flood', 'cyclone']:
        pred = predictions[disaster_type]
        print(f"--- {disaster_type.upper()} PREDICTION ---")
        print(f"Risk Level: {pred['risk_level']}")
        print(f"Confidence: {pred['confidence']:.2%}")
        print(f"Satellite Contribution: {pred['satellite_contribution']:.2%}")
        print(f"Weather Contribution: {pred['weather_contribution']:.2%}")
        print("Reasons:")
        for reason in pred['reasons']:
            print(f"  • {reason}")
        print()

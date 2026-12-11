# -*- coding: utf-8 -*-
"""天空状态端点：按位置拉当前天气 + 算太阳位置，驱动演播室开口处的天空。

数据源 Open-Meteo（免费、无 key）：current 天气（weather_code / cloud_cover /
temperature）+ 时区偏移。太阳仰角/方位角在这里用 NOAA 近似公式算好，前端只
负责渲染（three Sky），不碰时区与天文计算。

位置默认深圳（LIVE_SKY_LAT / LIVE_SKY_LON），前端可带 lat/lon 查询参数覆盖。
天气带缓存（LIVE_SKY_TTL 秒），别每次刷新打外网。
"""

from __future__ import annotations

import asyncio
import json
import math
import time
import urllib.request
from datetime import datetime, timedelta

from aiohttp import web

from app.config import cfg

# WMO 天气码 → 中文标签（前端按码 + 云量映射天空参数）。
WMO_LABELS = {
    0: "晴", 1: "基本晴", 2: "多云", 3: "阴",
    45: "雾", 48: "雾凇",
    51: "毛毛雨", 53: "毛毛雨", 55: "毛毛雨", 56: "冻毛毛雨", 57: "冻毛毛雨",
    61: "小雨", 63: "中雨", 65: "大雨", 66: "冻雨", 67: "冻雨",
    71: "小雪", 73: "中雪", 75: "大雪", 77: "雪粒",
    80: "阵雨", 81: "阵雨", 82: "强阵雨",
    85: "阵雪", 86: "阵雪",
    95: "雷暴", 96: "雷暴伴冰雹", 99: "雷暴伴冰雹",
}

_CACHE: dict[str, tuple[float, dict]] = {}


def _parse_float(raw, default: float) -> float:
    try:
        v = float(raw)
        return v if math.isfinite(v) else default
    except (TypeError, ValueError):
        return default


def _sun_position(lat: float, lon: float, utc_offset_s: int, local_iso: str) -> dict:
    """太阳仰角/方位角（度），用 NOAA 近似公式。local_iso 是目标位置当地时间。"""
    dt = datetime.fromisoformat(local_iso)
    day_of_year = dt.timetuple().tm_yday
    hour = dt.hour + dt.minute / 60.0 + dt.second / 3600.0

    gamma = 2.0 * math.pi / 365.0 * (day_of_year - 1 + (hour - 12.0) / 24.0)
    decl = (
        0.006918
        - 0.399912 * math.cos(gamma)
        + 0.070257 * math.sin(gamma)
        - 0.006758 * math.cos(2.0 * gamma)
        + 0.000907 * math.sin(2.0 * gamma)
        - 0.002697 * math.cos(3.0 * gamma)
        + 0.00148 * math.sin(3.0 * gamma)
    )
    eot = 229.18 * (
        0.000075
        + 0.001868 * math.cos(gamma)
        - 0.032077 * math.sin(gamma)
        - 0.014615 * math.cos(2.0 * gamma)
        - 0.040849 * math.sin(2.0 * gamma)
    )

    standard_meridian = utc_offset_s / 3600.0 * 15.0
    time_correction = 4.0 * (lon - standard_meridian) + eot
    true_solar_min = hour * 60.0 + time_correction
    hour_angle = (true_solar_min - 12.0 * 60.0) * 0.25

    lat_r = math.radians(lat)
    hour_r = math.radians(hour_angle)
    sin_decl, cos_decl = math.sin(decl), math.cos(decl)
    sin_lat, cos_lat = math.sin(lat_r), math.cos(lat_r)

    cos_zenith = sin_lat * sin_decl + cos_lat * cos_decl * math.cos(hour_r)
    cos_zenith = max(-1.0, min(1.0, cos_zenith))
    zenith = math.acos(cos_zenith)
    elevation = 90.0 - math.degrees(zenith)

    denom = cos_lat * math.sin(zenith)
    cos_az = (sin_decl - sin_lat * cos_zenith) / denom if denom > 1e-9 else 0.0
    cos_az = max(-1.0, min(1.0, cos_az))
    azimuth = math.degrees(math.acos(cos_az))
    if hour_angle > 0:
        azimuth = 360.0 - azimuth

    return {
        "elevation": round(elevation, 2),
        "azimuth": round(azimuth, 2),
        "daylight": elevation > -0.833,
        "day_of_year": day_of_year,
        "hour": round(hour, 3),
    }


def _fetch(lat: float, lon: float) -> dict:
    url = (
        "https://api.open-meteo.com/v1/forecast"
        "?latitude=%.5f&longitude=%.5f"
        "&current=temperature_2m,weather_code,cloud_cover"
        "&timezone=auto"
    ) % (lat, lon)
    req = urllib.request.Request(url, headers={"User-Agent": "co-cast-sky/1.0"})
    with urllib.request.urlopen(req, timeout=8) as r:
        return json.loads(r.read().decode("utf-8"))


def _fallback(lat: float, lon: float, why: str) -> dict:
    """拉不到天气时兜底：晴、近似北京时间，太阳位置仍按公式算。"""
    local = datetime.utcnow() + timedelta(hours=8)
    iso = local.strftime("%Y-%m-%dT%H:%M")
    return {
        "ok": False,
        "why": why,
        "location": {"lat": round(lat, 4), "lon": round(lon, 4),
                     "name": cfg.sky_name, "timezone": "Asia/Shanghai"},
        "time": {**_sun_position(lat, lon, 28800, iso), "iso": iso, "source": "fallback"},
        "weather": {"code": 0, "label": "晴", "cloud_cover": 0, "temp_c": None},
    }


def _build(lat: float, lon: float, raw: dict) -> dict:
    cur = raw.get("current") or {}
    tz = int(raw.get("utc_offset_seconds") or 0)
    local_iso = str(cur.get("time") or "")
    code = int(cur.get("weather_code") or 0)
    cloud = float(cur.get("cloud_cover") or 0)
    temp = cur.get("temperature_2m")
    try:
        sun = _sun_position(lat, lon, tz, local_iso)
    except Exception:
        sun = {"elevation": 30.0, "azimuth": 180.0, "daylight": True,
               "day_of_year": 0, "hour": 12.0}
    return {
        "ok": True,
        "location": {"lat": round(lat, 4), "lon": round(lon, 4),
                     "name": cfg.sky_name, "timezone": raw.get("timezone") or ""},
        "time": {**sun, "iso": local_iso, "source": "open-meteo"},
        "weather": {
            "code": code,
            "label": WMO_LABELS.get(code, "未知"),
            "cloud_cover": cloud,
            "temp_c": temp,
        },
    }


async def get_sky(request):
    lat = max(-90.0, min(90.0, _parse_float(request.query.get("lat"), cfg.sky_lat)))
    lon = max(-180.0, min(180.0, _parse_float(request.query.get("lon"), cfg.sky_lon)))
    key = "%.3f,%.3f" % (lat, lon)
    now = time.time()
    hit = _CACHE.get(key)
    if hit and now - hit[0] < cfg.sky_ttl:
        data = hit[1]
    else:
        try:
            raw = await asyncio.to_thread(_fetch, lat, lon)
            data = _build(lat, lon, raw)
        except Exception as e:
            data = _fallback(lat, lon, str(e))
        _CACHE[key] = (now, data)
    resp = web.json_response(data)
    resp.headers["Cache-Control"] = "no-store"
    return resp

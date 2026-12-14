from __future__ import annotations

import copy
import json
import logging
import re
import threading
from collections.abc import Callable, Iterable
from importlib import resources
from typing import TypedDict

import software.network.http as http_client
from software.network.http.defaults import DEFAULT_HTTP_HEADERS

_BENEFIT_AREA_INFO_URL = "https://www.juliangip.com/downLoadAreaInfo"
_BENEFIT_FETCH_TIMEOUT_SECONDS = 10
_AREA_CODE_PATTERN = re.compile(r"^\d{6}$")
_ONLINE_PROVINCE_PATTERN = re.compile(r"^\s*省份[:：]\s*(?P<province>.+?)\s*$")
_ONLINE_CITY_PATTERN = re.compile(r"^\s*城市[:：]\s*(?P<city>.+?)(?:\s+运营商[:：].*)?$")

_MUNICIPALITY_REQUEST_NAMES = {
    "110000": "北京",
    "120000": "天津",
    "310000": "上海",
    "500000": "重庆",
}
_PROVINCE_SUFFIXES = (
    "维吾尔自治区",
    "回族自治区",
    "壮族自治区",
    "特别行政区",
    "自治区",
    "省",
    "市",
)
_CITY_SUFFIXES = ("特别行政区", "自治州", "地区", "盟", "市")


class Province(TypedDict, total=False):
    code: str
    name: str
    cities: list[dict[str, str]]


class CityEntry(TypedDict):
    code: str
    name: str
    normalized_name: str
    request_name: str
    raw: dict[str, str]


class ProvinceEntry(TypedDict):
    code: str
    name: str
    request_name: str
    raw: Province
    cities: list[CityEntry]


_AREA_CODES_CACHE: dict[str, list[Province]] | None = None
_SUPPORTED_CODES_CACHE: tuple[set[str], bool] | None = None
_BENEFIT_CACHE_LOCK = threading.RLock()
_BENEFIT_SUPPORTED_AREAS_CACHE: list[Province] | None = None
_BENEFIT_CITY_CODE_INDEX_CACHE: dict[str, str] | None = None


def _read_asset_text(filename: str) -> str:
    try:
        asset_file = (
            resources.files("surveycore").joinpath("data", filename)
            if filename == "area_codes_2022.json"
            else resources.files("software.assets").joinpath(filename)
        )
        return asset_file.read_text(encoding="utf-8")
    except Exception:
        return ""


def _strip_suffixes(name: str | None, suffixes: tuple[str, ...]) -> str:
    text = re.sub(r"\s+", "", str(name or "").strip())
    for suffix in suffixes:
        if text.endswith(suffix):
            return text[: -len(suffix)]
    return text


def _normalize_province_name(name: str | None) -> str:
    return _strip_suffixes(name, _PROVINCE_SUFFIXES)


def _normalize_city_name(name: str | None) -> str:
    text = re.sub(r"\s+", "", str(name or "").strip())
    return text if text == "市辖区" else _strip_suffixes(text, _CITY_SUFFIXES)


def _normalize_area_code(area_code: str | None) -> str:
    text = str(area_code or "").strip()
    return text if _AREA_CODE_PATTERN.fullmatch(text) else ""


def load_supported_area_codes() -> tuple[set[str], bool]:
    global _SUPPORTED_CODES_CACHE
    if _SUPPORTED_CODES_CACHE is not None:
        return _SUPPORTED_CODES_CACHE
    codes: set[str] = set()
    has_all = False
    for raw_line in _read_asset_text("area.txt").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        code = parts[-1].strip()
        if code.lower() == "all":
            has_all = True
        elif _AREA_CODE_PATTERN.fullmatch(code):
            codes.add(code)
    _SUPPORTED_CODES_CACHE = (codes, has_all)
    return _SUPPORTED_CODES_CACHE


def load_area_codes(supported_only: bool = False) -> list[Province]:
    global _AREA_CODES_CACHE
    if _AREA_CODES_CACHE is None:
        try:
            _AREA_CODES_CACHE = json.loads(_read_asset_text("area_codes_2022.json") or "{}")
        except Exception:
            _AREA_CODES_CACHE = {}
    provinces: list[Province] | None = (
        _AREA_CODES_CACHE.get("provinces") if isinstance(_AREA_CODES_CACHE, dict) else None
    )
    if not isinstance(provinces, list):
        return []
    if not supported_only:
        return provinces
    supported_codes, _ = load_supported_area_codes()
    if not supported_codes:
        return []
    filtered: list[Province] = []
    for province in provinces:
        if not isinstance(province, dict):
            continue
        cities = province.get("cities")
        supported_cities = [
            city
            for city in (cities if isinstance(cities, list) else [])
            if isinstance(city, dict) and str(city.get("code") or "") in supported_codes
        ]
        if str(province.get("code") or "") in supported_codes or supported_cities:
            filtered.append({**province, "cities": supported_cities})
    return filtered


def _build_local_area_lookup() -> tuple[list[Province], dict[str, ProvinceEntry]]:
    provinces = load_area_codes(supported_only=False)
    province_lookup: dict[str, ProvinceEntry] = {}
    for province in provinces:
        if not isinstance(province, dict):
            continue
        p_code = _normalize_area_code(province.get("code"))
        p_name = str(province.get("name") or "").strip()
        if not p_code or not p_name:
            continue
        p_req = _MUNICIPALITY_REQUEST_NAMES.get(p_code, _normalize_province_name(p_name))
        cities = province.get("cities")
        city_entries: list[CityEntry] = []
        for city in cities if isinstance(cities, list) else []:
            if not isinstance(city, dict):
                continue
            c_code = _normalize_area_code(city.get("code"))
            c_name = str(city.get("name") or "").strip()
            if not c_code or not c_name:
                continue
            req = (
                p_req
                if c_name == "市辖区" and p_code in _MUNICIPALITY_REQUEST_NAMES
                else _normalize_city_name(c_name)
            )
            city_entries.append(
                {
                    "code": c_code,
                    "name": c_name,
                    "normalized_name": _normalize_city_name(req),
                    "request_name": req,
                    "raw": city,
                }
            )
        province_lookup[_normalize_province_name(p_name)] = {
            "code": p_code,
            "name": p_name,
            "request_name": p_req,
            "raw": province,
            "cities": city_entries,
        }
    return provinces, province_lookup


def _download_benefit_area_text() -> str:
    response = http_client.get(
        _BENEFIT_AREA_INFO_URL,
        timeout=_BENEFIT_FETCH_TIMEOUT_SECONDS,
        headers=DEFAULT_HTTP_HEADERS,
        proxies={},
    )
    response.raise_for_status()
    return str(response.text or "")


def _parse_benefit_area_text(content: str) -> dict[str, set[str]]:
    provinces: dict[str, set[str]] = {}
    current_province = ""
    for raw_line in str(content or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if m := _ONLINE_PROVINCE_PATTERN.match(line):
            current_province = _normalize_province_name(m.group("province"))
            provinces.setdefault(current_province, set())
        elif (
            current_province
            and (m := _ONLINE_CITY_PATTERN.match(line))
            and (city_name := _normalize_city_name(m.group("city")))
        ):
            provinces.setdefault(current_province, set()).add(city_name)
    return {k: v for k, v in provinces.items() if v}


def _collect_benefit_areas(
    provinces_iter: Iterable[tuple[ProvinceEntry, set[str]]],
    city_matches: Callable[[CityEntry, set[str]], bool],
) -> tuple[list[Province], dict[str, str]]:
    filtered_provinces: list[Province] = []
    city_code_index: dict[str, str] = {}
    for local_province, ctx in provinces_iter:
        matched_cities: list[dict[str, str]] = []
        for city_entry in local_province["cities"]:
            if city_matches(city_entry, ctx):
                matched_cities.append(dict(city_entry["raw"]))
                city_code_index[str(city_entry["code"])] = str(city_entry["request_name"])
        if matched_cities:
            filtered_provinces.append({**local_province["raw"], "cities": matched_cities})
    return filtered_provinces, city_code_index


def _build_benefit_supported_data_from_online() -> tuple[list[Province], dict[str, str]]:
    _, province_lookup = _build_local_area_lookup()
    online_supported = _parse_benefit_area_text(_download_benefit_area_text())
    pairs = (
        (lp, cities)
        for name, cities in online_supported.items()
        if (lp := province_lookup.get(name))
    )
    return _collect_benefit_areas(
        pairs, lambda entry, cities: str(entry.get("normalized_name") or "") in cities
    )


def _build_benefit_supported_data_from_local_fallback() -> tuple[list[Province], dict[str, str]]:
    supported_codes, _ = load_supported_area_codes()
    _, province_lookup = _build_local_area_lookup()
    return _collect_benefit_areas(
        ((p, supported_codes) for p in province_lookup.values()),
        lambda entry, codes: str(entry.get("code") or "") in codes,
    )


def _ensure_benefit_cache(force_refresh: bool = False) -> None:
    global _BENEFIT_SUPPORTED_AREAS_CACHE, _BENEFIT_CITY_CODE_INDEX_CACHE
    with _BENEFIT_CACHE_LOCK:
        if (
            not force_refresh
            and _BENEFIT_SUPPORTED_AREAS_CACHE is not None
            and _BENEFIT_CITY_CODE_INDEX_CACHE is not None
        ):
            return
        try:
            areas, index = _build_benefit_supported_data_from_online()
            if not areas or not index:
                raise RuntimeError("benefit 在线地区列表为空")
            logging.info(
                "benefit 地区支持列表已从在线 TXT 刷新：省份=%s 城市=%s", len(areas), len(index)
            )
        except Exception as exc:
            logging.warning("benefit 在线地区查询失败，回退本地地区交集：%s", exc)
            areas, index = _build_benefit_supported_data_from_local_fallback()
        _BENEFIT_SUPPORTED_AREAS_CACHE, _BENEFIT_CITY_CODE_INDEX_CACHE = areas, index


def load_benefit_supported_areas(force_refresh: bool = False) -> list[Province]:
    _ensure_benefit_cache(force_refresh=force_refresh)
    with _BENEFIT_CACHE_LOCK:
        return copy.deepcopy(_BENEFIT_SUPPORTED_AREAS_CACHE or [])


def build_benefit_city_code_index(force_refresh: bool = False) -> dict[str, str]:
    _ensure_benefit_cache(force_refresh=force_refresh)
    with _BENEFIT_CACHE_LOCK:
        return dict(_BENEFIT_CITY_CODE_INDEX_CACHE or {})


def resolve_proxy_area_for_source(source: str, area_code: str | None) -> str:
    normalized_code = _normalize_area_code(area_code)
    if not normalized_code:
        return ""
    if str(source or "").strip().lower() == "benefit":
        return str(build_benefit_city_code_index().get(normalized_code) or "")
    return normalized_code

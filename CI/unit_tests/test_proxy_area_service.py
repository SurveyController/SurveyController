from __future__ import annotations

import json

from software.network.proxy.areas import service


def _reset_area_caches() -> None:
    service._AREA_CODES_CACHE = service._SUPPORTED_CODES_CACHE = None
    service._BENEFIT_SUPPORTED_AREAS_CACHE = service._BENEFIT_CITY_CODE_INDEX_CACHE = None


def _fake_areas(gd_cities: list[dict[str, str]]):
    def _loader(supported_only: bool = False):
        assert supported_only is False
        return [
            {"code": "440000", "name": "广东省", "cities": gd_cities},
            {"code": "110000", "name": "北京市", "cities": [{"code": "110100", "name": "市辖区"}]},
        ]

    return _loader


def test_load_supported_area_codes_and_filtered_tree(patch_attrs) -> None:
    _reset_area_caches()
    patch_attrs(
        (
            service,
            "_read_asset_text",
            lambda name: (
                "北京 110100\n# 注释\nbad-line\n全部 all\n上海 310100\n"
                if name == "area.txt"
                else ""
            ),
        )
    )
    assert service.load_supported_area_codes() == ({"110100", "310100"}, True)

    _reset_area_caches()
    provinces = [
        {
            "code": "110000",
            "name": "北京市",
            "cities": [{"code": "110100", "name": "市辖区"}, {"code": "110200", "name": "不支持"}],
        },
        {"code": "310000", "name": "上海市", "cities": [{"code": "310100", "name": "市辖区"}]},
    ]
    patch_attrs(
        (
            service,
            "_read_asset_text",
            lambda name: (
                json.dumps({"provinces": provinces})
                if name == "area_codes_2022.json"
                else "北京 110100\n"
            ),
        )
    )
    assert service.load_area_codes(supported_only=False) == provinces
    assert service.load_area_codes(supported_only=True) == [
        {"code": "110000", "name": "北京市", "cities": [{"code": "110100", "name": "市辖区"}]}
    ]


def test_parse_benefit_area_text_normalizes_province_and_city_names() -> None:
    content = "省份：广东省\n城市：广州市 运营商：电信\n城市：深圳市\n省份：内蒙古自治区\n城市：呼和浩特市\n"
    assert service._parse_benefit_area_text(content) == {
        "广东": {"广州", "深圳"},
        "内蒙古": {"呼和浩特"},
    }


def test_benefit_online_and_local_fallback(patch_attrs) -> None:
    _reset_area_caches()
    patch_attrs(
        (
            service,
            "load_area_codes",
            _fake_areas(
                [
                    {"code": "440100", "name": "广州市"},
                    {"code": "440300", "name": "深圳市"},
                    {"code": "441900", "name": "东莞市"},
                ]
            ),
        ),
        (
            service,
            "_download_benefit_area_text",
            lambda: "省份：广东省\n城市：深圳市 运营商：联通\n省份：北京市\n城市：北京\n",
        ),
    )
    areas, index = service._build_benefit_supported_data_from_online()
    assert areas == [
        {"code": "440000", "name": "广东省", "cities": [{"code": "440300", "name": "深圳市"}]},
        {"code": "110000", "name": "北京市", "cities": [{"code": "110100", "name": "市辖区"}]},
    ]
    assert index == {"440300": "深圳", "110100": "北京"}

    _reset_area_caches()
    patch_attrs(
        (service, "load_supported_area_codes", lambda: ({"440100", "110100"}, False)),
        (service, "load_area_codes", _fake_areas([{"code": "440100", "name": "广州市"}])),
        (
            service,
            "_build_benefit_supported_data_from_online",
            lambda: (_ for _ in ()).throw(RuntimeError("network down")),
        ),
    )
    assert service.resolve_proxy_area_for_source("default", "440100") == "440100"
    assert service.resolve_proxy_area_for_source("benefit", "440100") == "广州"
    assert service.resolve_proxy_area_for_source("benefit", "bad") == ""
    assert service.build_benefit_city_code_index() == {"440100": "广州", "110100": "北京"}

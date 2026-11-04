"""按 gazetteer.yaml 给 coastline.geojson 的岛礁轮廓配上名字，输出 islands.geojson。

coastline.geojson 从 aisfornh 复制而来（2026-11-04，aisfornh 提交 070fa6f），两边各用各的，不自动同步。
每个名录条目用 point 找轮廓：先找包含它的，没有就找 MAX_KM 公里内最近的，再没有就报错，要改 point。

用法：python geo/build_islands.py          # 生成 islands.geojson 并打印核对表
      python geo/build_islands.py --html   # 另外生成 check.html，在地图上逐个核对
"""

import json
import math
import sys
from pathlib import Path

import yaml
from shapely.geometry import Point, mapping, shape

HERE = Path(__file__).resolve().parent
MAX_KM = 5.0    # point 落在轮廓外时，最多容许离轮廓多远。名录坐标是大致位置，误差一般在几公里内
KM_PER_DEG = 111.32


def km(geom, p: Point) -> float:
    """点到轮廓的近似距离（公里），经度按纬度缩放。南海纬度低，够用。"""
    d = geom.distance(p)
    return d * KM_PER_DEG * math.sqrt((1 + math.cos(math.radians(p.y)) ** 2) / 2)


def main() -> None:
    gaz = yaml.safe_load((HERE / "gazetteer.yaml").open(encoding="utf-8"))
    groups = {g["id"]: g for g in gaz["groups"]}
    polys = [(i, f, shape(f["geometry"])) for i, f in
             enumerate(json.load((HERE / "coastline.geojson").open(encoding="utf-8"))["features"])]

    out, errors, by_poly = [], [], {}
    print(f"{'ID':<20}{'名称':<8}{'轮廓':>5}{'距离km':>8}{'面积km²':>10}  轮廓所属群岛")
    for e in gaz["features"]:
        p = Point(e["point"])
        idx, f, geom = min(polys, key=lambda t: t[2].distance(p))
        dist = 0.0 if geom.contains(p) else km(geom, p)
        area = geom.area * KM_PER_DEG ** 2 * math.cos(math.radians(p.y))
        group_zh = groups[e["group"]]["name_zh"]
        flag = ""
        if dist > MAX_KM:
            errors.append(f"{e['id']}：{dist:.1f} km 内没有轮廓，检查 point")
            flag = "  ← 太远"
        elif f["properties"]["group"] != group_zh:
            errors.append(f"{e['id']}：名录写的 {group_zh}，轮廓属于 {f['properties']['group']}")
            flag = "  ← 群岛不符"
        print(f"{e['id']:<20}{e['name_zh']:<8}{idx:>5}{dist:>8.1f}{area:>10.1f}  {f['properties']['group']}{flag}")
        by_poly.setdefault(idx, []).append(e["id"])
        out.append({
            "type": "Feature",
            "properties": {"id": e["id"], "name_zh": e["name_zh"], "group": e["group"], "group_zh": group_zh,
                           "aliases": e.get("aliases", []), "coastline_index": idx, "kind": f["properties"]["kind"],
                           "point": e["point"], "point_km": round(dist, 2)},
            "geometry": mapping(geom),
        })

    shared = {k: v for k, v in by_poly.items() if len(v) > 1}
    if shared:
        print("\n共用一个轮廓：")
        for k, v in shared.items():
            print(f"  {k}: {', '.join(v)}")
    if errors:
        print("\n有问题，没有生成 islands.geojson：", *errors, sep="\n  ", file=sys.stderr)
        sys.exit(1)
    fc = {"type": "FeatureCollection", "features": out}
    (HERE / "islands.geojson").write_text(json.dumps(fc, ensure_ascii=False), encoding="utf-8")
    print(f"\n写出 {len(out)} 个岛礁 → geo/islands.geojson")
    if "--html" in sys.argv:
        (HERE / "check.html").write_text(CHECK_HTML.replace("__DATA__", json.dumps(fc, ensure_ascii=False)), encoding="utf-8")
        print("核对用地图 → geo/check.html（浏览器直接打开，需联网加载底图）")


# 核对用：轮廓画蓝色，名录的 point 画红点，悬停显示名字。数据直接嵌在页面里，file:// 打开也能用。
CHECK_HTML = """<!doctype html><meta charset="utf-8"><title>岛礁名录核对</title>
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css">
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<style>html,body,#m{height:100%;margin:0}</style><div id="m"></div><script>
const data = __DATA__;
const m = L.map('m').setView([12, 114], 6);
L.tileLayer('https://{s}.basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}.png', {maxZoom: 16}).addTo(m);
L.geoJSON(data, {style: {color: '#1565c0', weight: 1.5, fillOpacity: 0.25},
  onEachFeature: (f, l) => l.bindTooltip(f.properties.name_zh)}).addTo(m);
for (const f of data.features) {
  const [x, y] = f.properties.point;
  L.circleMarker([y, x], {radius: 4, color: '#c62828'}).bindTooltip(
    `${f.properties.name_zh}　#${f.properties.coastline_index}　离轮廓 ${f.properties.point_km} km`, {permanent: true, direction: 'right'}).addTo(m);
}
</script>"""


if __name__ == "__main__":
    main()

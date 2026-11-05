# 数据库使用说明

## 1. 创建数据库

```bash
# 登录 MySQL
mysql -u root -p

# 创建数据库
CREATE DATABASE gdelt_scs CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE gdelt_scs;

# 导入表结构
SOURCE /home/sanlan/projects/gdeltWork/schema.sql;
```

## 2. 归一化流程

### 2.1 岛礁归一化（已完成）
```bash
python normalize.py --start 2026-10-24 --end 2026-10-24
```
输出：
- `data/20261024/mentions.jsonl` - 对上的岛礁提及
- `data/20261024/unmatched.jsonl` - 未对上的，需补充到 `geo/gazetteer.yaml`

### 2.2 舰船归一化（新增）
```bash
# 先补充 geo/vessels.yaml 名录
python normalize_vessels.py --start 2026-10-24 --end 2026-10-24
```
输出：
- `data/20261024/vessel_mentions.jsonl` - 对上的舰船提及
- `data/20261024/unmatched_vessels.jsonl` - 未对上的，需补充到 `geo/vessels.yaml`

### 2.3 舰船名录维护

**需要做的事：**
1. 把 `unmatched_vessels.jsonl` 里的舰船加到 `geo/vessels.yaml`
2. 区分舰船和舰型/装备：
   - 舰型（阿武隈级、054A、075）→ 应该在 `entities` 里标记为 `equipment`
   - 飞机（SF-260）→ 应该标记为 `equipment`
   - 如果 LLM 误标，手动在名录里补 notes，后续可以用规则修正
3. 补充 MMSI（有 AIS 信号的舰船）

**舰型/装备识别规则建议（后续优化）：**
- 正则：`/级$|型$|class$/i` → equipment
- 数字+字母（054A、075、DDG-51）→ equipment
- 飞机型号（SF-260、歼-20）→ equipment

## 3. 导入数据到 MySQL

```bash
# 安装依赖
pip install pymysql

# 导入数据（需要先建表）
python import_to_db.py \
  --host localhost \
  --user root \
  --password 你的密码 \
  --database gdelt_scs \
  --start 2026-10-24 \
  --end 2026-10-24
```

## 4. 舰船名录初始化到数据库

**手动导入或写脚本：**

```python
# 示例：导入 vessels.yaml 到 vessels 表
import yaml
import pymysql

conn = pymysql.connect(host='localhost', user='root', password='xxx', database='gdelt_scs', charset='utf8mb4')
with conn.cursor() as cur:
    data = yaml.safe_load(open('geo/vessels.yaml', encoding='utf-8'))
    for v in data['vessels']:
        cur.execute(
            """INSERT INTO vessels (id, name_zh, vessel_type, country, mmsi, hull_number, aliases, notes)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
               ON DUPLICATE KEY UPDATE name_zh=VALUES(name_zh), aliases=VALUES(aliases)""",
            (v['id'], v['name_zh'], v['vessel_type'], v['country'], 
             v.get('mmsi'), v.get('hull_number'), 
             json.dumps(v.get('aliases', []), ensure_ascii=False),
             v.get('notes'))
        )
    conn.commit()
conn.close()
```

或者写成 `import_vessels_yaml.py` 脚本。

## 5. 常用查询

### 5.1 某天某岛礁的新闻
```sql
SELECT 
  a.date, a.title, a.url,
  im.island_id, im.name_zh, im.raw_name, im.mention
FROM island_mentions im
JOIN articles a ON im.gkg_id = a.gkg_id
WHERE im.island_id = 'ren_ai_jiao'
  AND DATE(im.date) = '2026-10-24'
ORDER BY a.date;
```

### 5.2 某艘舰船的提及记录
```sql
SELECT 
  a.date, a.title, a.url,
  vm.vessel_id, v.name_zh, vm.raw_name, vm.mention
FROM vessel_mentions vm
JOIN vessels v ON vm.vessel_id = v.id
JOIN articles a ON vm.gkg_id = a.gkg_id
WHERE v.id = 'ccg_3102'
ORDER BY a.date DESC;
```

### 5.3 某天南海新闻的舰船-岛礁共现
```sql
SELECT 
  a.date, a.title,
  im.name_zh AS island, 
  v.name_zh AS vessel,
  vm.mention AS vessel_mention
FROM articles a
JOIN island_mentions im ON a.gkg_id = im.gkg_id
JOIN vessel_mentions vm ON a.gkg_id = vm.gkg_id
JOIN vessels v ON vm.vessel_id = v.id
WHERE DATE(a.date) = '2026-10-24'
  AND a.relevance IN ('core', 'partial')
ORDER BY a.date, im.island_id;
```

### 5.4 对接 AIS：某舰船某天在某岛礁附近的轨迹
```sql
-- 假设 aisfornh.vessel_position 表结构：
-- (mmsi, timestamp, lat, lon, speed, course, ...)

SELECT 
  im.name_zh AS island,
  im.coastline_index,
  v.name_zh AS vessel,
  v.mmsi,
  vp.timestamp, vp.lat, vp.lon, vp.speed, vp.course
FROM island_mentions im
JOIN vessel_mentions vm ON im.gkg_id = vm.gkg_id
JOIN vessels v ON vm.vessel_id = v.id
JOIN aisfornh.vessel_position vp 
  ON v.mmsi = vp.mmsi 
  AND DATE(vp.timestamp) = DATE(im.date)
WHERE im.island_id = 'ren_ai_jiao'
  AND DATE(im.date) = '2026-10-24'
  AND v.mmsi IS NOT NULL
ORDER BY vp.timestamp;
```

**按岛礁轮廓外扩 12 海里查询（需要 PostGIS 或预计算边界框）：**
```sql
-- 如果用 PostGIS，可以用 ST_DWithin(geography, geography, 12 * 1852)
-- 这里简化为按坐标距离过滤（粗略）
```

## 6. 待办

- [ ] 补充 `geo/vessels.yaml` 舰船名录（从 10-24 数据的 `unmatched_vessels.jsonl` 开始）
- [ ] 写 `import_vessels_yaml.py` 把名录导入 `vessels` 表
- [ ] 跑 `normalize_vessels.py` 生成 `vessel_mentions.jsonl`
- [ ] 跑 `import_to_db.py` 导入所有数据
- [ ] 补充舰船 MMSI（查公开数据或 AIS 历史记录）
- [ ] 写 AIS 对接脚本（按日期+岛礁轮廓查 `aisfornh.vessel_position`）
- [ ] 多跑几天数据，验证名录覆盖率

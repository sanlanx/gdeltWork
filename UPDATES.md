# 更新说明

## 2024-11-08 更新

### 1. 未匹配舰船入库

**问题**：之前 `normalize_vessels.py` 对于未匹配到 `geo/vessels.yaml` 名录的舰船，只输出到 `unmatched_vessels.jsonl`，不会进入数据库。

**修改**：
- `normalize_vessels.py`：未匹配的舰船也写入 `vessel_mentions.jsonl`，`vessel_id` 为 `None`，`matched_by` 为 `unmatched`
- 数据库 `vessel_mentions` 表本来就支持 `vessel_id` 为 `NULL` 和 `matched_by='unmatched'`

**使用**：
```bash
# 重新对所有数据归一化（几秒钟）
python normalize_vessels.py --start 2026-10-18 --end 2026-11-06

# 重新导入（会先删后插，不会重复）
export MYSQL_PWD=xxx
python import_to_db.py --start 2026-10-18 --end 2026-11-06
```

现在可以查询未匹配的舰船：
```sql
SELECT vessel_raw_name, vessel_raw_name_zh, COUNT(*) as cnt
FROM vessel_mentions
WHERE vessel_id IS NULL
GROUP BY vessel_raw_name, vessel_raw_name_zh
ORDER BY cnt DESC;
```

### 2. 抽取与舰船相关的人物

**新功能**：从文章中找出与舰船在同一段落或临近位置（300字符内）的人物，建立关系。

**新增文件**：
- `extract_vessel_persons.py`：抽取脚本
- `vessel_person_relations` 表：存储关系，迁移脚本 `migrate_add_vessel_person_relations.sql`

**使用**：

1. 如果数据库已存在，先运行迁移脚本添加新表：
```bash
mysql -u root -p gdelt_scs < migrate_add_vessel_person_relations.sql
```

2. 抽取关系（依赖 `entities.jsonl`、`vessel_mentions.jsonl`、`texts.jsonl`）：
```bash
python extract_vessel_persons.py --start 2026-10-18 --end 2026-11-06
```

3. 导入数据库：
```bash
export MYSQL_PWD=xxx
python import_to_db.py --start 2026-10-18 --end 2026-11-06
```

**查询示例**：
```sql
-- 查看辽宁舰相关人物
SELECT person_name_zh, person_role, distance, vessel_mention, person_mention
FROM vessel_person_relations
WHERE vessel_id = 'liaoning'
ORDER BY distance;

-- 查看某篇文章的舰船-人物网络
SELECT vessel_raw_name_zh, person_name_zh, distance
FROM vessel_person_relations
WHERE gkg_id = '20261030000000-877';

-- 统计最常与舰船共同出现的人物
SELECT person_name_zh, COUNT(DISTINCT vessel_id) as vessel_count, COUNT(*) as mention_count
FROM vessel_person_relations
WHERE vessel_id IS NOT NULL
GROUP BY person_name_zh
ORDER BY mention_count DESC
LIMIT 20;
```

### 3. Pipeline 更新

`pipeline.py` 已更新，自动执行新步骤：
```
gdelt_scs → fetch_text → extract_entities → normalize → 
normalize_vessels → extract_vessel_persons → import_to_db
```

新运行的数据会自动包含舰船-人物关系。

### 参数调整

`extract_vessel_persons.py` 中的距离阈值：
- `MAX_DISTANCE = 300`：mention 中心点距离小于 300 字符认为相关
- 可根据实际效果调整，太小会漏掉关系，太大会引入噪音

### 重新处理已有数据

如果要对已处理的日期补上新功能：
```bash
# 1. 先运行数据库迁移（如果还没运行）
mysql -u root -p gdelt_scs < migrate_add_vessel_person_relations.sql

# 2. 舰船归一化（包含未匹配的）
python normalize_vessels.py --start 2026-10-18 --end 2026-11-06

# 3. 抽取舰船-人物关系
python extract_vessel_persons.py --start 2026-10-18 --end 2026-11-06

# 4. 重新导入
export MYSQL_PWD=xxx
python import_to_db.py --start 2026-10-18 --end 2026-11-06
```

总耗时：归一化和抽取关系几秒到几分钟，导入看数据量，按天提交很快。

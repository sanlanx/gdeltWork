-- GDELT 南海新闻实体抽取数据库
-- 字符集：utf8mb4，支持中文和各国语言
-- 和 aisfornh 库放在同一个 MySQL 实例，跨库查询写 aisfornh.vessel_position
-- 用法：mysql -u root -p < schema.sql

CREATE DATABASE IF NOT EXISTS gdelt_scs
  DEFAULT CHARACTER SET utf8mb4
  DEFAULT COLLATE utf8mb4_unicode_ci;

USE gdelt_scs;

-- ============================================================
-- 1. 文章表
-- ============================================================
CREATE TABLE articles (
  gkg_id VARCHAR(32) PRIMARY KEY COMMENT 'GDELT GKG 记录 ID',
  date DATETIME NOT NULL COMMENT '文章发布时间',
  url TEXT NOT NULL COMMENT '文章 URL',
  title TEXT NOT NULL COMMENT '文章标题',
  source VARCHAR(255) COMMENT '来源网站域名',
  source_lang VARCHAR(10) COMMENT '原文语言代码（zho/eng/kor等）',
  countries JSON COMMENT '文章涉及国家代码列表 ["CN", "US", "PH"]',
  relevance ENUM('core', 'partial', 'none') NOT NULL COMMENT '与南海的相关程度：core=核心 partial=部分 none=无关',
  scs_topic VARCHAR(50) COMMENT '南海话题分类：military/diplomacy/science/law 等',
  summary TEXT COMMENT 'LLM 生成的摘要',
  model VARCHAR(50) COMMENT '使用的模型名称（qwen3:8b等）',
  word_count INT COMMENT '文章字数',
  tone DECIMAL(5,2) COMMENT 'GDELT 情感分数',
  INDEX idx_date (date),
  INDEX idx_relevance (relevance),
  INDEX idx_topic (scs_topic)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='文章基础信息';


-- ============================================================
-- 2. 原始实体表（归一化前）
-- ============================================================
CREATE TABLE entities (
  id BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '自增主键',
  gkg_id VARCHAR(32) NOT NULL COMMENT '所属文章 ID',
  entity_type ENUM('maritime_feature', 'vessel', 'person', 'location', 'military_unit', 'equipment', 'government', 'document', 'operation') NOT NULL COMMENT '实体类型：岛礁/舰船/人物/地点/军事单位/装备/政府机构/文件/行动（演习、巡航等）',
  name VARCHAR(255) COMMENT '原文名称',
  name_zh VARCHAR(255) COMMENT 'LLM 翻译的中文名',
  countries JSON COMMENT '实体关联国家 ["CN", "US"]',
  mention TEXT COMMENT '原文提及片段',
  role TEXT COMMENT 'LLM 总结的角色/作用',
  FOREIGN KEY (gkg_id) REFERENCES articles(gkg_id) ON DELETE CASCADE,
  INDEX idx_gkg (gkg_id),
  INDEX idx_type (entity_type),
  INDEX idx_name (name(50))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='LLM 抽取的原始实体（未归一化）';


-- ============================================================
-- 3. 岛礁提及表（归一化后）
-- ============================================================
CREATE TABLE island_mentions (
  id BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '自增主键',
  gkg_id VARCHAR(32) NOT NULL COMMENT '所属文章 ID',
  date DATETIME NOT NULL COMMENT '文章发布时间（冗余，便于按时间查询）',
  island_id VARCHAR(50) NOT NULL COMMENT '标准岛礁 ID（ren_ai_jiao/nansha等）',
  level ENUM('feature', 'group') NOT NULL COMMENT '级别：feature=单个岛礁 group=群岛',
  name_zh VARCHAR(100) NOT NULL COMMENT '标准中文名（仁爱礁/南沙群岛）',
  island_group VARCHAR(20) NOT NULL COMMENT '所属群岛（nansha/xisha/zhongsha/dongsha）',
  coastline_index INT COMMENT 'coastline.geojson 中的轮廓序号（群岛为 NULL）',
  point_lon DECIMAL(10, 6) COMMENT '代表点经度',
  point_lat DECIMAL(10, 6) COMMENT '代表点纬度',
  raw_name VARCHAR(255) COMMENT '原文名称',
  raw_name_zh VARCHAR(255) COMMENT 'LLM 翻译的中文名',
  matched_by ENUM('name', 'name_zh') NOT NULL COMMENT '匹配方式：用原文名对上/用中文名对上',
  countries JSON COMMENT '实体关联国家',
  mention TEXT COMMENT '原文提及片段',
  role TEXT COMMENT '在文中的角色',
  FOREIGN KEY (gkg_id) REFERENCES articles(gkg_id) ON DELETE CASCADE,
  INDEX idx_date (date),
  INDEX idx_island (island_id),
  INDEX idx_group (island_group),
  INDEX idx_gkg (gkg_id),
  INDEX idx_coastline (coastline_index)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='岛礁提及记录（对到标准名录）';


-- ============================================================
-- 4. 舰船名录表
-- ============================================================
CREATE TABLE vessels (
  id VARCHAR(50) PRIMARY KEY COMMENT '舰船 ID（liaoning/ccg_3102 等）',
  name_zh VARCHAR(255) NOT NULL COMMENT '标准中文名',
  vessel_type ENUM('aircraft_carrier', 'destroyer', 'frigate', 'corvette', 'submarine', 'amphibious', 'coast_guard', 'supply', 'research', 'other') NOT NULL COMMENT '舰船类型：航母/驱逐舰/护卫舰/轻护舰/潜艇/两栖舰/海警船/补给舰/科考船/其他',
  country CHAR(2) NOT NULL COMMENT '所属国家（CN/US/PH/VN 等）',
  mmsi VARCHAR(20) COMMENT 'AIS MMSI 编号（有则填）',
  hull_number VARCHAR(50) COMMENT '舷号（如 16/054A 等）',
  aliases JSON NOT NULL COMMENT '别名列表 JSON（包含中英文、繁简体）',
  notes TEXT COMMENT '备注',
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  UNIQUE KEY idx_mmsi (mmsi),
  INDEX idx_country (country),
  INDEX idx_type (vessel_type)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='舰船标准名录';


-- ============================================================
-- 5. 舰船提及表（归一化后）
-- ============================================================
CREATE TABLE vessel_mentions (
  id BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '自增主键',
  gkg_id VARCHAR(32) NOT NULL COMMENT '所属文章 ID',
  date DATETIME NOT NULL COMMENT '文章发布时间',
  vessel_id VARCHAR(50) COMMENT '标准舰船 ID（未对上则为 NULL）',
  raw_name VARCHAR(255) COMMENT '原文名称',
  raw_name_zh VARCHAR(255) COMMENT 'LLM 翻译的中文名',
  matched_by ENUM('name', 'name_zh', 'unmatched') NOT NULL COMMENT '匹配方式：原文/中文名/未对上',
  countries JSON COMMENT '实体关联国家',
  mention TEXT COMMENT '原文提及片段',
  role TEXT COMMENT '在文中的角色',
  FOREIGN KEY (gkg_id) REFERENCES articles(gkg_id) ON DELETE CASCADE,
  FOREIGN KEY (vessel_id) REFERENCES vessels(id) ON DELETE SET NULL,
  INDEX idx_date (date),
  INDEX idx_vessel (vessel_id),
  INDEX idx_gkg (gkg_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='舰船提及记录（对到标准名录）';


-- ============================================================
-- 6. 其他类型实体提及表（人物、装备等）
-- ============================================================
CREATE TABLE other_mentions (
  id BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '自增主键',
  gkg_id VARCHAR(32) NOT NULL COMMENT '所属文章 ID',
  date DATETIME NOT NULL COMMENT '文章发布时间',
  entity_type ENUM('person', 'location', 'military_unit', 'equipment', 'government', 'document', 'operation') NOT NULL COMMENT '实体类型',
  name VARCHAR(255) COMMENT '原文名称',
  name_zh VARCHAR(255) COMMENT '中文名',
  countries JSON COMMENT '关联国家',
  mention TEXT COMMENT '原文提及片段',
  role TEXT COMMENT '角色',
  FOREIGN KEY (gkg_id) REFERENCES articles(gkg_id) ON DELETE CASCADE,
  INDEX idx_date (date),
  INDEX idx_type (entity_type),
  INDEX idx_gkg (gkg_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='其他类型实体提及（人物、装备等）';


-- ============================================================
-- 7. 舰船-人物关系表
-- ============================================================
CREATE TABLE vessel_person_relations (
  id BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '自增主键',
  gkg_id VARCHAR(32) NOT NULL COMMENT '所属文章 ID',
  vessel_id VARCHAR(50) COMMENT '舰船 ID（未匹配则为 NULL）',
  vessel_raw_name VARCHAR(255) COMMENT '舰船原文名',
  vessel_raw_name_zh VARCHAR(255) COMMENT '舰船中文名',
  vessel_matched BOOLEAN NOT NULL COMMENT '舰船是否已对上名录',
  person_name VARCHAR(255) COMMENT '人物原文名',
  person_name_zh VARCHAR(255) COMMENT '人物中文名',
  person_role TEXT COMMENT '人物在文中的角色',
  person_countries JSON COMMENT '人物关联国家',
  distance INT NOT NULL COMMENT 'mention 之间的字符距离',
  vessel_mention TEXT COMMENT '舰船提及片段',
  person_mention TEXT COMMENT '人物提及片段',
  FOREIGN KEY (gkg_id) REFERENCES articles(gkg_id) ON DELETE CASCADE,
  FOREIGN KEY (vessel_id) REFERENCES vessels(id) ON DELETE SET NULL,
  INDEX idx_gkg (gkg_id),
  INDEX idx_vessel (vessel_id),
  INDEX idx_distance (distance)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='舰船-人物关系（基于 mention 距离）';

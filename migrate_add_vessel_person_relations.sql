-- 迁移脚本：添加 vessel_person_relations 表
-- 用法：mysql -u root -p gdelt_scs < migrate_add_vessel_person_relations.sql

USE gdelt_scs;

-- 创建舰船-人物关系表
CREATE TABLE IF NOT EXISTS vessel_person_relations (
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

SELECT '迁移完成：vessel_person_relations 表已创建' AS status;

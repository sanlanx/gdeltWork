# GDELT 南海新闻

从 GDELT 2.0 按天下载全球新闻，只留下中美菲越四国与南海及其岛礁有关的文章和事件。和 AIS 地图服务互不依赖，可以单独运行。

## 文件结构

```text
gdeltWork/
├── gdelt_scs.py              第一步：下载 GDELT 文章表和事件表，过滤出南海相关的，写 articles/events/summary
├── fetch_text.py             第二步：抓选中文章的原网页，抽正文，写 texts.jsonl
├── extract_entities.py       第三步：用本地 LLM（Ollama）从正文抽实体，写 entities.jsonl
├── normalize.py              第四步：岛礁、群岛实体对到 geo/gazetteer.yaml 的标准 ID，写 mentions/unmatched
├── normalize_vessels.py      舰船实体对到 geo/vessels.yaml 的标准 ID，写 vessel_mentions/unmatched_vessels
├── import_to_db.py           把 data/ 下的 JSONL 导入 MySQL
├── pipeline.py               按天串起上面所有步骤，从下载到入库，可选删 raw
├── schema.sql                MySQL 表结构：articles、entities、island_mentions、vessels、vessel_mentions、other_mentions
├── regions.py                南海诸岛四个群岛的范围框，从 aisfornh 复制，改动要两边同步
├── requirements.txt          Python 依赖
├── README.md                 本文件：采集、过滤、抽取、归一流程
├── README_database.md        建库、导入、舰船名录维护和常用 SQL 查询
├── 1.md                      端侧实体抽取方案（零样本模型 → 蒸馏小模型）的设计笔记
├── data/<YYYYMMDD>/          每天的输出，见下文"输出"
├── geo/
│   ├── gazetteer.yaml        岛礁名录：标准 ID、中文名、各语言别名、所属群岛、大致坐标
│   ├── coastline.geojson     296 个岛礁轮廓，从 aisfornh 复制
│   ├── build_islands.py      按名录坐标给轮廓配名字，生成 islands.geojson（--html 另出 check.html）
│   ├── islands.geojson       build_islands.py 生成：名录条目 + 对应轮廓
│   ├── vessels.yaml          舰船名录：标准 ID、类型、国家、别名、舷号、MMSI
│   └── check.html            名录核对地图，不入 git
├── eval/
│   ├── 20261024.jsonl        2026-10-24 的 65 篇人工标注（相关程度 + 实体）
│   ├── score.py              给 entities.jsonl 打分：相关程度准确率、实体精确率/召回率
│   └── runs/20261024/        各模型、各版 prompt 的抽取结果，用来对比
└── raw/<YYYYMMDD>/           GDELT 原始压缩包和网页缓存，一天约 800 MB，不入 git，可随时删
```

## 运行

### 一条龙：pipeline.py

[pipeline.py](pipeline.py) 按天依次跑下载、抓正文、抽实体、岛礁和舰船归一、入库，一天做完再做下一天。改开头的 `START_DATE`、`END_DATE` 后运行：

```bash
~/.local/ollama/bin/ollama serve &   # 先启动本地模型
export MYSQL_PWD=xxx
nohup python pipeline.py > pipeline.log 2>&1 &
```

- 日期区间和已做过的日子重叠不用特殊处理：summary.json 无缺批的跳过下载，texts.jsonl 已有的跳过抓正文，抽实体只抽没抽过的文章，入库按 gkg_id 先删后插。
- 某步失败会整体停下，修好后重跑同一条命令，做完的步骤会跳过。
- `DELETE_RAW = True` 时，一天全部入库后删掉 `raw/<日期>/`。有缺批的那天保留 raw，过几天重跑会补下缺的批。删掉 raw 后就不能再用新的关键词重新过滤这一天了，要重新下载。

### 分步运行

日期区间写在 [gdelt_scs.py](gdelt_scs.py) 开头，改这两行就行：

```python
START_DATE = "2026-01-01"
END_DATE = "2026-01-02"
```

区间是闭区间，两头都包含，上面的例子会拉 1 月 1 日和 1 月 2 日两天。日期按 UTC 算，可以写成 `2026-01-01`、`2026/1/1` 或 `20260101`。改完直接运行：

```bash
pip install -r requirements.txt
python gdelt_scs.py
```

不想改文件时，也可以在命令行临时指定，会覆盖文件里的设置：

```bash
python gdelt_scs.py --start 2026-01-01 --end 2026-01-02
python gdelt_scs.py --start 2026-01-01 --end 2026-01-01   # 只拉一天
python gdelt_scs.py --workers 4                            # 并发下载数，默认 8
```

开始日期晚于结束日期，或者结束日期还没到，脚本会直接报错退出。结束日期是今天（UTC）时，只能拿到已经发布的批次，没发布的会记进当天的 `missing_slices`。

依赖见 [requirements.txt](requirements.txt)。每天第一次跑要下载约 800 MB，之后用本地缓存，重跑一天约 40 秒（主要花在解压和逐行解析上）。区间里的日期按顺序一天一天处理，每天写一个输出目录，所以中途停掉的话，已经处理完的那些天不受影响。

## 数据来源

GDELT 每 15 分钟发布一批文件，一天 96 批。每批有英文和翻译两套，翻译那套是非英文媒体机翻成英文。脚本下载其中两张表：

| 表 | 文件 | 一行是什么 |
|---|---|---|
| GKG 文章表 | `*.gkg.csv.zip`、`*.translation.gkg.csv.zip` | 一篇文章：地点、人名、机构、主题、语气、标题 |
| 事件表 | `*.export.CSV.zip`、`*.translation.export.CSV.zip` | 一个事件：双方是谁、做了什么（CAMEO 编码）、地点、来源 URL |

mentions 表只记录事件被哪些文章再次提到，用不上，不下载。

翻译那套很重要。2026-10-24 留下的 77 篇文章里，66 篇来自翻译那套，其中中文 38 篇、越南文 24 篇。

## 过滤规则

文章要同时满足两条：

1. **涉及四国**：GKG 地点里有中国、美国、菲律宾、越南至少一国。
2. **与南海有关**，满足任一条：
   - 标题里出现南海或岛礁关键词，如"仁爱礁"、"Scarborough Shoal"、"Biển Đông"、"남중국해"（`kw:`）。
   - 地名、机构名里出现岛礁关键词，或地点坐标落在南海诸岛范围框内，范围框来自 [regions.py](regions.py)（从 aisfornh 的 hifleet/regions.py 复制，改动时要两边同步）（`loc:`）。
   - GDELT 把地点标成"South China Sea"，并且文章带安全类或政治类主题（`loc:south_china_sea`）。

事件的保留条件：来源文章已经选中，或者事件地点在南海、参与方有四国之一。

关键词、主题列表和排除站点都写在 [gdelt_scs.py](gdelt_scs.py) 开头的常量里，调规则改那里就行。

### 为什么"地点是南海"还要加主题条件

GDELT 的地点是自动识别的，只要文章顺带提到一句南海，就会被标成南海地点。2026-10-24 那天有 169 篇文章被标成南海，其中大半是台风预报、海洋经济博览会、海南本地新闻。所以要求文章还带下面两类主题之一：

- **安全类**：主权、领土、海军、海警、渔民、封锁、军舰、航母、潜艇等。
- **政治类**：外交谈判、结盟、制裁、国际法、条约、国家安全、元首和部长、选举、立法、抗议、政党等。

有些主题几乎每篇都带，不算在内：`MARITIME`、`MARITIME_INCIDENT`、`MILITARY`、`ARMEDCONFLICT`、`GENERAL_GOVERNMENT`、`LEADER`。

海南日报的南海网（hinews.cn）几乎每篇都被标成南海地点，所以这个站只认标题关键词和岛礁地名。

### 中文"南海"的歧义

"南海"单独出现时，排除"南海网"、佛山"南海区"、"南海路"、日本"南海海槽"（南海トラフ）、"南海电铁"，以及"台南海佃路"这类连读。"南沙""东沙"只认"南沙群岛"这样的全称，因为单写多半是广州南沙区、东沙街道。

## 输出

```text
data/<YYYYMMDD>/              一天约 500 KB
├── articles.jsonl            gdelt_scs.py：文章，一行一个 JSON，按 URL 去重
├── events.jsonl              gdelt_scs.py：事件，一行一个 JSON
├── summary.json              gdelt_scs.py：当天统计
├── texts.jsonl               fetch_text.py：文章正文
├── entities.jsonl            extract_entities.py：抽出的实体
├── mentions.jsonl            normalize.py：对上名录的岛礁、群岛提及
├── unmatched.jsonl           normalize.py：没对上的岛礁
├── vessel_mentions.jsonl     normalize_vessels.py：对上名录的舰船提及
└── unmatched_vessels.jsonl   normalize_vessels.py：没对上的舰船
```

选 JSONL 是因为规则还在调整，不想先定死表结构。按天分目录方便重跑某一天。以后要进 MySQL 可以按行直接导入。

### articles.jsonl

| 字段 | 说明 |
|---|---|
| `gkg_id` | GDELT 文章记录 ID |
| `date` | GDELT 收录时间（UTC） |
| `reasons` | 命中原因，如 `["kw:仁爱礁", "loc:spratly", "loc:south_china_sea"]` |
| `url`、`source`、`title` | 原文链接、站点、标题（原文语言） |
| `translated`、`source_lang` | 是否来自翻译那套，原文语言代码（`zho`、`vie`、`kor`…） |
| `countries` | 文章地点涉及的四国，ISO 两位码 |
| `security_themes`、`political_themes` | 命中的安全类、政治类主题 |
| `tone` | 语气，负数偏负面 |
| `word_count` | 字数 |
| `themes` | 全部 GKG 主题 |
| `locations` | 地点列表：类型、名称、FIPS 国家码、经纬度、FeatureID |
| `persons`、`organizations` | 人名、机构名（英文，翻译那套是机翻的） |
| `image` | 文章配图 |

### events.jsonl

| 字段 | 说明 |
|---|---|
| `event_id`、`date`、`date_added` | 事件 ID、事件日期、GDELT 收录时间（UTC） |
| `reasons` | `article` 表示来源文章已选中，`loc:...` 表示事件地点在南海 |
| `actor1`、`actor2` | 双方的 CAMEO 代码、名称、国家 |
| `four_countries` | 双方中属于四国的，ISO 两位码 |
| `event_code`、`event_root_code` | CAMEO 事件码和根码，如 `042` 是访问、`17` 是强迫 |
| `quad_class` | 1 口头合作、2 实质合作、3 口头冲突、4 实质冲突 |
| `goldstein` | Goldstein 分值，-10（最冲突）到 +10（最合作） |
| `num_mentions`、`avg_tone` | 提及次数、平均语气 |
| `geo` | 事件地点 |
| `url`、`translated` | 来源文章、是否来自翻译那套 |

### summary.json

记录当天文章数和事件数，以及按语言、国家、来源站点、命中原因、冲突合作四类的分布。`missing_slices` 列出 GDELT 没发布或下载失败的批次，正常是空列表。

## 正文与实体抽取

GKG 的人名、机构是按整篇文章给的，跟南海话题对不上；翻译那套还是机翻英文，像 `Peasants Red Army`、`Convention Conjugate International On Law` 这样的名字很多。所以另外抓原文正文，用本地 LLM 只抽和"南海 + 中美菲越 + 政治军事"有关的实体。

```bash
python fetch_text.py --proxy http://127.0.0.1:7897   # 抓正文，境外站点直连不通时走代理
~/.local/ollama/bin/ollama serve &                           # 启动本地模型服务
python extract_entities.py                             # 抽实体，默认 qwen3:8b
python extract_entities.py --force                     # 改了 prompt 后全部重抽
python extract_entities.py --model qwen3:14b --out entities.qwen3-14b.jsonl   # 对比实验，不覆盖 entities.jsonl
```

中断后直接重跑同一条命令即可，已写入的文章会跳过。

日期参数和 `gdelt_scs.py` 一样，默认取它开头的 `START_DATE`、`END_DATE`。

### 抓正文

[fetch_text.py](fetch_text.py) 请求原网页，用 trafilatura 抽正文，保留原文语言。原网页缓存在 `raw/<YYYYMMDD>/html/`，失败的不缓存，重跑会再试。2026-10-24 的 77 篇里抽到 67 篇；大纪元、新唐人走代理也报 SSL 错误，eurasiareview 返回 403，百家号是动态页面抽不出正文。

### 抽实体

[extract_entities.py](extract_entities.py) 把标题、正文（前 8000 字）和代码按关键词摘出的南海片段一起交给模型，要求输出 JSON：

- `scs_topic`：讲到南海的那部分内容属于哪类：军事、执法、外交、政治，或者天气、科研、商业、历史虚构、部队学习、同名、没提到
- `relevance`：`core` 主题就是南海，`partial` 主题是别的但有专门讲南海的段落（如联合声明里的南海段落），`none` 不相关或只是同名。`scs_topic` 不属于军事、执法、外交、政治这四类的，代码直接改成 `none`

为什么分两步：只让模型判 `relevance` 时，8B 模型常把海铃计划（海洋科研）、厄尔尼诺（天气）判成相关，尽管它自己写的 `summary` 都说"不涉及军事外交"。先归类再按规则定，比在 prompt 里列排除项稳。

关键词片段用的是 `gdelt_scs.py` 里的 `SCS_KEYWORD_RE`。越南联合声明这类长文，南海只占中间一段，不摘出来的话模型 15 篇里有 13 篇判成不相关。
- `entities`：每个实体有原文写法、中文名、类型、所属国家、原文片段、作用说明

实体类型有 9 种：人物、政府机构、军队/海警/执法单位、舰船、岛礁、其他地点、武器装备、演习行动、条约文件，定义在脚本开头的 `ENTITY_TYPES`，调标签体系改那里。

防幻觉：模型给的每个原文片段都要在正文里逐字找到（忽略空白、引号、全半角差异）。片段对不上但实体名在正文里的，保留并标 `grounded: "name"`；都找不到的放进 `dropped`，不进结果。国家名和"南海"本身不算实体，在代码里滤掉。

`partial` 文章只留南海段落里的实体：命中南海关键词的段落及前后各 `PARA_ADJ`（默认 1）段。prompt 里也这样要求，但 8B 模型仍常把全文实体抽出来，如对台军售的整张武器清单。被过滤的放进 `off_topic`。代价是名字离南海段落太远的人会漏，如马来西亚防长 Khaled Nordin。抽实体时额外认马来文、俄文的南海和"东沙岛"（`EXTRA_SCS_RE`），选文章用的 `gdelt_scs.py` 不变。

模型跑在本机 RTX 4060（8GB）上。Ollama 装在 `~/.local/ollama`，没有用 sudo。上下文窗口设 10k，8B 模型 37 层能放 35 层进显存；设成 16k 时只能放 30 层，慢一倍。

### entities.jsonl

| 字段 | 说明 |
|---|---|
| `gkg_id`、`url`、`title`、`source_lang` | 同 articles.jsonl |
| `scs_topic` | 讲到南海的内容属于哪类，取值见脚本里的 `SCS_TOPICS` |
| `relevance`、`relevant` | 相关程度；`relevant` 是 `core` 或 `partial` |
| `summary` | 一句中文概括与南海有关的内容，不相关时写原因 |
| `entities` | 实体列表：`name`、`name_zh`、`type`、`countries`、`mention`、`role`、`grounded` |
| `dropped` | 原文里找不到的实体，留着查模型幻觉 |
| `off_topic` | `partial` 文章里不在南海段落的实体，不进 `entities` |
| `dup_of` | 正文和另一篇完全相同时，直接复用那篇的结果 |
| `model`、`seconds`、`prompt_tokens`、`output_tokens`、`truncated` | 模型、耗时、token 数、正文是否被截断 |

### 评估

`eval/20261024.jsonl` 是 2026-10-24 的 65 篇人工标注（相关程度 + 实体）。打分：

```bash
python eval/score.py --pred data/20261024/entities.jsonl -v   # -v 逐篇列出多抽、漏抽、类型错
```

`eval/runs/20261024/` 留着各次对比的输出。v4 是初版 prompt，v5 加了段落过滤、泛称和舰型规则：

| | 8b v4 | 14b v4 | 8b v5 | 14b v5 |
|---|---|---|---|---|
| 三档准确率 | 73.8% | 76.9% | 76.9% | 84.6% |
| 实体精确率 | 58.5% | 80.2% | 73.2% | 92.3% |
| 实体召回率 | 88.2% | 82.7% | 89.8% | 75.6% |
| 实体 F1 | 0.704 | 0.814 | 0.806 | 0.831 |
| 命中实体类型正确 | 89.4% | 89.3% | 98.0% | 94.7% |
| 每篇耗时 | 23 秒 | 63 秒 | 22.5 秒 | 62 秒 |

默认用 8b v5。14b v5 更干净，但漏了南沙群岛、黄岩岛、南部战区这类明确的专名，还把歼-15、运油-20 标成舰船，而且慢将近 3 倍。实体后面要和 AIS 联动，多抽的可以下游再筛，漏抽的补不回来。

## 岛礁名录

新闻里的岛礁要和 AIS 地图上的岛礁轮廓对上，后面才能查"某礁出事那天附近有哪些船"。

- `geo/coastline.geojson`：296 个岛礁轮廓，2026-11-04 从 aisfornh 复制（aisfornh 提交 070fa6f）。两边各用各的，aisfornh 重新生成轮廓后不会自动同步过来，需要时手动复制再跑一遍下面的脚本。
- `geo/gazetteer.yaml`：名录，每个岛礁写标准 ID、中文名、各语言别名、所属群岛和一个大致坐标。另有四个群岛条目，范围用 `regions.py` 的框。
- `geo/islands.geojson`：`build_islands.py` 生成，每个名录条目带上它的轮廓。

```bash
python geo/build_islands.py          # 生成 islands.geojson，打印每个岛礁对到哪个轮廓
python geo/build_islands.py --html   # 另外生成 geo/check.html，在地图上核对（不入 git）
```

名录里不写轮廓编号，只写坐标，脚本取包含这个坐标的轮廓，没有就取 5 公里内最近的。这样 coastline.geojson 换了版本、编号变了也不会对错。坐标离轮廓超过 5 公里，或者轮廓所属群岛和名录写的不一样，脚本报错，不生成文件。

几个岛礁落在同一个轮廓上是正常的，比如太平岛和敦谦沙洲都在郑和群礁上。礼乐滩的轮廓约 9500 km²，是整片滩。

目前有 38 个岛礁，是新闻里常出现的那些。坐标是凭记忆给的大致位置，自动对上轮廓后还要在 check.html 上逐个看一遍。

### 实体归一

```bash
python normalize.py                  # 先跑 extract_entities.py 和 geo/build_islands.py
```

把 entities.jsonl 里 maritime_feature 和 location 类型的实体按名录别名对到标准 ID。比较前统一全半角、繁转简（OpenCC）、小写，去掉空格标点。先用原文 name 查，对不上再用 name_zh，因为 name_zh 是模型翻的，会译错（파라셀 군도 → 中业群岛）。两个字段对到不同条目时按 name，并在输出里提示。

输出到 `data/<YYYYMMDD>/`：

- `mentions.jsonl`：一行一次提及。字段：date、gkg_id、url、title、relevance、scs_topic（文章的），id、level（feature 岛礁 / group 群岛）、name_zh、group、coastline_index（group 为 null）、point（名录的），raw_name、raw_name_zh、raw_type、matched_by、countries、mention、role（实体原样）。
- `unmatched.jsonl`：对不上的 maritime_feature，看完补到 gazetteer.yaml 的 aliases 里。location 对不上是常态（苏禄海、苏比克湾），不列。

2026-10-24 的结果：18 个 maritime_feature 对上 16 个，落在 8 个岛礁/群岛上。韩文那篇的两个错译都按原文纠正了。没对上的两个都不在南海诸岛：巴坦群岛在吕宋海峡，夜莺岛（白龙尾岛）在北部湾。

## 已知误报

GDELT 的地点和主题都是机器标注的，每天仍会混进一些误报，抽查 `reasons` 能看出原因：

- 标题里的同名词，如"南海新都会停车场"。
- 被标成南海地点、又带政治类主题的国内政治报道，如长征纪念、党建文章。
- 越南气象新闻里的"Biển Đông"（越南对南海的叫法）。

要进一步减少误报，可以加站点黑名单，或者抓正文再判断。正文要另外请求原网页，目前没做。

## 为什么没用 gdelt（gdeltPyR）包

`gdelt` 包（`gd2 = gdelt.gdelt(version=2); gd2.Search(...)`）在这里试过，用的是 2026-10-24 同一天的数据：

- **不加 `coverage=True` 只拉一批**。`gd2.Search(['2026 Oct 24'], table='gkg')` 只返回 23:45 那一批，577 行，不是一整天。拉整天必须加 `coverage=True`。
- **会静默丢批次**。这个包的下载超时写死为 5 秒，超时的批次只发一个警告就跳过。实测英文 GKG 少了 1 批（62744 行，完整是 63438 行），翻译 GKG 少了 23 批（110609 行，完整是 143861 行）。
- **整天的数据都读进 pandas**。只读英文 GKG，DataFrame 就有 915 MB，加上翻译那套进程峰值到 2.4 GB。这里是每读一批就过滤，内存只留命中的几十条。
- **没有本地缓存**。每次调规则重跑都要重新下载 800 MB。
- 另外还要装 pandas，这个项目原本不用。

所以这里直接按 GDELT 的文件地址下载。下载失败会重试 3 次，结果记在 `missing_slices` 里。原始压缩包缓存在本地。如果只想快速看一下字段，用 `gdelt` 包加 `coverage=True` 也可以。

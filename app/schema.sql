-- ============================================================
-- 喂养本 · SQLite 结构定义
-- 约定：
--   * 所有时间字段存 ISO 8601 UTC 字符串（形如 2026-12-21T04:00:00Z），展示时转 Asia/Shanghai
--   * 记录人一律以姓名文本存（record_by / checked_by），与 caregivers.name 对应，不设外键
--   * 删除为硬删除；刚保存的撤销由前端延迟调用删除接口完成
-- ============================================================

PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

-- ------------------------------------------------------------
-- 全局配置（键值对）
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS settings (
    key     TEXT PRIMARY KEY,             -- 配置键：passcode_hash / seed_imported
    value   TEXT NOT NULL                 -- 配置值（口令只存哈希，不明文落盘）
);

-- ------------------------------------------------------------
-- 记录人名单（家庭共用，无账号）
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS caregivers (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT    NOT NULL UNIQUE, -- 记录人姓名，如 爸爸 / 妈妈 / 奶奶
    sort        INTEGER NOT NULL DEFAULT 0, -- 展示顺序，越小越靠前
    created_at  TEXT    NOT NULL         -- 创建时间（UTC）
);

-- ------------------------------------------------------------
-- 清单（待产物资 / 产后爸爸必做 / 自定义）
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS lists (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT    NOT NULL,        -- 清单名称
    kind        TEXT    NOT NULL DEFAULT 'todo', -- 清单类型：supply=物资清单（条目带分组/品牌/数量/单价），todo=待办清单（只有名称+备注）
    sort        INTEGER NOT NULL DEFAULT 0, -- 展示顺序（updated_at 相同时的兜底顺序）
    is_seed     INTEGER NOT NULL DEFAULT 0, -- 是否种子清单：1=种子导入，0=用户新建
    created_at  TEXT    NOT NULL,        -- 创建时间（UTC）
    updated_at  TEXT    NOT NULL DEFAULT '' -- 最近编辑时间（UTC）：清单按它倒序展示，下次进来默认打开最近编辑的那份
);

-- ------------------------------------------------------------
-- 清单条目
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS list_items (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    list_id     INTEGER NOT NULL REFERENCES lists(id) ON DELETE CASCADE, -- 所属清单
    category    TEXT    NOT NULL DEFAULT '', -- 分组：产房 / 待产包 / 孕妈 / 小宝宝 / 家里；空 = 不分组
    title       TEXT    NOT NULL,        -- 条目名称
    brand       TEXT    NOT NULL DEFAULT '', -- 品牌型号（可空）
    qty         REAL,                    -- 数量（可空；NULL = 未填数量）
    unit        TEXT    NOT NULL DEFAULT '', -- 数量单位，如 包 / 套 / 个
    price_cents INTEGER,                 -- 单价（分，可空）；小计 = 单价 × 数量，不落库
    note        TEXT    NOT NULL DEFAULT '', -- 备注（可空）
    checked_at  TEXT,                    -- 勾选时间（UTC）；NULL = 未勾选
    checked_by  TEXT    NOT NULL DEFAULT '', -- 勾选人姓名（未勾选为空）
    sort        INTEGER NOT NULL DEFAULT 0, -- 同一清单内排序
    created_at  TEXT    NOT NULL         -- 创建时间（UTC）
);
CREATE INDEX IF NOT EXISTS idx_list_items_list ON list_items(list_id, sort, id);

-- ------------------------------------------------------------
-- 宝宝档案（单行，id 固定为 1；M2 使用）
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS baby_profile (
    id          INTEGER PRIMARY KEY CHECK (id = 1),
    birth_date  TEXT,                    -- 出生日期 YYYY-MM-DD；NULL = 未设置 / 未出生
    name        TEXT,                    -- 宝宝名字；NULL = 未设置（问候语用「小宝宝」）
    created_at  TEXT    NOT NULL,        -- 创建时间（UTC）
    updated_at  TEXT    NOT NULL         -- 更新时间（UTC）
);

-- ------------------------------------------------------------
-- 喂奶记录（M2）
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS feed_logs (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    time             TEXT    NOT NULL,   -- 喂奶时间（UTC ISO 8601）
    feed_mode        TEXT    NOT NULL DEFAULT 'bottle', -- bottle=瓶喂 / nursing=亲喂（预留）
    type             TEXT    NOT NULL,   -- breast_milk=母乳 / formula=奶粉
    amount_ml        INTEGER NOT NULL DEFAULT 0, -- 奶量（ml）
    nursing_side     TEXT    NOT NULL DEFAULT '', -- 亲喂左右侧（预留）
    nursing_minutes  INTEGER NOT NULL DEFAULT 0,  -- 亲喂时长分钟（预留）
    milk_product_id  INTEGER,            -- 本次奶粉扣减的奶粉商品（milk_products.id）；母乳或无商品为空
    note             TEXT    NOT NULL DEFAULT '', -- 备注
    record_by        TEXT    NOT NULL,   -- 记录人姓名
    created_at       TEXT    NOT NULL,   -- 创建时间（UTC）
    updated_at       TEXT    NOT NULL    -- 更新时间（UTC）
);
CREATE INDEX IF NOT EXISTS idx_feed_logs_time ON feed_logs(time);

-- ------------------------------------------------------------
-- 睡眠记录（M2；end_at 为 NULL 表示正在睡）
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS sleep_sessions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    start_at    TEXT    NOT NULL,        -- 开始时间（UTC）
    end_at      TEXT,                    -- 结束时间（UTC）；NULL = 进行中
    note        TEXT    NOT NULL DEFAULT '', -- 备注
    record_by   TEXT    NOT NULL,        -- 记录人姓名
    created_at  TEXT    NOT NULL,        -- 创建时间（UTC）
    updated_at  TEXT    NOT NULL         -- 更新时间（UTC）
);
CREATE INDEX IF NOT EXISTS idx_sleep_sessions_start ON sleep_sessions(start_at);

-- ------------------------------------------------------------
-- 尿布记录（2027-01-01 改版：原「排泄记录」清空重建为新尿布模型）
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS diaper_logs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    time         TEXT    NOT NULL,       -- 换下时间（UTC）
    status       TEXT    NOT NULL,       -- 排泄与状态：wet=小便·湿 / dirty=大便·脏 / mixed=小便+大便·混合
    color        TEXT    NOT NULL DEFAULT '', -- 颜色：湿 → 尿色（normal/yellow/red/tea/milky）；脏或混合 → 便色（golden/yellow_green/brown_yellow/brown/brown_green/dark_green/black/dark_red/gray_white/green）
    consistency  TEXT    NOT NULL DEFAULT '', -- 大便性状（仅脏 / 混合）：watery/egg_soup/thick/soft_strip/hard/pellet/tarry/soft；湿为空
    contents     TEXT    NOT NULL DEFAULT '', -- 大便内容物（仅脏 / 混合，多选逗号分隔）：curd/bubble/mucus/blood/sour；湿为空
    used_diaper  INTEGER NOT NULL DEFAULT 1,  -- 是否使用尿布：1=使用了（自动扣 1 片）/ 0=未使用（不扣）
    sku_id       INTEGER,                -- 本次扣减的纸尿裤商品（diaper_skus.id）；未使用为空
    events       TEXT    NOT NULL DEFAULT '', -- 事件（仅使用了，多选逗号分隔）：leak_piss=漏尿 / leak_poop=漏便
    note         TEXT    NOT NULL DEFAULT '', -- 备注
    record_by    TEXT    NOT NULL,       -- 记录人姓名
    created_at   TEXT    NOT NULL,       -- 创建时间（UTC）
    updated_at   TEXT    NOT NULL        -- 更新时间（UTC）
);
CREATE INDEX IF NOT EXISTS idx_diaper_logs_time ON diaper_logs(time);

-- ------------------------------------------------------------
-- 纸尿裤资产（第一版单商品、单一总库存；不区分日用 / 夜用）
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS diaper_skus (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    name               TEXT    NOT NULL DEFAULT '纸尿裤', -- 商品名（品牌 / 型号，可改）
    pack_price_cents   INTEGER,              -- 每包价格（分，可空；空则隐藏金额）
    pieces_per_pack    INTEGER NOT NULL DEFAULT 0, -- 每包片数（0=未设置；用于包数→总片数与每片成本折算）
    price_cents        INTEGER,              -- 每片成本（分，由每包价格 ÷ 每包片数折算；扣减流水成本用）
    low_days_threshold INTEGER NOT NULL DEFAULT 3, -- 剩余可用天数预警阈值（天）
    active             INTEGER NOT NULL DEFAULT 1, -- 1=当前在用（第一版只维护一行）
    created_at         TEXT    NOT NULL,     -- 创建时间（UTC）
    updated_at         TEXT    NOT NULL      -- 更新时间（UTC）
);

-- ------------------------------------------------------------
-- 纸尿裤流水：入库 / 记录扣减（使用了 -1 片）/ 库存校准（差值）
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS diaper_events (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    sku_id           INTEGER NOT NULL,       -- 所属纸尿裤商品（diaper_skus.id）
    time             TEXT    NOT NULL,       -- 发生时间（UTC）
    kind             TEXT    NOT NULL,       -- stock_in=囤货入库 / consume=记录扣减 / calibrate=库存校准
    pieces           INTEGER NOT NULL,       -- 片数变化：入库为正，扣减 -1，校准为差值（新值 - 旧值）
    unit_price_cents INTEGER,                -- 当时单价（分，可空）；用于消耗成本累计
    diaper_log_id    INTEGER,                -- 关联 diaper_logs.id（consume 才有）
    note             TEXT    NOT NULL DEFAULT '', -- 备注
    record_by        TEXT    NOT NULL DEFAULT '', -- 记录人姓名（自动扣减时取记录人）
    created_at       TEXT    NOT NULL        -- 创建时间（UTC）
);
CREATE INDEX IF NOT EXISTS idx_diaper_events_sku ON diaper_events(sku_id, time, id);
CREATE INDEX IF NOT EXISTS idx_diaper_events_log ON diaper_events(diaper_log_id);

-- ------------------------------------------------------------
-- 奶粉资产：多款商品（各自独立库存）、每款「当前开罐罐 + 未开封罐」
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS milk_products (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    name                  TEXT    NOT NULL,        -- 商品名（品牌 + 系列 / 型号）
    stage                 TEXT    NOT NULL DEFAULT '', -- 段位（1段 / 2段 / 3段，可空；表单单选）
    can_grams             REAL    NOT NULL DEFAULT 800, -- 每罐克数（默认 800）
    price_cents           INTEGER,                 -- 每罐单价（分，可空；空则隐藏金额）
    scoop_ml              REAL    NOT NULL DEFAULT 30,  -- 冲调规则：每勺对应奶量 ml
    scoop_grams           REAL    NOT NULL DEFAULT 4.5, -- 冲调规则：每勺克数
    open_shelf_days       INTEGER NOT NULL DEFAULT 28,  -- 开罐后建议天数
    open_shelf_warn_days  INTEGER NOT NULL DEFAULT 3,   -- 开罐临期预警天数
    low_can_threshold     INTEGER NOT NULL DEFAULT 1,   -- 未开封剩罐预警阈值
    low_days_threshold    INTEGER NOT NULL DEFAULT 3,   -- 剩余可用天数预警阈值
    active                INTEGER NOT NULL DEFAULT 1,   -- 1=在用 / 0=停用（有流水只停用不删）
    created_at            TEXT    NOT NULL,        -- 创建时间（UTC）
    updated_at            TEXT    NOT NULL         -- 更新时间（UTC）
);

CREATE TABLE IF NOT EXISTS milk_cans (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id      INTEGER NOT NULL,              -- milk_products.id
    status          TEXT    NOT NULL DEFAULT 'sealed', -- sealed=未开封 / opened=当前开罐 / finished=已空
    remaining_grams REAL    NOT NULL DEFAULT 0,    -- 当前罐余量（克，可为负=缺口）；未开封为 0
    opened_at       TEXT,                          -- 开罐时间（UTC）；未开封为空
    finished_at     TEXT,                          -- 喝完 / 结转时间（UTC），可空
    created_at      TEXT    NOT NULL               -- 创建时间（UTC）
);
CREATE INDEX IF NOT EXISTS idx_milk_cans_product ON milk_cans(product_id, status);

CREATE TABLE IF NOT EXISTS milk_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id  INTEGER NOT NULL,                  -- milk_products.id
    can_id      INTEGER,                           -- 关联 milk_cans.id（可空）
    time        TEXT    NOT NULL,                  -- 发生时间（UTC）
    kind        TEXT    NOT NULL,                  -- stock_in=囤货入库 / open=新开一罐 / consume=喂奶扣减 / calibrate=库存校准
    scoops      REAL    NOT NULL DEFAULT 0,        -- 勺数（consume）
    grams       REAL    NOT NULL DEFAULT 0,        -- 克数（consume=扣减量；stock_in / calibrate=变化量，带符号）
    cans        INTEGER NOT NULL DEFAULT 0,        -- 罐数变化（stock_in 为正，calibrate 带符号）
    cost_cents  INTEGER,                           -- 本次消耗金额（分，可空）；consume 时用于累计消耗
    feed_log_id INTEGER,                           -- 关联 feed_logs.id（consume）
    note        TEXT    NOT NULL DEFAULT '',       -- 备注
    record_by   TEXT    NOT NULL DEFAULT '',       -- 记录人姓名
    created_at  TEXT    NOT NULL                   -- 创建时间（UTC）
);
CREATE INDEX IF NOT EXISTS idx_milk_events_product ON milk_events(product_id, time, id);
CREATE INDEX IF NOT EXISTS idx_milk_events_feed ON milk_events(feed_log_id);

-- ------------------------------------------------------------
-- 身高体重测量（M2）
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS growth_logs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    date        TEXT    NOT NULL,        -- 测量日期 YYYY-MM-DD
    weight_kg   REAL,                    -- 体重（kg），可空
    height_cm   REAL,                    -- 身长（cm），可空
    head_cm     REAL,                    -- 头围（cm），可空
    note        TEXT    NOT NULL DEFAULT '', -- 备注
    record_by   TEXT    NOT NULL,        -- 记录人姓名
    created_at  TEXT    NOT NULL,        -- 创建时间（UTC）
    updated_at  TEXT    NOT NULL         -- 更新时间（UTC）
);
CREATE INDEX IF NOT EXISTS idx_growth_logs_date ON growth_logs(date);

-- ------------------------------------------------------------
-- 体温记录（健康页）
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS temp_logs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    time        TEXT    NOT NULL,        -- 测量时间（UTC ISO 8601）
    temp_c      REAL    NOT NULL,        -- 体温（℃）
    method      TEXT    NOT NULL DEFAULT '', -- 测量方式：耳温 / 额温 / 腋温 / 肛温 / 口温；空 = 未填
    note        TEXT    NOT NULL DEFAULT '', -- 备注
    record_by   TEXT    NOT NULL,        -- 记录人姓名
    created_at  TEXT    NOT NULL,        -- 创建时间（UTC）
    updated_at  TEXT    NOT NULL         -- 更新时间（UTC）
);
CREATE INDEX IF NOT EXISTS idx_temp_logs_time ON temp_logs(time);

-- ------------------------------------------------------------
-- 附件（照片预留，第二批使用）
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS attachments (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_type  TEXT    NOT NULL,       -- 关联对象类型：feed / sleep / diaper / growth ...
    entity_id    INTEGER NOT NULL,       -- 关联对象主键
    rel_path     TEXT    NOT NULL,       -- 相对 data/uploads 的路径
    taken_at     TEXT,                   -- 拍摄时间（UTC），可空
    note         TEXT    NOT NULL DEFAULT '', -- 说明
    created_at   TEXT    NOT NULL        -- 创建时间（UTC）
);
CREATE INDEX IF NOT EXISTS idx_attachments_entity ON attachments(entity_type, entity_id);

-- ------------------------------------------------------------
-- 疫苗接种记录（M2；item_id 为 NULL 表示自选 / 计划外疫苗）
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS vaccine_records (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id     TEXT,                    -- 国家免疫规划 22 剂条目 id；NULL = 自选疫苗
    name        TEXT    NOT NULL,        -- 疫苗名称
    dose_no     INTEGER NOT NULL DEFAULT 1, -- 第几剂
    date        TEXT    NOT NULL,        -- 接种日期 YYYY-MM-DD
    site        TEXT    NOT NULL DEFAULT '', -- 接种点（可空）
    note        TEXT    NOT NULL DEFAULT '', -- 备注
    record_by   TEXT    NOT NULL,        -- 记录人姓名
    created_at  TEXT    NOT NULL,        -- 创建时间（UTC）
    updated_at  TEXT    NOT NULL         -- 更新时间（UTC）
);
CREATE INDEX IF NOT EXISTS idx_vaccine_records_item ON vaccine_records(item_id);

-- ------------------------------------------------------------
-- 用药记录（M2）
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS med_logs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    time        TEXT    NOT NULL,        -- 用药时间（UTC）
    drug        TEXT    NOT NULL,        -- 药品名
    dose        TEXT    NOT NULL DEFAULT '', -- 剂量文本，如 2.5 ml / 1 滴
    note        TEXT    NOT NULL DEFAULT '', -- 备注
    record_by   TEXT    NOT NULL,        -- 记录人姓名
    created_at  TEXT    NOT NULL,        -- 创建时间（UTC）
    updated_at  TEXT    NOT NULL         -- 更新时间（UTC）
);
CREATE INDEX IF NOT EXISTS idx_med_logs_time ON med_logs(time);

-- ------------------------------------------------------------
-- 用药定时提醒（M2）
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS med_reminders (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    drug            TEXT    NOT NULL,    -- 药品名
    dose            TEXT    NOT NULL DEFAULT '', -- 剂量文本
    interval_hours  INTEGER NOT NULL,    -- 提醒间隔（4/6/8/12/24 小时）
    next_at         TEXT    NOT NULL,    -- 下次提醒时间（UTC）
    active          INTEGER NOT NULL DEFAULT 1, -- 1=进行中，0=已停用
    created_at      TEXT    NOT NULL,    -- 创建时间（UTC）
    updated_at      TEXT    NOT NULL     -- 更新时间（UTC）
);
CREATE INDEX IF NOT EXISTS idx_med_reminders_active ON med_reminders(active, next_at);

-- ------------------------------------------------------------
-- 活动记录（卡片实时正计时 + 完整表单补录 / 编辑）
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS activity_logs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    start_at     TEXT    NOT NULL,                -- 开始时间（UTC）
    end_at       TEXT,                            -- 结束时间（UTC）；NULL = 计时进行中 或 补录未填结束时间
    duration_min INTEGER,                         -- 活动时长（分钟）；NULL 且 end_at 为空 = 正在实时计时
    items        TEXT    NOT NULL DEFAULT '[]',   -- 活动项目名称（JSON 数组字符串，含用户自定义常用项）
    note         TEXT    NOT NULL DEFAULT '',     -- 备注
    record_by    TEXT    NOT NULL,                -- 记录人姓名
    created_at   TEXT    NOT NULL,                -- 创建时间（UTC）
    updated_at   TEXT    NOT NULL                 -- 更新时间（UTC）
);
CREATE INDEX IF NOT EXISTS idx_activity_logs_start ON activity_logs(start_at);

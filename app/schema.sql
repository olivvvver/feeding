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
    sort        INTEGER NOT NULL DEFAULT 0, -- 展示顺序
    is_seed     INTEGER NOT NULL DEFAULT 0, -- 是否种子清单：1=种子导入，0=用户新建
    created_at  TEXT    NOT NULL         -- 创建时间（UTC）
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
-- 排泄记录（M2）
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS diaper_logs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    time         TEXT    NOT NULL,       -- 排泄时间（UTC）
    kind         TEXT    NOT NULL,       -- poop=大便 / piss=小便 / both=都有
    amount       TEXT    NOT NULL DEFAULT '', -- 量：少 / 中 / 多
    consistency  TEXT    NOT NULL DEFAULT '', -- 性状：稀 / 糊状 / 成形
    color        TEXT    NOT NULL DEFAULT '', -- 颜色：黄 / 绿 / 棕 / 其他
    note         TEXT    NOT NULL DEFAULT '', -- 备注
    record_by    TEXT    NOT NULL,       -- 记录人姓名
    created_at   TEXT    NOT NULL,       -- 创建时间（UTC）
    updated_at   TEXT    NOT NULL        -- 更新时间（UTC）
);
CREATE INDEX IF NOT EXISTS idx_diaper_logs_time ON diaper_logs(time);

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

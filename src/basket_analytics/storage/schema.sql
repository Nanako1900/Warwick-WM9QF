CREATE TABLE IF NOT EXISTS members (
    member_id INTEGER PRIMARY KEY CHECK (member_id > 0)
);

CREATE TABLE IF NOT EXISTS items (
    item_id INTEGER PRIMARY KEY,
    name    TEXT NOT NULL UNIQUE
            CHECK (length(name) > 0 AND name = trim(name) AND name = lower(name))
);

CREATE TABLE IF NOT EXISTS baskets (
    basket_id   INTEGER PRIMARY KEY,
    member_id   INTEGER NOT NULL
                REFERENCES members (member_id) ON UPDATE CASCADE ON DELETE RESTRICT,
    basket_date TEXT    NOT NULL CHECK (basket_date IS date(basket_date)),
    UNIQUE (member_id, basket_date)
);

CREATE TABLE IF NOT EXISTS basket_items (
    basket_id INTEGER NOT NULL REFERENCES baskets (basket_id) ON DELETE CASCADE,
    item_id   INTEGER NOT NULL REFERENCES items (item_id)     ON DELETE RESTRICT,
    quantity  INTEGER NOT NULL DEFAULT 1 CHECK (quantity >= 1),
    PRIMARY KEY (basket_id, item_id)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS import_runs (
    run_id            INTEGER PRIMARY KEY,
    source_file       TEXT    NOT NULL,
    source_md5        TEXT    NOT NULL,
    imported_at       TEXT    NOT NULL,
    raw_rows          INTEGER NOT NULL,
    rejected_rows     INTEGER NOT NULL,
    merged_duplicates INTEGER NOT NULL,
    basket_lines      INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
) WITHOUT ROWID;
-- instance_id is written with a random value when the database is created; data_version starts at 0
INSERT OR IGNORE INTO meta (key, value) VALUES ('data_version', '0');

CREATE TRIGGER IF NOT EXISTS trg_basket_items_insert AFTER INSERT ON basket_items
BEGIN UPDATE meta SET value = value + 1 WHERE key = 'data_version'; END;
CREATE TRIGGER IF NOT EXISTS trg_basket_items_update AFTER UPDATE ON basket_items
BEGIN UPDATE meta SET value = value + 1 WHERE key = 'data_version'; END;
CREATE TRIGGER IF NOT EXISTS trg_basket_items_delete AFTER DELETE ON basket_items
BEGIN UPDATE meta SET value = value + 1 WHERE key = 'data_version'; END;
CREATE TRIGGER IF NOT EXISTS trg_items_update AFTER UPDATE OF name ON items
BEGIN UPDATE meta SET value = value + 1 WHERE key = 'data_version'; END;

CREATE INDEX IF NOT EXISTS idx_baskets_date      ON baskets (basket_date);
CREATE INDEX IF NOT EXISTS idx_basket_items_item ON basket_items (item_id, basket_id);

CREATE VIEW IF NOT EXISTS v_basket_lines AS
SELECT b.basket_id,
       b.member_id || '_' || b.basket_date AS basket_key,
       b.member_id,
       b.basket_date,
       i.item_id,
       i.name AS item_name,
       bi.quantity
FROM basket_items AS bi
JOIN baskets AS b USING (basket_id)
JOIN items   AS i USING (item_id);

CREATE VIEW IF NOT EXISTS v_basket_summary AS
SELECT b.basket_id,
       b.member_id,
       b.basket_date,
       COUNT(*)         AS distinct_items,
       SUM(bi.quantity) AS units
FROM baskets AS b
JOIN basket_items AS bi USING (basket_id)
GROUP BY b.basket_id;

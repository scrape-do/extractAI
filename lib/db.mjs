import { DatabaseSync } from 'node:sqlite';
import { mkdirSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const DB_PATH = process.env.SCRAPE_AI_DB || join(dirname(fileURLToPath(import.meta.url)), '..', 'data', 'scrape-ai.db');
mkdirSync(dirname(DB_PATH), { recursive: true });

export const db = new DatabaseSync(DB_PATH);
db.exec(`
  CREATE TABLE IF NOT EXISTS schemas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pattern TEXT UNIQUE NOT NULL,      -- host/path pattern, the cache key
    site_type TEXT, page_type TEXT, description TEXT,
    fields TEXT NOT NULL,              -- JSON array of {name,type,description,item_fields?}
    model TEXT, sample_url TEXT,
    uses INTEGER DEFAULT 0,
    created_at TEXT DEFAULT (datetime('now')), updated_at TEXT DEFAULT (datetime('now'))
  );
  CREATE TABLE IF NOT EXISTS extractions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    url TEXT NOT NULL, pattern TEXT, schema_id INTEGER,
    question TEXT, data TEXT NOT NULL, model TEXT,
    html_chars INTEGER, prompt_chars INTEGER, prompt_tokens INTEGER, output_tokens INTEGER, llm_ms INTEGER,
    created_at TEXT DEFAULT (datetime('now'))
  );
`);

// parser health columns (added after v0.1)
for (const col of ['checks INTEGER DEFAULT 0', 'last_check_at TEXT', 'last_check_broken TEXT', 'parser_runs INTEGER DEFAULT 0']) {
  try { db.exec(`ALTER TABLE schemas ADD COLUMN ${col}`); } catch { /* exists */ }
}
for (const col of ['mode TEXT', 'context INTEGER DEFAULT 0', 'total_ms INTEGER', 'scrape_ms INTEGER', 'fields_filled INTEGER', 'rejected INTEGER', 'site_type TEXT']) {
  try { db.exec(`ALTER TABLE extractions ADD COLUMN ${col}`); } catch { /* exists */ }
}

const parseSchema = (r) => r && { ...r, fields: JSON.parse(r.fields) };

export const schemas = {
  byPattern: (p) => parseSchema(db.prepare('SELECT * FROM schemas WHERE pattern = ?').get(p)),
  get: (id) => parseSchema(db.prepare('SELECT * FROM schemas WHERE id = ?').get(id)),
  list: () => db.prepare('SELECT * FROM schemas ORDER BY updated_at DESC').all().map(parseSchema),
  upsert: (s) => {
    db.prepare(`INSERT INTO schemas (pattern, site_type, page_type, description, fields, model, sample_url)
      VALUES (?, ?, ?, ?, ?, ?, ?)
      ON CONFLICT(pattern) DO UPDATE SET site_type=excluded.site_type, page_type=excluded.page_type,
        description=excluded.description, fields=excluded.fields, model=excluded.model,
        sample_url=excluded.sample_url, updated_at=datetime('now')`)
      .run(s.pattern, s.site_type ?? null, s.page_type ?? null, s.description ?? null, JSON.stringify(s.fields), s.model ?? null, s.sample_url ?? null);
    return schemas.byPattern(s.pattern);
  },
  updateFields: (id, fields) => db.prepare(`UPDATE schemas SET fields = ?, updated_at = datetime('now') WHERE id = ?`).run(JSON.stringify(fields), id),
  touch: (id) => db.prepare('UPDATE schemas SET uses = uses + 1 WHERE id = ?').run(id),
  parserRun: (id) => db.prepare('UPDATE schemas SET parser_runs = parser_runs + 1 WHERE id = ?').run(id),
  checked: (id, broken) => db.prepare(`UPDATE schemas SET checks = checks + 1, last_check_at = datetime('now'), last_check_broken = ? WHERE id = ?`).run(JSON.stringify(broken), id),
  remove: (id) => db.prepare('DELETE FROM schemas WHERE id = ?').run(id),
};

export const extractions = {
  add: (e) => db.prepare(`INSERT INTO extractions (url, pattern, schema_id, question, data, model, html_chars, prompt_chars, prompt_tokens, output_tokens, llm_ms)
      VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`)
    .run(e.url, e.pattern, e.schema_id, e.question ?? null, JSON.stringify(e.data), e.model, e.html_chars, e.prompt_chars, e.prompt_tokens ?? null, e.output_tokens ?? null, e.llm_ms ?? null).lastInsertRowid,
  recent: (n = 30) => db.prepare('SELECT id, url, pattern, question, model, prompt_tokens, output_tokens, llm_ms, created_at FROM extractions ORDER BY id DESC LIMIT ?').all(n),
  get: (id) => { const r = db.prepare('SELECT * FROM extractions WHERE id = ?').get(id); return r && { ...r, data: JSON.parse(r.data) }; },
  metrics: (id, m) => db.prepare('UPDATE extractions SET mode = ?, context = ?, total_ms = ?, scrape_ms = ?, fields_filled = ?, rejected = ?, site_type = ? WHERE id = ?')
    .run(m.mode, m.context ? 1 : 0, m.total_ms, m.scrape_ms ?? null, m.fields_filled, m.rejected, m.site_type, id),
  // AI vs AI+context, by mode: volume, latency percentiles, fields filled, values rejected by the context check
  stats: () => {
    const rows = db.prepare('SELECT context, mode, llm_ms, total_ms, fields_filled, rejected FROM extractions WHERE mode IS NOT NULL').all();
    const groups = {};
    for (const r of rows) (groups[`${r.context ? 'ai+context' : 'ai'} / ${r.mode}`] ||= []).push(r);
    const pct = (a, p) => { const s = [...a].sort((x, y) => x - y); return s.length ? s[Math.min(s.length - 1, Math.floor(s.length * p))] : null; };
    return Object.entries(groups).map(([k, rs]) => ({
      group: k, requests: rs.length,
      ai_ms_p50: pct(rs.map((r) => r.llm_ms), 0.5), ai_ms_p95: pct(rs.map((r) => r.llm_ms), 0.95),
      total_ms_p50: pct(rs.map((r) => r.total_ms), 0.5), total_ms_p95: pct(rs.map((r) => r.total_ms), 0.95),
      avg_fields_filled: +(rs.reduce((a, r) => a + (r.fields_filled || 0), 0) / rs.length).toFixed(2),
      avg_rejected: +(rs.reduce((a, r) => a + (r.rejected || 0), 0) / rs.length).toFixed(2),
    }));
  },
};

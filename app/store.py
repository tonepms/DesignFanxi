# -*- coding: utf-8 -*-
"""SQLite 存储层"""

import json
import sqlite3
import threading

# 标签改名的迁移表：旧库里的标签启动时统一改成新名
LABEL_RENAMES = {"孟塞尔": "大字报", "摄影": "实拍摄影", "详情页": "产品详情页"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS assets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT UNIQUE NOT NULL,
    filename TEXT,
    folder TEXT,
    thumb TEXT,
    width INTEGER, height INTEGER,
    palette TEXT,        -- JSON [{hex,pct,h,l,s}]
    color_language TEXT, -- JSON {saturation,brightness,contrast,warm_cold}
    gradient TEXT,       -- JSON {vertical_gradient,strength,from,to}
    composition TEXT,    -- JSON
    clip_dim TEXT,       -- 'type'/'language'/'scene' JSON {label:score}
    tags TEXT,           -- JSON [str]
    clip_vec BLOB,       -- float32 little-endian
    mtime REAL,
    size INTEGER,
    created REAL
);
CREATE INDEX IF NOT EXISTS idx_assets_folder ON assets(folder);
"""


class Store:
    def __init__(self, db_path):
        self.db_path = db_path
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        with self.lock:
            self.conn.executescript(SCHEMA)
            cols = {r[1] for r in self.conn.execute("PRAGMA table_info(assets)")}
            if "ai" not in cols:
                # 识图大模型的结果：描述 / 中英文检索词 / 参考价值 / 引擎 / 错误
                self.conn.execute("ALTER TABLE assets ADD COLUMN ai TEXT")
            if "manual" not in cols:
                # 手动改的分类 {维度: 标签}：叠加在识图/CLIP 结果之上，重新识图整理也不会覆盖
                self.conn.execute("ALTER TABLE assets ADD COLUMN manual TEXT")
            if "file_ctime" not in cols:
                # 原图文件的创建时间（macOS 取 birthtime，Windows 取 ctime）；created 列是加入素材库的时间
                self.conn.execute("ALTER TABLE assets ADD COLUMN file_ctime REAL")
            if "gen_prompt" not in cols:
                # 生图提示词缓存（JSON）
                self.conn.execute("ALTER TABLE assets ADD COLUMN gen_prompt TEXT")
            # 创作工作台的生图记录：参考图、提示词、参数、生成的文件
            self.conn.execute("""CREATE TABLE IF NOT EXISTS creations (
                id INTEGER PRIMARY KEY AUTOINCREMENT, created REAL, prompt TEXT, params TEXT,
                refs TEXT, files TEXT, status TEXT, error TEXT, done REAL)""")
            # 提示词库：常用 / 收藏的提示词，可在创作工作台一键复用
            self.conn.execute("""CREATE TABLE IF NOT EXISTS prompts (
                id INTEGER PRIMARY KEY AUTOINCREMENT, created REAL, updated REAL, title TEXT, text TEXT,
                tags TEXT, uses INTEGER DEFAULT 0, fav INTEGER DEFAULT 0, source TEXT, last_used REAL)""")
            # 收藏的网络参考图：图片已下载到本地（原链接失效也能看），记下出处
            self.conn.execute("""CREATE TABLE IF NOT EXISTS favs (
                id INTEGER PRIMARY KEY AUTOINCREMENT, created REAL, url TEXT UNIQUE, page TEXT, title TEXT,
                source TEXT, thumb TEXT, path TEXT, w INTEGER, h INTEGER)""")
            if "removed" not in cols:
                # 移出素材库：只做标记（原图、缩略图、手动分类都保留），重扫目录不会再加回来，可恢复
                self.conn.execute("ALTER TABLE assets ADD COLUMN removed INTEGER DEFAULT 0")
            self.conn.commit()
            self._migrate_labels()

    def _migrate_labels(self):
        rows = self.conn.execute("SELECT id, clip_dim FROM assets WHERE clip_dim IS NOT NULL").fetchall()
        for r in rows:
            try:
                cd = json.loads(r["clip_dim"])
            except Exception:
                continue
            changed = False
            for dim, scores in cd.items():
                for row in scores or []:
                    if row and row[0] in LABEL_RENAMES:
                        row[0] = LABEL_RENAMES[row[0]]
                        changed = True
            if changed:
                self.conn.execute("UPDATE assets SET clip_dim=? WHERE id=?",
                                  (json.dumps(cd, ensure_ascii=False), r["id"]))
        self.conn.commit()

    def upsert(self, rec):
        with self.lock:
            cur = self.conn.execute(
                """INSERT INTO assets(path, filename, folder, thumb, width, height,
                   palette, color_language, gradient, composition, clip_dim, tags,
                   clip_vec, mtime, size, created, ai, file_ctime)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(path) DO UPDATE SET
                     filename=excluded.filename, folder=excluded.folder, thumb=excluded.thumb,
                     width=excluded.width, height=excluded.height, palette=excluded.palette,
                     color_language=excluded.color_language, gradient=excluded.gradient,
                     composition=excluded.composition, clip_dim=excluded.clip_dim,
                     tags=excluded.tags, clip_vec=excluded.clip_vec, mtime=excluded.mtime,
                     size=excluded.size, ai=excluded.ai, file_ctime=excluded.file_ctime,
                     created=COALESCE(assets.created, excluded.created)""",
                rec,
            )
            self.conn.commit()
            return cur.lastrowid

    def all(self):
        with self.lock:
            return [dict(r) for r in self.conn.execute(
                "SELECT * FROM assets WHERE IFNULL(removed,0)=0 ORDER BY created DESC")]

    def by_id(self, aid):
        try:
            aid = int(aid)
        except (TypeError, ValueError):
            return None
        with self.lock:
            r = self.conn.execute("SELECT * FROM assets WHERE id=?", (aid,)).fetchone()
            return dict(r) if r else None

    def update_ai(self, aid, clip_dim, tags, ai):
        with self.lock:
            self.conn.execute("UPDATE assets SET clip_dim=?, tags=?, ai=? WHERE id=?", (
                json.dumps(clip_dim, ensure_ascii=False) if clip_dim else None,
                json.dumps(tags, ensure_ascii=False), json.dumps(ai, ensure_ascii=False), aid))
            self.conn.commit()

    def vectors(self):
        """(id, clip_vec) 全量，用于库内相似检索"""
        with self.lock:
            return [(r[0], r[1]) for r in self.conn.execute(
                "SELECT id, clip_vec FROM assets WHERE clip_vec IS NOT NULL AND IFNULL(removed,0)=0")]

    def by_path(self, path):
        with self.lock:
            r = self.conn.execute("SELECT * FROM assets WHERE path=?", (path,)).fetchone()
            return dict(r) if r else None

    def count(self):
        with self.lock:
            return self.conn.execute("SELECT COUNT(*) FROM assets WHERE IFNULL(removed,0)=0").fetchone()[0]

    def tag_top(self, n=8):
        from collections import Counter
        c = Counter()
        with self.lock:
            for r in self.conn.execute("SELECT clip_dim FROM assets WHERE IFNULL(removed,0)=0"):
                if r["clip_dim"]:
                    for dim, scores in json.loads(r["clip_dim"]).items():
                        if scores:
                            c[f"{dim}:{scores[0][0]}"] += 1
        return [{"label": k, "count": v} for k, v in c.most_common(n)]

    def by_ids(self, ids):
        ids = [int(i) for i in ids if str(i).isdigit()]
        if not ids:
            return []
        with self.lock:
            q = "SELECT * FROM assets WHERE id IN (%s)" % ",".join("?" * len(ids))
            return [dict(r) for r in self.conn.execute(q, ids)]

    def path_mtimes(self):
        with self.lock:
            return {r[0]: r[1] for r in self.conn.execute("SELECT path, mtime FROM assets")}

    def set_manual(self, ids, changes):
        """changes: {维度: 标签 或 None(恢复自动分类)}；合并进已有的手动分类"""
        rows = self.by_ids(ids)
        with self.lock:
            for r in rows:
                cur = json.loads(r["manual"]) if r.get("manual") else {}
                for dim, label in changes.items():
                    if label:
                        cur[dim] = label
                    else:
                        cur.pop(dim, None)
                self.conn.execute("UPDATE assets SET manual=? WHERE id=?",
                                  (json.dumps(cur, ensure_ascii=False) if cur else None, r["id"]))
            self.conn.commit()
        return len(rows)

    def remove(self, ids):
        """移出素材库（只做标记，可恢复）。返回移出的张数"""
        ids = [int(i) for i in ids if str(i).isdigit()]
        if not ids:
            return 0
        with self.lock:
            cur = self.conn.execute("UPDATE assets SET removed=1 WHERE IFNULL(removed,0)=0 AND id IN (%s)"
                                    % ",".join("?" * len(ids)), ids)
            self.conn.commit()
            return cur.rowcount

    def excluded_paths(self):
        with self.lock:
            return {r[0] for r in self.conn.execute("SELECT path FROM assets WHERE removed=1")}

    def restore_excluded(self):
        with self.lock:
            cur = self.conn.execute("UPDATE assets SET removed=0 WHERE removed=1")
            self.conn.commit()
            return cur.rowcount

    def missing_ctime(self):
        with self.lock:
            return [(r[0], r[1]) for r in self.conn.execute(
                "SELECT id, path FROM assets WHERE file_ctime IS NULL")]

    def set_ctime(self, pairs):
        with self.lock:
            self.conn.executemany("UPDATE assets SET file_ctime=? WHERE id=?", pairs)
            self.conn.commit()

    def set_prompt(self, aid, data):
        with self.lock:
            self.conn.execute("UPDATE assets SET gen_prompt=? WHERE id=?",
                              (json.dumps(data, ensure_ascii=False), aid))
            self.conn.commit()

    # ---- 创作记录 ----
    def add_creation(self, prompt, params, refs):
        with self.lock:
            cur = self.conn.execute(
                "INSERT INTO creations(created, prompt, params, refs, files, status) VALUES (?,?,?,?,?,?)",
                (__import__("time").time(), prompt, json.dumps(params, ensure_ascii=False),
                 json.dumps(refs, ensure_ascii=False), "[]", "running"))
            self.conn.commit()
            return cur.lastrowid

    def update_creation(self, cid, **kw):
        if not kw:
            return
        cols = ", ".join(f"{k}=?" for k in kw)
        vals = [json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v for v in kw.values()]
        with self.lock:
            self.conn.execute(f"UPDATE creations SET {cols} WHERE id=?", vals + [cid])
            self.conn.commit()

    def creations(self, limit=60, before=None):
        with self.lock:
            if before:
                rows = self.conn.execute("SELECT * FROM creations WHERE id<? ORDER BY id DESC LIMIT ?",
                                         (before, limit))
            else:
                rows = self.conn.execute("SELECT * FROM creations ORDER BY id DESC LIMIT ?", (limit,))
            out = []
            for r in rows:
                d = dict(r)
                for k in ("params", "refs", "files"):
                    d[k] = json.loads(d[k]) if d.get(k) else ([] if k != "params" else {})
                out.append(d)
            return out

    def creation(self, cid):
        with self.lock:
            r = self.conn.execute("SELECT * FROM creations WHERE id=?", (cid,)).fetchone()
        if not r:
            return None
        d = dict(r)
        for k in ("params", "refs", "files"):
            d[k] = json.loads(d[k]) if d.get(k) else ([] if k != "params" else {})
        return d

    def creation_history(self, q="", mode="", ratio="", status="", since=None, limit=120, before=None):
        """历史图库：按提示词搜索、按参考方式 / 比例 / 状态 / 时间筛选（新的在前）"""
        where, args = [], []
        if q:
            where.append("prompt LIKE ?")
            args.append(f"%{q}%")
        if mode:
            where.append("params LIKE ?")
            args.append(f'%"mode": "{mode}"%')
        if ratio:
            where.append("params LIKE ?")
            args.append(f'%"ratio": "{ratio}"%')
        if status:
            where.append("status=?")
            args.append(status)
        if since:
            where.append("created>=?")
            args.append(since)
        if before:
            where.append("id<?")
            args.append(before)
        sql = "SELECT * FROM creations" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY id DESC LIMIT ?"
        with self.lock:
            rows = self.conn.execute(sql, args + [limit]).fetchall()
            total = self.conn.execute("SELECT COUNT(*) FROM creations").fetchone()[0]
            imgs = self.conn.execute("SELECT files FROM creations").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            for k in ("params", "refs", "files"):
                d[k] = json.loads(d[k]) if d.get(k) else ([] if k != "params" else {})
            out.append(d)
        n_img = sum(len(json.loads(x[0] or "[]")) for x in imgs)
        return out, total, n_img

    # ---- 提示词库 ----
    @staticmethod
    def _prompt_row(r):
        d = dict(r)
        d["tags"] = json.loads(d["tags"]) if d.get("tags") else []
        return d

    def prompts(self, q="", tag="", sort="recent"):
        order = {"uses": "fav DESC, uses DESC, updated DESC", "recent": "fav DESC, COALESCE(last_used, updated) DESC",
                 "created": "created DESC"}.get(sort, "fav DESC, COALESCE(last_used, updated) DESC")
        where, args = [], []
        if q:
            where.append("(text LIKE ? OR title LIKE ?)")
            args += [f"%{q}%", f"%{q}%"]
        if tag:
            where.append("tags LIKE ?")
            args.append(f'%"{tag}"%')
        sql = "SELECT * FROM prompts" + (" WHERE " + " AND ".join(where) if where else "") + f" ORDER BY {order}"
        with self.lock:
            rows = self.conn.execute(sql, args).fetchall()
            all_tags = self.conn.execute("SELECT tags FROM prompts").fetchall()
        cnt = {}
        for (t,) in all_tags:
            for x in json.loads(t or "[]"):
                cnt[x] = cnt.get(x, 0) + 1
        return [self._prompt_row(r) for r in rows], sorted(cnt.items(), key=lambda x: -x[1])

    def prompt_find(self, text):
        with self.lock:
            r = self.conn.execute("SELECT * FROM prompts WHERE text=?", (text,)).fetchone()
        return self._prompt_row(r) if r else None

    def save_prompt(self, text, title="", tags=None, source="", pid=None, fav=None):
        now = __import__("time").time()
        tags = json.dumps([t for t in (tags or []) if t][:10], ensure_ascii=False)
        with self.lock:
            if pid:
                sets, vals = ["updated=?", "text=?", "title=?", "tags=?"], [now, text, title, tags]
                if fav is not None:
                    sets.append("fav=?")
                    vals.append(1 if fav else 0)
                self.conn.execute(f"UPDATE prompts SET {', '.join(sets)} WHERE id=?", vals + [pid])
            else:
                cur = self.conn.execute(
                    "INSERT INTO prompts(created, updated, title, text, tags, source, fav) VALUES (?,?,?,?,?,?,?)",
                    (now, now, title, text, tags, source, 1 if fav else 0))
                pid = cur.lastrowid
            self.conn.commit()
            r = self.conn.execute("SELECT * FROM prompts WHERE id=?", (pid,)).fetchone()
        return self._prompt_row(r) if r else None

    def prompt_set(self, pid, **kw):
        cols = ", ".join(f"{k}=?" for k in kw)
        with self.lock:
            self.conn.execute(f"UPDATE prompts SET {cols} WHERE id=?", list(kw.values()) + [pid])
            self.conn.commit()

    def prompt_used(self, pid):
        with self.lock:
            self.conn.execute("UPDATE prompts SET uses=uses+1, last_used=? WHERE id=?",
                              (__import__("time").time(), pid))
            self.conn.commit()

    def delete_prompt(self, pid):
        with self.lock:
            self.conn.execute("DELETE FROM prompts WHERE id=?", (pid,))
            self.conn.commit()

    # ---- 收藏的网络参考图 ----
    def add_fav(self, url, page, title, source, thumb, path, w, h):
        with self.lock:
            self.conn.execute("""INSERT INTO favs(created, url, page, title, source, thumb, path, w, h)
                VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(url) DO UPDATE SET path=excluded.path""",
                (__import__("time").time(), url, page, title, source, thumb, path, w, h))
            self.conn.commit()
            r = self.conn.execute("SELECT * FROM favs WHERE url=?", (url,)).fetchone()
        return dict(r)

    def favs(self):
        with self.lock:
            return [dict(r) for r in self.conn.execute("SELECT * FROM favs ORDER BY id DESC").fetchall()]

    def fav_urls(self):
        with self.lock:
            return {r[0] for r in self.conn.execute("SELECT url FROM favs").fetchall()}

    def remove_fav(self, fid=None, url=None):
        with self.lock:
            r = self.conn.execute("SELECT * FROM favs WHERE id=? OR url=?", (fid, url)).fetchone()
            if r:
                self.conn.execute("DELETE FROM favs WHERE id=?", (r["id"],))
                self.conn.commit()
        return dict(r) if r else None

    def delete_creation(self, cid):
        with self.lock:
            self.conn.execute("DELETE FROM creations WHERE id=?", (cid,))
            self.conn.commit()

    def close(self):
        with self.lock:
            self.conn.close()

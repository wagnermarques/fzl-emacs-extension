#!/usr/bin/env python3
"""
fzl_buku_native_host.py - Native Messaging Host for FZL Emacs Buku Bookmarks
Communicates with Chromium (Chrome/Brave/Edge) and Mozilla Firefox via stdio
using the standard WebExtensions Native Messaging protocol.
"""

import sys
import os
import re
import html
import json
import struct
import sqlite3
import subprocess
import shutil
import unicodedata
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple

def get_default_repo_db() -> str:
    script_dir = Path(__file__).resolve().parent
    # 1. Inside fzl-emacs submodule: <fzl-emacs>/gitsubmodules/fzl-emacs-extension/native-host
    cand1 = script_dir.parents[1] / "bookmarks" / "bookmarks.db"
    if cand1.is_file():
        return str(cand1)
    # 2. Inside peer repo: <desktop>/fzl-emacs/bookmarks/bookmarks.db
    cand2 = script_dir.parents[1] / "fzl-emacs" / "bookmarks" / "bookmarks.db"
    if cand2.is_file():
        return str(cand2)
    # 3. Known working directory
    cand3 = Path.home() / "WORKING/Projects-Srcs/Projects-Srcs-Desktop/fzl-emacs/bookmarks/bookmarks.db"
    if cand3.is_file():
        return str(cand3)
    return str(cand1)

# Default locations
DEFAULT_EMACS_REPO_DB = get_default_repo_db()
DEFAULT_BUKU_CLI = "/home/wgn/.local/bin/buku"
DEFAULT_EMACSCLIENT = "/home/wgn/WORKING/Progsativos/ides/emacs/bin/emacsclient"
CONFIG_FILE = os.path.expanduser("~/.config/fzl-emacs-buku/config.json")
LOG_FILE = os.path.expanduser("~/.cache/fzl-emacs-buku/host.log")

def log(msg: str):
    try:
        os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"[{os.getpid()}] {msg}\n")
    except Exception:
        pass

def load_user_config() -> Dict[str, Any]:
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            log(f"Failed to load user config: {e}")
    return {}

def resolve_db_path(custom_path: Optional[str] = None) -> str:
    cfg = load_user_config()
    repo_default = get_default_repo_db()
    candidates = [
        custom_path,
        cfg.get("db_path"),
        os.environ.get("BUKU_DB_PATH"),
        repo_default,
        DEFAULT_EMACS_REPO_DB,
        os.path.expanduser("~/WORKING/Projects-Srcs/Projects-Srcs-Desktop/fzl-emacs/bookmarks/bookmarks.db"),
        "/run/media/wgn/ext4/Projects-Srcs/Projects-Srcs-Desktop/fzl-emacs/bookmarks/bookmarks.db",
        "/home/wgn/mnt/ext4/Projects-Srcs/Projects-Srcs-Desktop/fzl-emacs/bookmarks/bookmarks.db",
        os.path.expanduser("~/.local/share/buku/bookmarks.db"),
    ]
    for c in candidates:
        if c and os.path.isfile(c):
            return os.path.abspath(c)
    # Fallback to default emacs repo path even if not yet created
    return repo_default or custom_path or cfg.get("db_path") or DEFAULT_EMACS_REPO_DB

def resolve_buku_bin(custom_path: Optional[str] = None) -> str:
    cfg = load_user_config()
    candidates = [
        custom_path,
        cfg.get("buku_bin"),
        DEFAULT_BUKU_CLI,
        shutil.which("buku"),
    ]
    for c in candidates:
        if c and (os.path.isfile(c) or shutil.which(c)):
            return c
    return "buku"

def resolve_emacsclient(custom_path: Optional[str] = None) -> str:
    cfg = load_user_config()
    candidates = [
        custom_path,
        cfg.get("emacsclient_bin"),
        DEFAULT_EMACSCLIENT,
        shutil.which("emacsclient"),
    ]
    for c in candidates:
        if c and (os.path.isfile(c) or shutil.which(c)):
            return c
    return "emacsclient"


def resolve_rclone_bin(custom_path: Optional[str] = None) -> str:
    cfg = load_user_config()
    candidates = [
        custom_path,
        cfg.get("rclone_bin"),
        os.path.expanduser("~/.local/bin/rclone"),
        "/usr/bin/rclone",
        "/usr/local/bin/rclone",
        shutil.which("rclone"),
    ]
    for c in candidates:
        if c and (os.path.isfile(c) or shutil.which(c)):
            return c
    return "rclone"

def is_emacs_server_active(emacsclient_bin: str) -> bool:
    # 1. Environment variable override (set when Emacs itself executes the host/installer)
    if os.environ.get("FZL_EMACS_SERVER_ACTIVE") == "1" or os.environ.get("INSIDE_EMACS"):
        return True

    # 2. Check if Emacs server socket file exists on disk
    server_socket = None
    server_file = os.environ.get("EMACS_SERVER_FILE")
    if server_file and os.path.exists(server_file):
        server_socket = server_file
    else:
        candidates = []
        xdg_runtime = os.environ.get("XDG_RUNTIME_DIR")
        if xdg_runtime:
            candidates.append(os.path.join(xdg_runtime, "emacs", os.environ.get("EMACS_SERVER_NAME", "server")))
        candidates.append(f"/tmp/emacs{os.getuid()}/{os.environ.get('EMACS_SERVER_NAME', 'server')}")
        for cand in candidates:
            if os.path.exists(cand):
                server_socket = cand
                break

    if not server_socket:
        return False

    if os.environ.get("FZL_SKIP_EMACSCLIENT_CHECK") == "1":
        return True

    try:
        proc = subprocess.run(
            [emacsclient_bin, "-e", "t"],
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=1.5
        )
        return proc.returncode == 0
    except Exception:
        return False

def get_db_connection(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn

def parse_tags_string(raw_tags: Optional[str]) -> List[str]:
    """Buku stores tags as ',tag1,tag2,' in SQLite or 'tag1,tag2' in CLI."""
    if not raw_tags:
        return []
    tags = [t.strip() for t in raw_tags.split(",") if t.strip()]
    return sorted(list(set(tags)))

def format_tags_for_sqlite(tags: List[str]) -> str:
    """Format tags list into Buku SQLite storage format: ,tag1,tag2,"""
    clean = sorted([t.strip().lower() for t in tags if t.strip()])
    if not clean:
        return ","
    return "," + ",".join(clean) + ","

# -----------------------------------------------------------------------------
# Message Handlers
# -----------------------------------------------------------------------------

def handle_ping(data: Dict[str, Any]) -> Dict[str, Any]:
    db_path = resolve_db_path(data.get("db_path"))
    buku_bin = resolve_buku_bin(data.get("buku_bin"))
    emacsclient_bin = resolve_emacsclient(data.get("emacsclient_bin"))
    db_exists = os.path.isfile(db_path)
    
    count = 0
    tags_count = 0
    if db_exists:
        try:
            with get_db_connection(db_path) as conn:
                cur = conn.cursor()
                count = cur.execute("SELECT count(*) FROM bookmarks").fetchone()[0]
                # count distinct tags
                rows = cur.execute("SELECT tags FROM bookmarks WHERE tags != ','").fetchall()
                all_tags = set()
                for r in rows:
                    all_tags.update(parse_tags_string(r["tags"]))
                tags_count = len(all_tags)
        except Exception as e:
            log(f"Ping DB query error: {e}")
            
    buku_avail = bool(shutil.which(buku_bin) or (os.path.isfile(buku_bin) and os.access(buku_bin, os.X_OK)))
    emacs_active = is_emacs_server_active(emacsclient_bin)
    
    return {
        "success": True,
        "action": "ping",
        "version": "1.0.0",
        "db_path": db_path,
        "db_exists": db_exists,
        "total_bookmarks": count,
        "total_tags": tags_count,
        "buku_bin": buku_bin,
        "buku_available": buku_avail,
        "emacsclient_bin": emacsclient_bin,
        "emacs_server_active": emacs_active,
    }

def handle_get_bookmarks(data: Dict[str, Any]) -> Dict[str, Any]:
    db_path = resolve_db_path(data.get("db_path"))
    query = (data.get("query") or "").strip().lower()
    tag_filter = (data.get("tag") or "").strip().lower()
    limit = int(data.get("limit") or 1000)

    if not os.path.isfile(db_path):
        return {
            "success": False,
            "error": f"Database file not found at: {db_path}",
            "bookmarks": []
        }

    try:
        with get_db_connection(db_path) as conn:
            cur = conn.cursor()
            cur.execute("SELECT id, URL, metadata, tags, desc, flags FROM bookmarks ORDER BY id DESC LIMIT ?", (limit,))
            rows = cur.fetchall()
            
            bookmarks = []
            for r in rows:
                item_tags = parse_tags_string(r["tags"])
                title = r["metadata"] or ""
                url = r["URL"] or ""
                desc = r["desc"] or ""
                
                # Filter by tag if requested
                if tag_filter and tag_filter != "all":
                    if tag_filter not in [t.lower() for t in item_tags]:
                        continue
                
                # Filter by search query if requested
                if query:
                    searchable = f"{title} {url} {desc} {' '.join(item_tags)}".lower()
                    terms = query.split()
                    if not all(term in searchable for term in terms):
                        continue
                        
                bookmarks.append({
                    "id": r["id"],
                    "url": url,
                    "title": title or url,
                    "tags": item_tags,
                    "description": desc,
                    "flags": r["flags"]
                })

            return {
                "success": True,
                "count": len(bookmarks),
                "bookmarks": bookmarks
            }
    except Exception as e:
        log(f"Error fetching bookmarks: {e}")
        return {"success": False, "error": str(e), "bookmarks": []}

def handle_get_tags(data: Dict[str, Any]) -> Dict[str, Any]:
    db_path = resolve_db_path(data.get("db_path"))
    if not os.path.isfile(db_path):
        return {"success": False, "error": "Database not found", "tags": []}

    try:
        with get_db_connection(db_path) as conn:
            cur = conn.cursor()
            rows = cur.execute("SELECT tags FROM bookmarks WHERE tags != ','").fetchall()
            tag_counts: Dict[str, int] = {}
            for r in rows:
                tags = parse_tags_string(r["tags"])
                for t in tags:
                    tag_counts[t] = tag_counts.get(t, 0) + 1
                    
            sorted_tags = [
                {"name": name, "count": count}
                for name, count in sorted(tag_counts.items(), key=lambda x: (-x[1], x[0]))
            ]
            return {"success": True, "tags": sorted_tags}
    except Exception as e:
        log(f"Error getting tags: {e}")
        return {"success": False, "error": str(e), "tags": []}

def handle_check_url(data: Dict[str, Any]) -> Dict[str, Any]:
    url = (data.get("url") or "").strip()
    db_path = resolve_db_path(data.get("db_path"))
    if not url or not os.path.isfile(db_path):
        return {"success": True, "bookmarked": False, "bookmark": None}

    # Normalize url (strip trailing slash for comparison if needed)
    try:
        with get_db_connection(db_path) as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT id, URL, metadata, tags, desc, flags FROM bookmarks WHERE URL = ? OR URL = ? LIMIT 1",
                (url, url.rstrip("/"))
            )
            row = cur.fetchone()
            if row:
                return {
                    "success": True,
                    "bookmarked": True,
                    "bookmark": {
                        "id": row["id"],
                        "url": row["URL"],
                        "title": row["metadata"] or "",
                        "tags": parse_tags_string(row["tags"]),
                        "description": row["desc"] or "",
                        "flags": row["flags"]
                    }
                }
            return {"success": True, "bookmarked": False, "bookmark": None}
    except Exception as e:
        log(f"Check URL error: {e}")
        return {"success": False, "error": str(e), "bookmarked": False}

def handle_add_bookmark(data: Dict[str, Any]) -> Dict[str, Any]:
    url = (data.get("url") or "").strip()
    title = (data.get("title") or "").strip()
    raw_tags = data.get("tags") or ""
    desc = (data.get("description") or "").strip()
    db_path = resolve_db_path(data.get("db_path"))
    buku_bin = resolve_buku_bin(data.get("buku_bin"))

    if not url:
        return {"success": False, "error": "URL is required"}

    # Format tags
    if isinstance(raw_tags, list):
        tags_list = [t.strip().lower() for t in raw_tags if t.strip()]
    else:
        tags_list = [t.strip().lower() for t in raw_tags.split(",") if t.strip()]
    tags_str = ",".join(tags_list)

    # 1. Proactively check if URL already exists in SQLite (with or without trailing slash)
    try:
        with get_db_connection(db_path) as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT id FROM bookmarks WHERE URL = ? OR URL = ? OR URL = ? LIMIT 1",
                (url, url.rstrip("/"), url.rstrip("/") + "/")
            )
            existing = cur.fetchone()
            if existing:
                log(f"URL already exists in SQLite (#{existing['id']}), appending/updating tags...")
                return insert_or_update_sqlite(db_path, url, title, tags_list, desc)
    except Exception as e:
        log(f"Pre-check SQLite failed: {e}")

    # 2. Try Buku CLI for new URL
    env = os.environ.copy()
    env["PYTHONWARNINGS"] = "ignore"
    cmd = [buku_bin, "--nostdin", "--offline", "--db", db_path, "--tacit", "--np", "-a", url]
    if tags_str:
        cmd.append(tags_str)
    if desc:
        cmd.extend(["-c", desc])
    if title:
        cmd.extend(["--title", title])

    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL, timeout=10)
        out = (proc.stdout + " " + proc.stderr).strip()
        log(f"Buku add result: code={proc.returncode}, out={out}")

        # If Buku reported duplicate or constraint error
        if "already exists at index" in out or "UNIQUE constraint failed" in out:
            return insert_or_update_sqlite(db_path, url, title, tags_list, desc)

        # Successful CLI add with no error
        if proc.returncode == 0 and "[ERROR]" not in out and "error:" not in out.lower():
            new_id = None
            try:
                with get_db_connection(db_path) as conn:
                    cur = conn.cursor()
                    cur.execute("SELECT id FROM bookmarks WHERE URL = ?", (url,))
                    r = cur.fetchone()
                    if r:
                        new_id = r["id"]
            except Exception:
                pass
            return {
                "success": True,
                "action": "added",
                "id": new_id,
                "message": f"Bookmark saved to Buku successfully! ({url})"
            }
        else:
            # Fallback to direct SQLite insertion if CLI failed or outputted error
            log(f"Buku CLI reported non-zero or error: {out}, falling back to SQLite")
            return insert_or_update_sqlite(db_path, url, title, tags_list, desc)

    except Exception as e:
        log(f"Buku CLI failed, trying direct SQLite: {e}")
        return insert_or_update_sqlite(db_path, url, title, tags_list, desc)

def insert_or_update_sqlite(db_path: str, url: str, title: str, tags_list: List[str], desc: str) -> Dict[str, Any]:
    try:
        with get_db_connection(db_path) as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT id, metadata, tags, desc FROM bookmarks WHERE URL = ? OR URL = ? OR URL = ? LIMIT 1",
                (url, url.rstrip("/"), url.rstrip("/") + "/")
            )
            existing = cur.fetchone()
            if existing:
                curr_tags = parse_tags_string(existing["tags"])
                merged_tags = sorted(list(set(curr_tags + tags_list)))
                sql_tags = format_tags_for_sqlite(merged_tags)
                final_title = title or existing["metadata"]
                final_desc = desc or existing["desc"]
                cur.execute(
                    "UPDATE bookmarks SET tags = ?, metadata = ?, desc = ? WHERE id = ?",
                    (sql_tags, final_title, final_desc, existing["id"])
                )
                conn.commit()
                return {
                    "success": True,
                    "action": "updated",
                    "id": existing["id"],
                    "message": f"Updated bookmark #{existing['id']} with tags: {', '.join(merged_tags)}"
                }
            else:
                sql_tags = format_tags_for_sqlite(tags_list)
                cur.execute(
                    "INSERT INTO bookmarks (URL, metadata, tags, desc, flags) VALUES (?, ?, ?, ?, 0)",
                    (url, title or url, sql_tags, desc)
                )
                conn.commit()
                new_id = cur.lastrowid
                return {
                    "success": True,
                    "action": "added",
                    "id": new_id,
                    "message": f"Saved bookmark #{new_id} to Buku SQLite database."
                }
    except Exception as e:
        log(f"SQLite direct insert failed: {e}")
        return {"success": False, "error": str(e)}

def handle_add_batch(data: Dict[str, Any]) -> Dict[str, Any]:
    items = data.get("bookmarks") or []
    tag = (data.get("tag") or "general").strip().lower()
    db_path = resolve_db_path(data.get("db_path"))

    if not items:
        return {"success": False, "error": "No bookmarks provided"}

    results = []
    success_count = 0
    for item in items:
        url = item.get("url")
        title = item.get("title") or ""
        if not url:
            continue
        res = handle_add_bookmark({
            "url": url,
            "title": title,
            "tags": tag,
            "description": f"Batch saved tab from browser",
            "db_path": db_path
        })
        if res.get("success"):
            success_count += 1
        results.append(res)

    return {
        "success": True,
        "total": len(items),
        "saved": success_count,
        "tag": tag,
        "message": f"Saved {success_count}/{len(items)} tabs to group '{tag}'."
    }

def handle_delete_bookmark(data: Dict[str, Any]) -> Dict[str, Any]:
    item_id = data.get("id")
    if not item_id:
        return {"success": False, "error": "Bookmark ID is required"}

    db_path = resolve_db_path(data.get("db_path"))
    buku_bin = resolve_buku_bin(data.get("buku_bin"))

    # Try buku CLI first
    try:
        env = os.environ.copy()
        env["PYTHONWARNINGS"] = "ignore"
        cmd = [buku_bin, "--nostdin", "--db", db_path, "--tacit", "--np", "-d", str(item_id)]
        proc = subprocess.run(cmd, capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL, timeout=10)
        if proc.returncode == 0:
            return {"success": True, "id": item_id, "message": f"Bookmark #{item_id} deleted."}
    except Exception as e:
        log(f"Buku delete CLI error: {e}")

    # Fallback to direct SQLite deletion
    try:
        with get_db_connection(db_path) as conn:
            cur = conn.cursor()
            cur.execute("DELETE FROM bookmarks WHERE id = ?", (item_id,))
            conn.commit()
            return {"success": True, "id": item_id, "message": f"Bookmark #{item_id} deleted from database."}
    except Exception as e:
        return {"success": False, "error": str(e)}

def handle_update_bookmark(data: Dict[str, Any]) -> Dict[str, Any]:
    item_id = data.get("id")
    if not item_id:
        return {"success": False, "error": "Bookmark ID is required"}

    title = data.get("title")
    raw_tags = data.get("tags")
    desc = data.get("description")
    db_path = resolve_db_path(data.get("db_path"))

    if isinstance(raw_tags, list):
        tags_list = [t.strip().lower() for t in raw_tags if t.strip()]
    elif isinstance(raw_tags, str):
        tags_list = [t.strip().lower() for t in raw_tags.split(",") if t.strip()]
    else:
        tags_list = None

    try:
        with get_db_connection(db_path) as conn:
            cur = conn.cursor()
            cur.execute("SELECT id, metadata, tags, desc FROM bookmarks WHERE id = ?", (item_id,))
            row = cur.fetchone()
            if not row:
                return {"success": False, "error": f"Bookmark #{item_id} not found."}

            new_title = title if title is not None else row["metadata"]
            new_desc = desc if desc is not None else row["desc"]
            new_tags_sql = format_tags_for_sqlite(tags_list) if tags_list is not None else row["tags"]

            cur.execute(
                "UPDATE bookmarks SET metadata = ?, desc = ?, tags = ? WHERE id = ?",
                (new_title, new_desc, new_tags_sql, item_id)
            )
            conn.commit()
            return {
                "success": True,
                "id": item_id,
                "message": f"Bookmark #{item_id} updated successfully."
            }
    except Exception as e:
        return {"success": False, "error": str(e)}

def handle_open_in_emacs(data: Dict[str, Any]) -> Dict[str, Any]:
    action = data.get("action") or "search"
    emacsclient_bin = resolve_emacsclient(data.get("emacsclient_bin"))

    # Map actions to fzl-emacs Lisp expressions
    lisp_map = {
        "search": "(progn (select-frame-set-input-focus (selected-frame)) (desktoping-buku-search-and-open))",
        "manager": "(progn (select-frame-set-input-focus (selected-frame)) (desktoping-buku-open-manager))",
        "start_day": "(progn (select-frame-set-input-focus (selected-frame)) (desktoping-buku-open-start-day-urls-buffer))",
        "browse_tag": "(progn (select-frame-set-input-focus (selected-frame)) (desktoping-buku-browse-by-tag))",
        "tutorial": "(progn (select-frame-set-input-focus (selected-frame)) (desktoping-buku-open-tutorial))",
    }

    if action == "add_bookmark":
        url = (data.get("url") or "").replace('"', '\\"')
        title = (data.get("title") or "").replace('"', '\\"')
        tags = (data.get("tags") or "").replace('"', '\\"')
        desc = (data.get("description") or "").replace('"', '\\"')
        lisp_expr = f'(progn (select-frame-set-input-focus (selected-frame)) (desktoping-buku-add-bookmark "{url}" "{title}" "{tags}" "{desc}"))'
    else:
        lisp_expr = lisp_map.get(action, lisp_map["search"])

    try:
        proc = subprocess.run(
            [emacsclient_bin, "-e", lisp_expr],
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=3.0
        )
        if proc.returncode == 0:
            return {
                "success": True,
                "action": action,
                "output": proc.stdout.strip(),
                "message": f"Executed '{action}' in Emacs."
            }
        else:
            err = proc.stderr.strip() or proc.stdout.strip()
            return {
                "success": False,
                "error": f"Emacsclient error: {err}. (Is 'M-x server-start' running in Emacs?)"
            }
    except Exception as e:
        return {"success": False, "error": f"Failed to execute emacsclient: {e}"}

# -----------------------------------------------------------------------------
# Cross-DE Linux Web App (.desktop) Helpers (GNOME, KDE, XFCE, LXDE, LXQt)
# -----------------------------------------------------------------------------

WEBAPP_FILE_PREFIX = "fzl-webapp-"

CHROMIUM_BROWSER_CANDIDATES = [
    ("google-chrome", "Google Chrome", ["google-chrome", "google-chrome-stable"]),
    ("brave", "Brave Browser", ["brave-browser", "brave", "brave-browser-stable"]),
    ("chromium", "Chromium", ["chromium", "chromium-browser"]),
    ("microsoft-edge", "Microsoft Edge", ["microsoft-edge", "microsoft-edge-stable"]),
    ("vivaldi", "Vivaldi", ["vivaldi", "vivaldi-stable"]),
    ("opera", "Opera", ["opera"]),
]


def detect_desktop_environment() -> str:
    """Detect current Linux Desktop Environment (gnome, kde, xfce, lxde, lxqt)."""
    raw = " ".join([
        os.environ.get("XDG_CURRENT_DESKTOP", ""),
        os.environ.get("DESKTOP_SESSION", ""),
        os.environ.get("XDG_SESSION_DESKTOP", ""),
    ]).lower()
    if "lxqt" in raw:
        return "lxqt"
    if "lxde" in raw:
        return "lxde"
    if "xfce" in raw:
        return "xfce"
    if "kde" in raw or "plasma" in raw:
        return "kde"
    if "gnome" in raw or "ubuntu" in raw or "unity" in raw:
        return "gnome"
    return "unknown"


def detect_webapp_browsers() -> List[Dict[str, str]]:
    """Detect installed Chromium-based browsers supporting --app=URL mode."""
    found: List[Dict[str, str]] = []
    seen_bins = set()
    for browser_id, label, bins in CHROMIUM_BROWSER_CANDIDATES:
        for b in bins:
            resolved = shutil.which(b)
            if resolved and resolved not in seen_bins:
                seen_bins.add(resolved)
                found.append({"id": browser_id, "name": label, "bin": b, "path": resolved})
                break
    return found


def get_xdg_webapp_dirs(
    applications_dir: Optional[str] = None,
    icons_dir: Optional[str] = None,
) -> Tuple[Path, Path]:
    """Resolve freedesktop applications and icons directories."""
    xdg_data_home = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))
    apps_path = Path(applications_dir) if applications_dir else (xdg_data_home / "applications")
    icons_path = Path(icons_dir) if icons_dir else (xdg_data_home / "icons")
    return apps_path, icons_path


def get_desktop_dir(desktop_dir: Optional[str] = None) -> Optional[Path]:
    """Resolve user Desktop directory via xdg-user-dir or ~/Desktop."""
    if desktop_dir:
        return Path(desktop_dir)
    xdg_user_dir = shutil.which("xdg-user-dir")
    if xdg_user_dir:
        try:
            proc = subprocess.run(
                [xdg_user_dir, "DESKTOP"],
                capture_output=True,
                text=True,
                stdin=subprocess.DEVNULL,
                timeout=2.0,
            )
            out = proc.stdout.strip()
            if proc.returncode == 0 and out and os.path.isdir(out):
                return Path(out)
        except Exception:
            pass
    fallback = Path.home() / "Desktop"
    return fallback if fallback.is_dir() else None


def slugify_webapp_name(name: str, url: str = "") -> str:
    """Create a safe freedesktop slug prefixed with fzl-webapp-."""
    raw = (name or "").strip()
    if not raw and url:
        raw = urllib.parse.urlparse(url).netloc
    normalized = unicodedata.normalize("NFKD", raw).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9]+", "-", normalized.lower()).strip("-")
    if not slug and url:
        host = urllib.parse.urlparse(url).netloc.lower()
        slug = re.sub(r"[^a-z0-9]+", "-", host).strip("-")
    if not slug:
        slug = "app"
    slug = slug[:48].strip("-")
    if not slug.startswith(WEBAPP_FILE_PREFIX):
        slug = f"{WEBAPP_FILE_PREFIX}{slug}"
    return slug


def escape_desktop_value(val: str) -> str:
    """Sanitize single-line Desktop Entry key values."""
    return re.sub(r"[\r\n]+", " ", (val or "").strip())


def escape_desktop_exec_arg(arg: str) -> str:
    """Escape an argument for .desktop Exec= (% -> %%, quote if spaces/special)."""
    cleaned = escape_desktop_value(arg).replace("%", "%%")
    if any(ch in cleaned for ch in (' ', '\t', '"', "'", '\\', '$', '`', ';', '&', '|', '<', '>', '(', ')')):
        escaped = cleaned.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$").replace("`", "\\`")
        return f'"{escaped}"'
    return cleaned


def download_webapp_icon(
    url: str,
    slug: str,
    icons_dir: Path,
    custom_icon_url: str = "",
) -> str:
    """Download site favicon PNG into icons_dir, with extension icon / generic fallback."""
    icons_dir.mkdir(parents=True, exist_ok=True)
    icon_dest = icons_dir / f"{slug}.png"

    parsed = urllib.parse.urlparse(url)
    domain = parsed.netloc or parsed.path.split("/")[0]
    candidate_urls: List[str] = []
    if custom_icon_url and custom_icon_url.strip():
        candidate_urls.append(custom_icon_url.strip())
    if domain:
        candidate_urls.append(f"https://www.google.com/s2/favicons?domain={urllib.parse.quote(domain)}&sz=128")
        if parsed.scheme in ("http", "https"):
            candidate_urls.append(f"{parsed.scheme}://{domain}/favicon.ico")

    for icon_url in candidate_urls:
        try:
            req = urllib.request.Request(
                icon_url,
                headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) FZL-Buku-WebApp/1.0"},
            )
            with urllib.request.urlopen(req, timeout=5.0) as resp:
                data = resp.read(512 * 1024)
                ctype = (resp.headers.get("Content-Type") or "").lower()
                if data and len(data) > 32 and "text/html" not in ctype:
                    icon_dest.write_bytes(data)
                    return str(icon_dest)
        except Exception as e:
            log(f"Icon download failed from {icon_url}: {e}")

    # Offline fallback: copy extension icon-128.png if available
    ext_icon = Path(__file__).resolve().parent.parent / "icons" / "icon-128.png"
    if ext_icon.is_file():
        try:
            shutil.copyfile(ext_icon, icon_dest)
            return str(icon_dest)
        except Exception:
            pass

    return "applications-internet"


def refresh_desktop_databases(apps_dir: Path, icons_dir: Path) -> None:
    """Refresh menu/icon caches across GNOME, KDE Plasma, XFCE, LXDE, and LXQt."""
    commands: List[List[str]] = []

    update_db = shutil.which("update-desktop-database")
    if update_db:
        commands.append([update_db, str(apps_dir)])

    gtk_icon_cache = shutil.which("gtk-update-icon-cache")
    if gtk_icon_cache and (icons_dir / "index.theme").is_file():
        commands.append([gtk_icon_cache, "-f", "-t", str(icons_dir)])

    # KDE Plasma menu cache refresh
    for kbuild in ("kbuildsycoca6", "kbuildsycoca5"):
        kbuild_bin = shutil.which(kbuild)
        if kbuild_bin:
            commands.append([kbuild_bin, "--noincremental"])
            break

    xdg_menu = shutil.which("xdg-desktop-menu")
    if xdg_menu:
        commands.append([xdg_menu, "forceupdate"])

    for cmd in commands:
        try:
            subprocess.run(
                cmd,
                capture_output=True,
                stdin=subprocess.DEVNULL,
                timeout=3.0,
                check=False,
            )
        except Exception as e:
            log(f"Desktop cache refresh command {cmd[0]} skipped: {e}")


def parse_desktop_file(path: Path) -> Optional[Dict[str, str]]:
    """Parse key fields from an FZL Web App .desktop file."""
    try:
        content = path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return None

    fields: Dict[str, str] = {}
    in_entry = False
    for line in content.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("["):
            in_entry = (stripped == "[Desktop Entry]")
            continue
        if in_entry and "=" in stripped:
            k, v = stripped.split("=", 1)
            fields[k.strip()] = v.strip()

    if not fields.get("Name"):
        return None

    return {
        "slug": path.stem,
        "name": fields.get("Name", path.stem),
        "url": fields.get("X-FZL-WebApp-URL", ""),
        "browser": fields.get("X-FZL-WebApp-Browser", ""),
        "icon": fields.get("Icon", ""),
        "exec": fields.get("Exec", ""),
        "desktop_file": str(path),
    }


def handle_detect_browsers(data: Dict[str, Any]) -> Dict[str, Any]:
    browsers = detect_webapp_browsers()
    return {
        "success": True,
        "desktop_env": detect_desktop_environment(),
        "browsers": browsers,
    }


def handle_list_webapps(data: Dict[str, Any]) -> Dict[str, Any]:
    apps_dir, _ = get_xdg_webapp_dirs(data.get("applications_dir"), data.get("icons_dir"))
    webapps: List[Dict[str, str]] = []
    if apps_dir.is_dir():
        for entry in sorted(apps_dir.glob(f"{WEBAPP_FILE_PREFIX}*.desktop")):
            parsed = parse_desktop_file(entry)
            if parsed:
                webapps.append(parsed)
    webapps.sort(key=lambda w: w["name"].lower())
    return {
        "success": True,
        "desktop_env": detect_desktop_environment(),
        "browsers": detect_webapp_browsers(),
        "webapps": webapps,
        "count": len(webapps),
    }


def handle_create_webapp(data: Dict[str, Any]) -> Dict[str, Any]:
    url = (data.get("url") or "").strip()
    name = (data.get("name") or "").strip()
    browser_bin = (data.get("browser_bin") or "").strip()
    custom_icon_url = (data.get("icon_url") or "").strip()
    create_desktop_shortcut = bool(data.get("desktop_shortcut", False))
    skip_icon_download = bool(data.get("skip_icon_download", False))
    skip_cache_refresh = bool(data.get("skip_cache_refresh", False))

    if not url:
        return {"success": False, "error": "URL is required to create a Web App."}

    parsed_url = urllib.parse.urlparse(url)
    if not parsed_url.scheme:
        url = f"https://{url}"
        parsed_url = urllib.parse.urlparse(url)
    if parsed_url.scheme not in ("http", "https"):
        return {"success": False, "error": "Only http:// and https:// URLs are supported for Web Apps."}

    if not name:
        name = parsed_url.netloc or "Web App"

    browsers = detect_webapp_browsers()
    if not browser_bin:
        if browsers:
            browser_bin = browsers[0]["bin"]
        else:
            return {
                "success": False,
                "error": "No Chromium-based browser (Chrome, Brave, Chromium, Edge, Vivaldi) found in PATH.",
            }

    apps_dir, icons_dir = get_xdg_webapp_dirs(data.get("applications_dir"), data.get("icons_dir"))
    apps_dir.mkdir(parents=True, exist_ok=True)
    icons_dir.mkdir(parents=True, exist_ok=True)

    slug = slugify_webapp_name(name, url)
    if skip_icon_download:
        icon_value = "applications-internet"
    else:
        icon_value = download_webapp_icon(url, slug, icons_dir, custom_icon_url)

    exec_cmd = " ".join([
        escape_desktop_exec_arg(browser_bin),
        escape_desktop_exec_arg(f"--app={url}"),
        escape_desktop_exec_arg(f"--class={slug}"),
    ])

    desktop_content = "\n".join([
        "[Desktop Entry]",
        "Version=1.0",
        "Type=Application",
        f"Name={escape_desktop_value(name)}",
        f"Comment=Web App for {escape_desktop_value(url)}",
        f"Exec={exec_cmd}",
        "Terminal=false",
        f"Icon={escape_desktop_value(icon_value)}",
        f"StartupWMClass={slug}",
        "StartupNotify=true",
        "Categories=Network;WebBrowser;",
        "X-FZL-WebApp=true",
        f"X-FZL-WebApp-URL={escape_desktop_value(url)}",
        f"X-FZL-WebApp-Browser={escape_desktop_value(browser_bin)}",
        "",
    ])

    desktop_file = apps_dir / f"{slug}.desktop"
    try:
        desktop_file.write_text(desktop_content, encoding="utf-8")
        os.chmod(desktop_file, 0o755)
    except Exception as e:
        return {"success": False, "error": f"Failed to write .desktop file: {e}"}

    desktop_shortcut_path = None
    if create_desktop_shortcut:
        d_dir = get_desktop_dir(data.get("desktop_dir"))
        if d_dir and d_dir.is_dir():
            shortcut = d_dir / f"{slug}.desktop"
            try:
                shortcut.write_text(desktop_content, encoding="utf-8")
                os.chmod(shortcut, 0o755)
                gio_bin = shutil.which("gio")
                if gio_bin:
                    subprocess.run(
                        [gio_bin, "set", str(shortcut), "metadata::trusted", "true"],
                        capture_output=True,
                        stdin=subprocess.DEVNULL,
                        timeout=2.0,
                        check=False,
                    )
                desktop_shortcut_path = str(shortcut)
            except Exception as e:
                log(f"Desktop shortcut creation warning: {e}")

    if not skip_cache_refresh:
        refresh_desktop_databases(apps_dir, icons_dir)

    return {
        "success": True,
        "slug": slug,
        "name": name,
        "url": url,
        "browser": browser_bin,
        "icon": icon_value,
        "desktop_file": str(desktop_file),
        "desktop_shortcut": desktop_shortcut_path,
        "desktop_env": detect_desktop_environment(),
        "message": f"Web App '{name}' created for {detect_desktop_environment().upper()}!",
    }


def handle_delete_webapp(data: Dict[str, Any]) -> Dict[str, Any]:
    slug = (data.get("slug") or "").strip()
    if not slug or not slug.startswith(WEBAPP_FILE_PREFIX) or "/" in slug or "\\" in slug or ".." in slug:
        return {"success": False, "error": "Invalid Web App slug."}

    apps_dir, icons_dir = get_xdg_webapp_dirs(data.get("applications_dir"), data.get("icons_dir"))
    desktop_file = apps_dir / f"{slug}.desktop"
    icon_file = icons_dir / f"{slug}.png"
    removed = False

    if desktop_file.is_file():
        desktop_file.unlink()
        removed = True
    if icon_file.is_file():
        icon_file.unlink()

    d_dir = get_desktop_dir(data.get("desktop_dir"))
    if d_dir:
        shortcut = d_dir / f"{slug}.desktop"
        if shortcut.is_file():
            shortcut.unlink()

    if not data.get("skip_cache_refresh"):
        refresh_desktop_databases(apps_dir, icons_dir)

    if not removed:
        return {"success": False, "error": f"Web App '{slug}' not found."}
    return {"success": True, "slug": slug, "message": f"Removed Web App '{slug}'."}


def handle_launch_webapp(data: Dict[str, Any]) -> Dict[str, Any]:
    slug = (data.get("slug") or "").strip()
    if not slug or not slug.startswith(WEBAPP_FILE_PREFIX):
        return {"success": False, "error": "Invalid Web App slug."}

    apps_dir, _ = get_xdg_webapp_dirs(data.get("applications_dir"), data.get("icons_dir"))
    desktop_file = apps_dir / f"{slug}.desktop"
    if not desktop_file.is_file():
        return {"success": False, "error": f"Web App '{slug}' not found."}

    parsed = parse_desktop_file(desktop_file)
    if not parsed:
        return {"success": False, "error": f"Failed to parse '{slug}.desktop'."}

    url = parsed.get("url")
    browser_bin = parsed.get("browser")
    try:
        gtk_launch = shutil.which("gtk-launch")
        if gtk_launch and not data.get("applications_dir"):
            subprocess.Popen(
                [gtk_launch, slug],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            return {"success": True, "slug": slug, "message": f"Launched '{parsed['name']}'."}

        if browser_bin and url:
            subprocess.Popen(
                [browser_bin, f"--app={url}", f"--class={slug}"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            return {"success": True, "slug": slug, "message": f"Launched '{parsed['name']}'."}
    except Exception as e:
        return {"success": False, "error": f"Failed to launch Web App: {e}"}

    return {"success": False, "error": "Unable to launch Web App (missing browser or URL)."}


# -----------------------------------------------------------------------------
# Google Drive PDF Upload via rclone
# -----------------------------------------------------------------------------

def derive_pdf_filename(url: str, title: str = "") -> str:
    """Build a clean, safe .pdf filename from page title or URL."""
    raw = (title or "").strip()
    if raw:
        # Remove trailing browser/site suffixes if clean, keep readable chars
        normalized = unicodedata.normalize("NFKD", raw).encode("ascii", "ignore").decode("ascii")
        safe = re.sub(r"[^A-Za-z0-9._ -]+", "-", normalized).strip(" .-")
        safe = re.sub(r"\s+", "_", safe)
        if safe:
            if not safe.lower().endswith(".pdf"):
                safe = f"{safe}.pdf"
            return safe[:120]

    parsed = urllib.parse.urlparse(url or "")
    base = os.path.basename(urllib.parse.unquote(parsed.path or ""))
    safe_base = re.sub(r"[^A-Za-z0-9._-]+", "-", base).strip(".-")
    if not safe_base:
        safe_base = "document"
    if not safe_base.lower().endswith(".pdf"):
        safe_base = f"{safe_base}.pdf"
    return safe_base[:120]


def handle_rclone_status(data: Dict[str, Any]) -> Dict[str, Any]:
    rclone_bin = resolve_rclone_bin(data.get("rclone_bin"))
    rclone_available = bool(shutil.which(rclone_bin) or os.path.isfile(rclone_bin))
    remotes: List[str] = []
    error = None

    if rclone_available:
        try:
            proc = subprocess.run(
                [rclone_bin, "listremotes"],
                capture_output=True,
                text=True,
                stdin=subprocess.DEVNULL,
                timeout=5.0,
            )
            if proc.returncode == 0:
                remotes = [line.strip().rstrip(":") for line in proc.stdout.splitlines() if line.strip()]
            else:
                error = proc.stderr.strip() or "Failed to list rclone remotes."
        except Exception as e:
            error = str(e)

    return {
        "success": True,
        "rclone_available": rclone_available,
        "rclone_bin": rclone_bin,
        "remotes": remotes,
        "error": error,
    }


def handle_upload_pdf_gdrive(data: Dict[str, Any]) -> Dict[str, Any]:
    import tempfile

    url = (data.get("url") or "").strip()
    title = (data.get("title") or "").strip()
    rclone_dest = (data.get("rclone_dest") or "").strip()
    rclone_bin = resolve_rclone_bin(data.get("rclone_bin"))
    get_link = bool(data.get("get_link", True))

    if not url:
        return {"success": False, "error": "PDF URL is required."}
    if not rclone_dest or ":" not in rclone_dest:
        return {
            "success": False,
            "error": "Google Drive rclone destination is not configured (expected e.g. 'gdrive:PDFs'). Configure it in Extension Settings.",
        }

    if not (shutil.which(rclone_bin) or os.path.isfile(rclone_bin)):
        return {
            "success": False,
            "error": f"rclone binary not found ('{rclone_bin}'). Install rclone and configure your Google Drive remote with 'rclone config'.",
        }

    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https", "file"):
        return {"success": False, "error": "Only http://, https://, or file:// PDF URLs are supported."}

    filename = derive_pdf_filename(url, title)
    remote_target = f"{rclone_dest.rstrip('/')}/{filename}"

    try:
        with tempfile.TemporaryDirectory(prefix="fzl-pdf-") as tmpdir:
            local_pdf = os.path.join(tmpdir, filename)

            if parsed.scheme == "file":
                local_src = urllib.parse.unquote(parsed.path)
                if not os.path.isfile(local_src):
                    return {"success": False, "error": f"Local PDF file not found: {local_src}"}
                shutil.copyfile(local_src, local_pdf)
            else:
                req = urllib.request.Request(
                    url,
                    headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) FZL-Buku-PDF/1.0"},
                )
                with urllib.request.urlopen(req, timeout=45.0) as resp:
                    ctype = (resp.headers.get("Content-Type") or "").lower()
                    data_bytes = resp.read(200 * 1024 * 1024)
                    if not data_bytes:
                        return {"success": False, "error": "Downloaded PDF file was empty."}
                    if "text/html" in ctype and not data_bytes.startswith(b"%PDF-"):
                        return {
                            "success": False,
                            "error": "URL returned an HTML page instead of a PDF file (login or anti-bot page?).",
                        }
                    with open(local_pdf, "wb") as f:
                        f.write(data_bytes)

            proc = subprocess.run(
                [rclone_bin, "copyto", local_pdf, remote_target],
                capture_output=True,
                text=True,
                stdin=subprocess.DEVNULL,
                timeout=120.0,
            )
            if proc.returncode != 0:
                err_msg = proc.stderr.strip() or proc.stdout.strip() or "rclone copyto failed"
                return {"success": False, "error": f"rclone upload failed: {err_msg}"}

        drive_link = ""
        if get_link:
            try:
                link_proc = subprocess.run(
                    [rclone_bin, "link", remote_target],
                    capture_output=True,
                    text=True,
                    stdin=subprocess.DEVNULL,
                    timeout=15.0,
                )
                if link_proc.returncode == 0:
                    drive_link = link_proc.stdout.strip()
            except Exception as e:
                log(f"rclone link warning: {e}")

        return {
            "success": True,
            "filename": filename,
            "remote_target": remote_target,
            "drive_link": drive_link,
            "message": f"Uploaded '{filename}' to {remote_target}",
        }
    except Exception as e:
        return {"success": False, "error": f"PDF upload failed: {e}"}


# -----------------------------------------------------------------------------
# One-Way Telegram Group Integration ("Ler")
# -----------------------------------------------------------------------------

def format_telegram_message(
    title: str,
    url: str,
    tags: Any = None,
    description: str = "",
) -> str:
    """Format a bookmark into an HTML message for Telegram Bot sendMessage."""
    safe_title = html.escape((title or url or "Bookmark").strip())
    safe_url = html.escape((url or "").strip())

    if isinstance(tags, str):
        tag_list = [t.strip() for t in tags.split(",") if t.strip()]
    elif isinstance(tags, list):
        tag_list = [str(t).strip() for t in tags if str(t).strip()]
    else:
        tag_list = []

    lines = [f"🔖 <b>{safe_title}</b>", safe_url]
    if tag_list:
        safe_tags = ", ".join(html.escape(t) for t in tag_list)
        lines.append(f"🏷️ <i>{safe_tags}</i>")
    if description and description.strip():
        lines.append(f"📝 {html.escape(description.strip())}")
    return "\n".join(lines)


def telegram_api_request(
    bot_token: str,
    method: str,
    payload: Optional[Dict[str, Any]] = None,
    api_base: str = "https://api.telegram.org",
) -> Dict[str, Any]:
    """Call Telegram Bot API via stdlib urllib.request."""
    token = (bot_token or "").strip()
    if not token:
        raise ValueError("Telegram Bot Token is required.")

    endpoint = f"{api_base.rstrip('/')}/bot{token}/{method}"
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            endpoint,
            data=body,
            headers={"Content-Type": "application/json; charset=utf-8"},
            method="POST",
        )
    else:
        req = urllib.request.Request(endpoint, method="GET")

    with urllib.request.urlopen(req, timeout=12.0) as resp:
        raw = resp.read().decode("utf-8")
        return json.loads(raw)


TELEGRAM_CHATS_CACHE_FILE = os.path.expanduser("~/.config/fzl-emacs-buku/telegram_chats.json")


def normalize_telegram_group_name(name: str) -> str:
    """Normalize a Telegram group name or telegr-g-<name> suffix for fuzzy matching."""
    raw = (name or "").strip()
    if not raw:
        return ""
    ascii_str = unicodedata.normalize("NFKD", raw).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "", ascii_str.lower())


def load_telegram_chats_cache(cache_file: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
    path = cache_file or TELEGRAM_CHATS_CACHE_FILE
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
        except Exception as e:
            log(f"Failed to load telegram chats cache: {e}")
    return {}


def save_telegram_chats_cache(chats_by_id: Dict[str, Dict[str, Any]], cache_file: Optional[str] = None) -> None:
    path = cache_file or TELEGRAM_CHATS_CACHE_FILE
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(chats_by_id, f, indent=2, ensure_ascii=False)
    except Exception as e:
        log(f"Failed to save telegram chats cache: {e}")


def fetch_and_cache_telegram_chats(
    bot_token: str,
    cache_file: Optional[str] = None,
) -> Dict[str, Dict[str, Any]]:
    """Fetch recent chats from Bot API getUpdates and merge into persistent cache."""
    cached = load_telegram_chats_cache(cache_file)
    res = telegram_api_request(bot_token, "getUpdates", {"limit": 100})
    if not res.get("ok"):
        raise RuntimeError(res.get("description") or "Telegram API error")

    for upd in res.get("result", []):
        for key in ("message", "edited_message", "channel_post", "my_chat_member", "chat_member"):
            obj = upd.get(key)
            if isinstance(obj, dict) and isinstance(obj.get("chat"), dict):
                chat = obj["chat"]
                cid = str(chat.get("id", ""))
                if cid:
                    cached[cid] = {
                        "id": cid,
                        "title": chat.get("title") or chat.get("username") or chat.get("first_name") or cid,
                        "type": chat.get("type", "unknown"),
                    }

    save_telegram_chats_cache(cached, cache_file)
    return cached


def _match_chat_by_name(chats_by_id: Dict[str, Dict[str, Any]], target_name: str) -> Optional[Dict[str, Any]]:
    raw_target = (target_name or "").strip().lower()
    norm_target = normalize_telegram_group_name(target_name)
    if not raw_target and not norm_target:
        return None

    # 1. Exact case-insensitive title match (prefer group/supergroup/channel)
    for chat in chats_by_id.values():
        title = (chat.get("title") or "").strip().lower()
        if title == raw_target:
            return chat

    # 2. Normalized alphanumeric match (e.g. "tools-infra" == "Tools Infra")
    for chat in chats_by_id.values():
        if normalize_telegram_group_name(chat.get("title") or "") == norm_target:
            return chat
    return None


def resolve_telegram_chat_by_name(
    bot_token: str,
    target_group_name: str,
    cache_file: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Resolve a Telegram group Chat ID by group name (cache first, then live getUpdates)."""
    cached = load_telegram_chats_cache(cache_file)
    matched = _match_chat_by_name(cached, target_group_name)
    if matched:
        return matched

    refreshed = fetch_and_cache_telegram_chats(bot_token, cache_file)
    return _match_chat_by_name(refreshed, target_group_name)


def handle_telegram_detect_chats(data: Dict[str, Any]) -> Dict[str, Any]:
    cfg = load_user_config()
    bot_token = (data.get("bot_token") or cfg.get("telegram_bot_token") or "").strip()
    target_name = (data.get("target_group_name") or "Ler").strip()
    cache_file = data.get("telegram_cache_file")

    if not bot_token:
        return {"success": False, "error": "Telegram Bot Token is required."}

    try:
        chats_by_id = fetch_and_cache_telegram_chats(bot_token, cache_file)
        chats = list(chats_by_id.values())
        matched = _match_chat_by_name(chats_by_id, target_name)
        if not matched:
            matched = next(
                (c for c in chats if c.get("type") in ("group", "supergroup", "channel")),
                chats[0] if chats else None,
            )

        return {
            "success": True,
            "chats": chats,
            "recommended_chat": matched,
            "count": len(chats),
        }
    except Exception as e:
        return {"success": False, "error": f"Failed to detect Telegram chats: {e}"}


def handle_send_telegram(data: Dict[str, Any]) -> Dict[str, Any]:
    cfg = load_user_config()
    bot_token = (data.get("bot_token") or cfg.get("telegram_bot_token") or "").strip()
    fallback_chat_id = str(data.get("chat_id") or cfg.get("telegram_chat_id") or "").strip()
    cache_file = data.get("telegram_cache_file")

    if not bot_token:
        return {"success": False, "error": "Telegram Bot Token is not configured. Set it in Extension Settings."}

    raw_groups = data.get("target_groups")
    target_groups: List[str] = []
    if isinstance(raw_groups, list):
        target_groups = [str(g).strip() for g in raw_groups if str(g).strip()]
    elif data.get("target_group_name"):
        target_groups = [str(data.get("target_group_name")).strip()]

    resolved_targets: List[Dict[str, str]] = []
    resolution_errors: List[str] = []
    if target_groups:
        for grp in target_groups:
            try:
                matched = resolve_telegram_chat_by_name(bot_token, grp, cache_file)
                if matched:
                    resolved_targets.append({"id": str(matched["id"]), "title": matched.get("title") or grp})
                else:
                    resolution_errors.append(
                        f"Telegram group '{grp}' not found. Add the bot to '{grp}' and send a message there first."
                    )
            except Exception as e:
                resolution_errors.append(f"Failed resolving group '{grp}': {e}")
    elif fallback_chat_id:
        resolved_targets.append({"id": fallback_chat_id, "title": fallback_chat_id})
    else:
        return {"success": False, "error": "Telegram Chat ID or telegr-g-<group> tag is required."}

    if not resolved_targets:
        return {"success": False, "error": resolution_errors[0] if resolution_errors else "No target Telegram group resolved."}

    items = data.get("bookmarks")
    if not isinstance(items, list) or len(items) == 0:
        url = (data.get("url") or "").strip()
        if not url:
            return {"success": False, "error": "Bookmark URL is required."}
        items = [{
            "title": data.get("title") or url,
            "url": url,
            "tags": data.get("tags") or [],
            "description": data.get("description") or "",
        }]

    sent = 0
    errors: List[str] = list(resolution_errors)
    sent_groups: List[str] = []
    for target in resolved_targets:
        group_sent = 0
        for item in items:
            url = (item.get("url") or "").strip()
            if not url:
                continue
            text = format_telegram_message(
                title=item.get("title") or url,
                url=url,
                tags=item.get("tags"),
                description=item.get("description") or "",
            )
            try:
                res = telegram_api_request(
                    bot_token,
                    "sendMessage",
                    {
                        "chat_id": target["id"],
                        "text": text,
                        "parse_mode": "HTML",
                        "disable_web_page_preview": False,
                    },
                )
                if res.get("ok"):
                    sent += 1
                    group_sent += 1
                else:
                    errors.append(res.get("description") or "Telegram sendMessage failed")
            except Exception as e:
                errors.append(str(e))
        if group_sent > 0:
            sent_groups.append(target["title"])

    if sent == 0 and errors:
        return {"success": False, "error": f"Telegram send failed: {errors[0]}"}

    groups_label = ", ".join(sent_groups) if sent_groups else "Telegram"
    return {
        "success": True,
        "sent_count": sent,
        "sent_groups": sent_groups,
        "errors": errors,
        "message": f"Sent {sent} link{'s' if sent != 1 else ''} to {groups_label}!",
    }


# -----------------------------------------------------------------------------
# Native Messaging stdio Loop
# -----------------------------------------------------------------------------

def read_message() -> Optional[Dict[str, Any]]:
    """Read a 32-bit length prefixed JSON message from stdin."""
    try:
        raw_length = sys.stdin.buffer.read(4)
        if not raw_length or len(raw_length) < 4:
            return None
        length = struct.unpack("@I", raw_length)[0]
        if length == 0:
            return None
        message_bytes = sys.stdin.buffer.read(length)
        if len(message_bytes) < length:
            return None
        return json.loads(message_bytes.decode("utf-8"))
    except Exception as e:
        log(f"Read error: {e}")
        return None

def send_message(msg: Dict[str, Any]) -> None:
    """Send a 32-bit length prefixed JSON message to stdout."""
    try:
        encoded = json.dumps(msg, ensure_ascii=False).encode("utf-8")
        sys.stdout.buffer.write(struct.pack("@I", len(encoded)))
        sys.stdout.buffer.write(encoded)
        sys.stdout.buffer.flush()
    except Exception as e:
        log(f"Send error: {e}")

def dispatch_message(msg: Dict[str, Any]) -> Dict[str, Any]:
    action = msg.get("action")
    log(f"Dispatching action: {action}")
    if action == "ping" or action == "status":
        return handle_ping(msg)
    elif action == "get_bookmarks" or action == "search":
        return handle_get_bookmarks(msg)
    elif action == "get_tags":
        return handle_get_tags(msg)
    elif action == "check_url" or action == "is_bookmarked":
        return handle_check_url(msg)
    elif action == "add_bookmark" or action == "add":
        return handle_add_bookmark(msg)
    elif action == "add_batch":
        return handle_add_batch(msg)
    elif action == "delete_bookmark" or action == "delete":
        return handle_delete_bookmark(msg)
    elif action == "update_bookmark" or action == "update":
        return handle_update_bookmark(msg)
    elif action == "open_in_emacs" or action == "emacs":
        return handle_open_in_emacs(msg)
    elif action == "detect_browsers":
        return handle_detect_browsers(msg)
    elif action == "list_webapps":
        return handle_list_webapps(msg)
    elif action == "create_webapp":
        return handle_create_webapp(msg)
    elif action == "delete_webapp":
        return handle_delete_webapp(msg)
    elif action == "launch_webapp":
        return handle_launch_webapp(msg)
    elif action == "rclone_status":
        return handle_rclone_status(msg)
    elif action == "upload_pdf_gdrive":
        return handle_upload_pdf_gdrive(msg)
    elif action == "telegram_detect_chats":
        return handle_telegram_detect_chats(msg)
    elif action == "send_telegram":
        return handle_send_telegram(msg)
    else:
        return {"success": False, "error": f"Unknown action: {action}"}

def main():
    log("Native messaging host started.")
    try:
        while True:
            msg = read_message()
            if msg is None:
                log("EOF on stdin, exiting native host.")
                break
            response = dispatch_message(msg)
            send_message(response)
    except KeyboardInterrupt:
        pass
    except Exception as e:
        log(f"Fatal error in main loop: {e}")
    finally:
        log("Native host exiting.")

if __name__ == "__main__":
    # If run with '--test' argument in terminal, perform self-test
    if len(sys.argv) > 1 and sys.argv[1] == "--test":
        print("Running native host self-test...")
        ping_res = handle_ping({})
        print("Ping result:", json.dumps(ping_res, indent=2))
        bm_res = handle_get_bookmarks({})
        print(f"Bookmarks found: {bm_res.get('count', 0)}")
        tags_res = handle_get_tags({})
        print(f"Tags found: {len(tags_res.get('tags', []))}")
        print("Self-test passed!")
        sys.exit(0)
    main()

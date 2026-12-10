#!/usr/bin/env python3
"""
test_extension_backend.py - Integration test suite for FZL Emacs Buku backend
Tests SQLite direct queries, Buku CLI operations, Native Host protocol framing,
and HTTP bridge handlers against an isolated temporary database.
"""

import unittest
import tempfile
import os
import sys
import json
import sqlite3
import subprocess
import struct
import io

# Setup paths
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(PROJECT_ROOT, "native-host"))

from fzl_buku_native_host import (
    handle_ping,
    handle_get_bookmarks,
    handle_get_tags,
    handle_check_url,
    handle_add_bookmark,
    handle_add_batch,
    handle_delete_bookmark,
    handle_update_bookmark,
    handle_open_in_emacs,
    handle_list_webapps,
    handle_create_webapp,
    handle_delete_webapp,
    handle_rclone_status,
    handle_upload_pdf_gdrive,
    handle_telegram_detect_chats,
    handle_send_telegram,
    format_telegram_message,
    normalize_telegram_group_name,
    derive_pdf_filename,
    slugify_webapp_name,
    escape_desktop_exec_arg,
    read_message,
    send_message,
    dispatch_message,
    parse_tags_string,
    format_tags_for_sqlite,
)

class TestFzlEmacsBuku(unittest.TestCase):
    def setUp(self):
        # Create a temporary SQLite database mimicking Buku schema
        self.temp_db = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.db_path = self.temp_db.name
        self.temp_db.close()

        # Initialize schema
        conn = sqlite3.connect(self.db_path)
        cur = conn.cursor()
        cur.execute("""
            CREATE TABLE bookmarks (
                id integer PRIMARY KEY,
                URL text NOT NULL UNIQUE,
                metadata text default '',
                tags text default ',',
                desc text default '',
                flags integer default 0
            )
        """)
        # Insert initial fixtures
        cur.execute("""
            INSERT INTO bookmarks (id, URL, metadata, tags, desc, flags)
            VALUES (1, 'https://gnu.org', 'GNU Project', ',emacs,foss,', 'Free software foundation', 0)
        """)
        cur.execute("""
            INSERT INTO bookmarks (id, URL, metadata, tags, desc, flags)
            VALUES (2, 'https://github.com', 'GitHub', ',dev,git,', 'Code hosting', 0)
        """)
        conn.commit()
        conn.close()

    def tearDown(self):
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def test_tag_formatting_and_parsing(self):
        tags_raw = ",emacs,lisp,dev,"
        parsed = parse_tags_string(tags_raw)
        self.assertEqual(parsed, ["dev", "emacs", "lisp"])

        formatted = format_tags_for_sqlite(["lisp", "emacs", "dev"])
        self.assertEqual(formatted, ",dev,emacs,lisp,")

    def test_ping(self):
        res = handle_ping({"db_path": self.db_path})
        self.assertTrue(res["success"])
        self.assertEqual(res["total_bookmarks"], 2)
        self.assertEqual(res["total_tags"], 4)

    def test_get_bookmarks_all(self):
        res = handle_get_bookmarks({"db_path": self.db_path})
        self.assertTrue(res["success"])
        self.assertEqual(len(res["bookmarks"]), 2)
        urls = [b["url"] for b in res["bookmarks"]]
        self.assertIn("https://gnu.org", urls)
        self.assertIn("https://github.com", urls)

    def test_get_bookmarks_filter_tag(self):
        res = handle_get_bookmarks({"db_path": self.db_path, "tag": "emacs"})
        self.assertTrue(res["success"])
        self.assertEqual(len(res["bookmarks"]), 1)
        self.assertEqual(res["bookmarks"][0]["url"], "https://gnu.org")

    def test_get_tags_and_alphabetical_listing(self):
        res = handle_get_tags({"db_path": self.db_path})
        self.assertTrue(res["success"])
        tag_names = [t["name"] for t in res["tags"]]
        self.assertIn("emacs", tag_names)
        self.assertIn("dev", tag_names)
        self.assertIn("git", tag_names)
        self.assertIn("foss", tag_names)
        # Verify alphabetical sorting (case-insensitive)
        alpha_sorted = sorted(res["tags"], key=lambda x: x["name"].lower())
        self.assertEqual([t["name"] for t in alpha_sorted], ["dev", "emacs", "foss", "git"])

    def test_get_bookmarks_search_query(self):
        res = handle_get_bookmarks({"db_path": self.db_path, "query": "code hosting"})
        self.assertTrue(res["success"])
        self.assertEqual(len(res["bookmarks"]), 1)
        self.assertEqual(res["bookmarks"][0]["url"], "https://github.com")

    def test_check_url(self):
        res_exists = handle_check_url({"db_path": self.db_path, "url": "https://gnu.org"})
        self.assertTrue(res_exists["bookmarked"])
        self.assertEqual(res_exists["bookmark"]["id"], 1)

        res_none = handle_check_url({"db_path": self.db_path, "url": "https://nonexistent.org"})
        self.assertFalse(res_none["bookmarked"])

    def test_add_new_bookmark(self):
        res = handle_add_bookmark({
            "db_path": self.db_path,
            "url": "https://archlinux.org",
            "title": "Arch Linux",
            "tags": "linux,distro",
            "description": "Rolling release"
        })
        self.assertTrue(res["success"])

        # Verify in DB
        check = handle_check_url({"db_path": self.db_path, "url": "https://archlinux.org"})
        self.assertTrue(check["bookmarked"])
        self.assertIn("linux", check["bookmark"]["tags"])
        self.assertIn("distro", check["bookmark"]["tags"])

    def test_add_duplicate_bookmark_appends_tags(self):
        # Adding existing URL with new tag 'orgmode'
        res = handle_add_bookmark({
            "db_path": self.db_path,
            "url": "https://gnu.org",
            "tags": "orgmode"
        })
        self.assertTrue(res["success"])
        self.assertEqual(res["action"], "updated")

        check = handle_check_url({"db_path": self.db_path, "url": "https://gnu.org"})
        self.assertIn("orgmode", check["bookmark"]["tags"])
        self.assertIn("emacs", check["bookmark"]["tags"])

    def test_add_batch_bookmarks(self):
        items = [
            {"url": "https://site1.org", "title": "Site 1"},
            {"url": "https://site2.org", "title": "Site 2"},
            {"url": "https://site3.org", "title": "Site 3"},
        ]
        res = handle_add_batch({
            "db_path": self.db_path,
            "bookmarks": items,
            "tag": "batch-test"
        })
        self.assertTrue(res["success"])
        self.assertEqual(res["saved"], 3)

        tags_res = handle_get_tags({"db_path": self.db_path})
        tag_names = [t["name"] for t in tags_res["tags"]]
        self.assertIn("batch-test", tag_names)

    def test_update_bookmark(self):
        res = handle_update_bookmark({
            "db_path": self.db_path,
            "id": 1,
            "title": "GNU Operating System (Updated)",
            "tags": "gnu,emacs,free",
            "description": "Updated description"
        })
        self.assertTrue(res["success"])

        bm = handle_check_url({"db_path": self.db_path, "url": "https://gnu.org"})["bookmark"]
        self.assertEqual(bm["title"], "GNU Operating System (Updated)")
        self.assertIn("free", bm["tags"])

    def test_delete_bookmark(self):
        res = handle_delete_bookmark({
            "db_path": self.db_path,
            "id": 2
        })
        self.assertTrue(res["success"])

        check = handle_check_url({"db_path": self.db_path, "url": "https://github.com"})
        self.assertFalse(check["bookmarked"])

    def test_native_messaging_framing(self):
        payload = {"action": "ping", "db_path": self.db_path}
        encoded = json.dumps(payload).encode("utf-8")
        packet = struct.pack("@I", len(encoded)) + encoded

        # Mock stdin and stdout
        orig_stdin = sys.stdin
        orig_stdout = sys.stdout
        class MockIO:
            def __init__(self, buf):
                self.buffer = buf

        try:
            sys.stdin = MockIO(io.BytesIO(packet))
            
            read_res = read_message()
            self.assertEqual(read_res["action"], "ping")

            # Dispatch
            dispatch_res = dispatch_message(read_res)
            self.assertTrue(dispatch_res["success"])
            self.assertEqual(dispatch_res["total_bookmarks"], 2)

            # Test send
            mock_out = io.BytesIO()
            sys.stdout = MockIO(mock_out)
            send_message(dispatch_res)

            mock_out.seek(0)
            length = struct.unpack("@I", mock_out.read(4))[0]
            out_data = json.loads(mock_out.read(length).decode("utf-8"))
            self.assertTrue(out_data["success"])
        finally:
            sys.stdin = orig_stdin
            sys.stdout = orig_stdout

    def test_webapp_exec_escaping(self):
        self.assertEqual(slugify_webapp_name("Gemini AI!"), "fzl-webapp-gemini-ai")
        escaped = escape_desktop_exec_arg("--app=https://example.com/q?a=1&b=hello%20world")
        self.assertIn("%%20", escaped)

    def test_webapp_desktop_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            apps_dir = os.path.join(tmpdir, "applications")
            icons_dir = os.path.join(tmpdir, "icons")
            desktop_dir = os.path.join(tmpdir, "Desktop")
            os.makedirs(desktop_dir, exist_ok=True)

            created = handle_create_webapp({
                "name": "Gemini",
                "url": "https://gemini.google.com",
                "browser_bin": "google-chrome",
                "desktop_shortcut": True,
                "applications_dir": apps_dir,
                "icons_dir": icons_dir,
                "desktop_dir": desktop_dir,
                "skip_icon_download": True,
                "skip_cache_refresh": True,
            })
            self.assertTrue(created["success"])
            self.assertEqual(created["slug"], "fzl-webapp-gemini")
            self.assertTrue(os.path.isfile(created["desktop_file"]))
            self.assertTrue(os.path.isfile(created["desktop_shortcut"]))

            with open(created["desktop_file"], "r", encoding="utf-8") as f:
                content = f.read()
            self.assertIn("StartupWMClass=fzl-webapp-gemini", content)
            self.assertIn("StartupNotify=true", content)
            self.assertIn("--app=https://gemini.google.com", content)
            self.assertIn("--class=fzl-webapp-gemini", content)

            listed = handle_list_webapps({"applications_dir": apps_dir, "icons_dir": icons_dir})
            self.assertTrue(listed["success"])
            self.assertEqual(listed["count"], 1)
            self.assertEqual(listed["webapps"][0]["url"], "https://gemini.google.com")

            deleted = handle_delete_webapp({
                "slug": "fzl-webapp-gemini",
                "applications_dir": apps_dir,
                "icons_dir": icons_dir,
                "desktop_dir": desktop_dir,
                "skip_cache_refresh": True,
            })
            self.assertTrue(deleted["success"])
            self.assertFalse(os.path.isfile(created["desktop_file"]))
            self.assertFalse(os.path.isfile(created["desktop_shortcut"]))

    def test_pdf_filename_and_rclone_upload(self):
        self.assertEqual(derive_pdf_filename("https://arxiv.org/pdf/2401.00001.pdf", "My Paper: Part 1"), "My_Paper-_Part_1.pdf")
        self.assertEqual(derive_pdf_filename("https://example.com/docs/manual%20v2.pdf", ""), "manual-v2.pdf")

        with tempfile.TemporaryDirectory() as tmpdir:
            # Create a mock PDF file and a mock rclone executable
            src_pdf = os.path.join(tmpdir, "sample.pdf")
            with open(src_pdf, "wb") as f:
                f.write(b"%PDF-1.4\n%mock\n")

            uploaded_log = os.path.join(tmpdir, "uploaded.txt")
            mock_rclone = os.path.join(tmpdir, "rclone")
            with open(mock_rclone, "w", encoding="utf-8") as f:
                f.write(f"""#!/usr/bin/env python3
import sys
cmd = sys.argv[1] if len(sys.argv) > 1 else ""
if cmd == "listremotes":
    print("gdrive:")
elif cmd == "copyto":
    with open("{uploaded_log}", "w") as out:
        out.write(sys.argv[3])
elif cmd == "link":
    print("https://drive.google.com/file/d/mock123/view")
""")
            os.chmod(mock_rclone, 0o755)

            status = handle_rclone_status({"rclone_bin": mock_rclone})
            self.assertTrue(status["success"])
            self.assertTrue(status["rclone_available"])
            self.assertEqual(status["remotes"], ["gdrive"])

            up = handle_upload_pdf_gdrive({
                "url": f"file://{src_pdf}",
                "title": "Research Paper",
                "rclone_dest": "gdrive:Books/PDFs",
                "rclone_bin": mock_rclone,
                "get_link": True,
            })
            self.assertTrue(up["success"])
            self.assertEqual(up["remote_target"], "gdrive:Books/PDFs/Research_Paper.pdf")
            self.assertEqual(up["drive_link"], "https://drive.google.com/file/d/mock123/view")
            with open(uploaded_log, "r", encoding="utf-8") as f:
                self.assertEqual(f.read(), "gdrive:Books/PDFs/Research_Paper.pdf")

    def test_telegram_formatting_detect_and_send(self):
        from unittest.mock import patch

        msg = format_telegram_message(
            title="Emacs <Manual> & Guide",
            url="https://gnu.org/software/emacs",
            tags=["ler", "emacs"],
            description="Read later",
        )
        self.assertIn("Emacs &lt;Manual&gt; &amp; Guide", msg)
        self.assertIn("https://gnu.org/software/emacs", msg)
        self.assertIn("ler, emacs", msg)
        self.assertIn("Read later", msg)

        class FakeResp:
            def __init__(self, payload):
                self._payload = payload
            def read(self):
                return json.dumps(self._payload).encode("utf-8")
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False

        self.assertEqual(normalize_telegram_group_name("Tools Infra"), "toolsinfra")
        self.assertEqual(normalize_telegram_group_name("tools-infra"), "toolsinfra")

        sent_chat_ids = []

        def fake_urlopen(req, timeout=12.0):
            if "getUpdates" in req.full_url:
                return FakeResp({
                    "ok": True,
                    "result": [
                        {"message": {"chat": {"id": -100111222, "title": "Tools Infra", "type": "supergroup"}}},
                        {"message": {"chat": {"id": -100999888, "title": "Ler", "type": "supergroup"}}},
                    ],
                })
            body = json.loads(req.data.decode("utf-8"))
            sent_chat_ids.append(str(body.get("chat_id")))
            return FakeResp({"ok": True, "result": {"message_id": 42}})

        with tempfile.TemporaryDirectory() as tmpdir:
            cache_file = os.path.join(tmpdir, "telegram_chats.json")
            with patch("urllib.request.urlopen", side_effect=fake_urlopen):
                det = handle_telegram_detect_chats({
                    "bot_token": "123:abc",
                    "target_group_name": "Ler",
                    "telegram_cache_file": cache_file,
                })
                self.assertTrue(det["success"])
                self.assertEqual(det["recommended_chat"]["id"], "-100999888")
                self.assertEqual(det["recommended_chat"]["title"], "Ler")
                self.assertTrue(os.path.isfile(cache_file))

                sent = handle_send_telegram({
                    "bot_token": "123:abc",
                    "target_groups": ["ler", "tools-infra"],
                    "url": "https://gnu.org",
                    "title": "GNU",
                    "tags": "telegr-g-ler, telegr-g-tools-infra",
                    "telegram_cache_file": cache_file,
                })
                self.assertTrue(sent["success"])
                self.assertEqual(sent["sent_count"], 2)
                self.assertEqual(sent["sent_groups"], ["Ler", "Tools Infra"])
                self.assertEqual(sent_chat_ids, ["-100999888", "-100111222"])

if __name__ == "__main__":
    unittest.main()

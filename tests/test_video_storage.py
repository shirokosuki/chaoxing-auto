"""仅使用内存和临时 SQLite 库，不读取实际账号、课程或选择文件。"""
import sqlite3
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.db.db import Database
from src.video.storage import VideoStore, make_scope, normalize_courses


COURSE = {"name": "离散数学", "course_id": "10", "clazzid": "21"}


class CourseSelectionTest(unittest.TestCase):
    def test_relative_links_duplicate_rows_and_same_name_classes(self):
        first = {"name": "离散数学", "href": "/course?courseId=10&clazzid=21&cpi=5",
                 "cpi": "5", "raw_text": "离散数学"}
        original = first.copy()
        rows = normalize_courses([
            first,
            dict(first, href="https://mooc1.chaoxing.com/other?classId=21&courseid=10"),
            dict(first, href="//mooc1.chaoxing.com/course?courseid=10&amp;classid=22"),
            dict(first, href="detail?courseid=11&clazzid=21"),
        ])
        self.assertEqual([(row["course_id"], row["clazzid"]) for row in rows],
                         [("10", "21"), ("10", "22"), ("11", "21")])
        self.assertEqual(rows[0]["href"], "https://mooc2-ans.chaoxing.com" + first["href"])
        self.assertEqual(rows[1]["href"], "https://mooc1.chaoxing.com/course?courseid=10&classid=22")
        self.assertEqual(rows[2]["href"], "https://mooc2-ans.chaoxing.com/visit/detail?courseid=11&clazzid=21")
        self.assertEqual(rows[0]["cpi"], "5")
        self.assertEqual(first, original)

    def test_invalid_or_ambiguous_links_do_not_select_a_class(self):
        query = "?courseid=10&clazzid=21"
        rows = [{"href": path + query} for path in (
            "http://mooc1.chaoxing.com/", "https://notchaoxing.com/",
            "//chaoxing.com.invalid/", "https://other.invalid@chaoxing.com/",
            "https://other.invalid\\@chaoxing.com/", "https://[invalid/",
            "javascript:open()", "https://chaoxing.com:invalid/",
        )]
        rows.extend([
            None, {}, {"href": None}, {"href": "/?clazzid=21"},
            {"href": "/?courseid=10"}, {"href": "/?courseid=10&clazzid=0"},
            {"href": "/" + query + "&classId=22"}, {"href": "/" + query + "&courseId="},
            {"href": "/" + query, "clazzid": "22"},
            {"href": "/" + query, "course_id": "11"},
        ])
        self.assertEqual(normalize_courses(rows), [])

    def test_scope_uses_verified_identifiers_only(self):
        account = "测试账号一"
        key = make_scope(account, COURSE)
        self.assertRegex(key, r"^[0-9a-f]{64}$")
        self.assertEqual(key, make_scope(account, dict(COURSE, name="新名称", cpi="6",
                                                       href="/new?classId=21&courseId=10")))
        self.assertEqual(key, make_scope(account, {"course_id": 10, "clazzid": 21}))
        self.assertEqual(make_scope("  ", COURSE), "")
        self.assertEqual(make_scope(None, COURSE), "")
        for bad in ({}, {"course_id": "10"}, {"clazzid": "21"}, dict(COURSE, clazzid="x"),
                    dict(COURSE, course_id=0), dict(COURSE, href="/?courseId=10&classId=22")):
            self.assertEqual(make_scope(account, bad), "")


class VideoStoreTest(unittest.TestCase):
    def setUp(self):
        self.db = Database(":memory:")
        self.addCleanup(self.db.close)
        self.store = VideoStore(self.db)
        self.scope = make_scope("账号甲", COURSE)

    def test_old_database_upgrade_and_restart(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "old.db"
            conn = sqlite3.connect(path)
            try:
                conn.executescript("""
                    CREATE TABLE courses (id INTEGER PRIMARY KEY, name TEXT, url TEXT,
                                          raw TEXT, created_at TEXT, UNIQUE(name, url));
                    INSERT INTO courses(name, url) VALUES ('保留原课程', 'local');
                """)
            finally:
                conn.close()
            state = {"last": "引言", "seconds": 28.5, "pending": [{"id": "v2", "retries": 1}]}
            db = Database(path)
            try:
                self.assertEqual(VideoStore(db).load(self.scope), {})
                VideoStore(db).save(self.scope, state)
            finally:
                db.close()
            db = Database(path)
            try:
                self.assertEqual(db.list_courses()[0]["name"], "保留原课程")
                self.assertEqual(VideoStore(db).load(self.scope), state)
                self.assertEqual(VideoStore(db).load(make_scope("账号乙", COURSE)), {})
            finally:
                db.close()

    def test_save_replaces_only_the_matching_account_course_and_class(self):
        keys = [self.scope, make_scope("账号乙", COURSE),
                make_scope("账号甲", dict(COURSE, course_id="11")),
                make_scope("账号甲", dict(COURSE, clazzid="22"))]
        for i, key in enumerate(keys):
            self.assertEqual(self.store.load(key), {})
            self.store.save(key, {"video": i, "pending": [i]})
        self.store.save(self.scope, {"video": 9})
        self.assertEqual(self.store.load(self.scope), {"video": 9})
        for i, key in enumerate(keys[1:], 1):
            self.assertEqual(self.store.load(key), {"video": i, "pending": [i]})

    def test_invalid_scope_and_failed_write_do_not_replace_good_state(self):
        self.store.save(self.scope, {"seconds": 25})
        for invalid in ("", None, "账号甲", self.scope[:-1]):
            self.assertEqual(self.store.load(invalid), {})
            with self.assertRaises(ValueError):
                self.store.save(invalid, {})
        with self.assertRaises(TypeError):
            self.store.save(self.scope, {"unsupported": object()})
        with self.assertRaises(ValueError):
            self.store.save(self.scope, {"seconds": float("nan")})
        self.db.conn.execute("""CREATE TRIGGER reject_update BEFORE UPDATE ON video_progress
                                BEGIN SELECT RAISE(ABORT, 'test failure'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.save(self.scope, {"seconds": 40})
        self.assertFalse(self.db.conn.in_transaction)
        self.assertEqual(self.store.load(self.scope), {"seconds": 25})

    def test_corrupt_state_is_ignored(self):
        for data in ("{", "[]", "null"):
            self.db.write_video_progress(self.scope, data)
            self.assertEqual(self.store.load(self.scope), {})

    def test_threads_always_read_a_complete_snapshot(self):
        def worker(index):
            store = VideoStore(self.db)
            own = make_scope(f"用户{index}", COURSE)
            for i in range(30):
                snapshot = {"id": index, "seconds": i, "pair": [index, i]}
                store.save(own, snapshot)
                store.save(self.scope, snapshot)
                self.assertEqual(store.load(own), snapshot)
                current = store.load(self.scope)
                self.assertEqual(current["pair"], [current["id"], current["seconds"]])

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(worker, range(4)))


if __name__ == "__main__":
    unittest.main()

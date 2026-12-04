import unittest
from pathlib import Path
import booking as b

DAY="2026-12-24"

class BookingTests(unittest.TestCase):
    def setUp(self):
        self.old=b.DB; b.DB=Path(__file__).with_name("test-run.db")
        if b.DB.exists(): b.DB.unlink()
        b.init_db()
        b.set_time("2026-12-24 09:00")
    def tearDown(self):
        path=b.DB; b.DB=self.old
        if path.exists(): path.unlink()
    def person(self,i): return f"p{i}",f"測試{i:02}",f"0900-000-{i:03}"
    def book(self,i,time="18:00",party=2):
        u,n,p=self.person(i)
        return b.process_message(u,f"訂位 {DAY} {time} {party} {n} {p}")
    def wait(self,i):
        self.assertIn("客滿",self.book(i))
        return b.process_message(f"p{i}","候補")
    def test_professor_sequence(self):
        self.assertIn("R0001",self.book(1)) # T01
        self.assertIn("R0002",self.book(2,party=3)) # T02
        self.assertIn("不符合",self.book(2,"15:00")) # T03
        for i in range(3,8): self.assertIn("訂位成功",self.book(i)) # T04
        self.assertIn("順位 1",self.wait(8)) # T05
        self.assertIn("順位 2",self.wait(9)) # T06
        self.assertIn("順位 2",b.process_message("p9","查詢 W0002")) # T07
        self.assertIn("18:00",b.process_message("p3","查詢 R0003")) # T08
        self.assertIn("R0001",b.process_message("p1","查詢 0900-000-001")) # T09
        self.assertIn("查無",b.process_message("p1","查詢 R9999")) # T10
        self.assertIn("重複",self.book(1,"18:30",4)) # T11
        b.process_message("p1","取消")
        self.assertEqual(len(b.by_id),7)
        self.assertIn("重複",self.book(1,"18:30",4)) # T12
        self.assertIn("R0008",b.process_message("p1","確認"))
        self.assertIn("R0009",self.book(1,"12:00")) # T13
        self.assertIn("取消",b.process_message("p3","取消 R0003")) # T14
        self.assertEqual(b.by_wait[1]["status"],"held")
        self.assertIn("R0010",b.process_message("p8","確認 W0001"))
        self.assertIn("順位 1",b.process_message("p9","查詢 W0002")) # T15
        b.set_time("2026-12-24 11:00") # T16
        with b.connection() as c:
            ids=[r[0] for r in c.execute("SELECT reservation_id FROM tasks WHERE status='sent'")]
        self.assertEqual(ids,[9])
        b.set_time("2026-12-24 17:00") # T17
        with b.connection() as c:
            sent={r[0] for r in c.execute("SELECT reservation_id FROM tasks WHERE status='sent'")}
        self.assertNotIn(3,sent); self.assertTrue({1,2,4,5,6,7,10}<=sent)
        b.set_time("2026-12-24 17:30") # T18
        with b.connection() as c:
            self.assertEqual(c.execute("SELECT status FROM tasks WHERE reservation_id=8").fetchone()[0],"sent")
        self.assertEqual(len(b.dashboard_data("2026-12-25","18:00")[0]),0) # T19
        b.process_message("p4","取消 R0004") # B1
        self.assertEqual(b.by_wait[2]["status"],"held")
        self.assertIn("客滿",self.book(3))
        b.set_time("2026-12-24 17:41") # B2
        self.assertEqual(b.by_wait[2]["status"],"expired")
        self.assertEqual(next(s["a"] for s in b.dashboard_data(DAY,"18:00")[-1] if s["time"]=="18:00"),5)
    def test_restart_boundary_and_no_duplicate_notice(self):
        self.book(1,"11:30")
        self.assertIn("訂位成功",self.book(1,"13:00"))
        self.assertIn("不符合",self.book(1,"19:30"))
        self.assertIn("訂位成功",self.book(1,"18:00"))
        with b.connection() as c: b.rebuild(c)
        self.assertIn(1,b.by_id)
        b.set_time("2026-12-24 17:00")
        b.tick()
        with b.connection() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM notifications WHERE kind='reminder'").fetchone()[0],3)
    def test_phone_normalization_and_admin_guard(self):
        self.book(1)
        self.assertIn("R0001",b.process_message("p1","查詢 0900000001"))
        self.assertIn("只有管理員",b.process_message("p1","設定時間 2026-12-24 10:00"))
    def test_expired_hold_offers_next_and_overlap(self):
        for i in range(1,7): self.book(i,"18:00")
        self.assertIn("W0001",self.wait(7))
        self.assertIn("W0002",self.wait(8))
        b.process_message("p1","取消 R0001")
        self.assertEqual(b.by_wait[1]["status"],"held")
        b.set_time("2026-12-24 09:11")
        self.assertEqual(b.by_wait[2]["status"],"held")
        self.assertIn("客滿",self.book(9,"18:30"))

if __name__=="__main__": unittest.main()

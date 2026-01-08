import os
import math
import json
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Dict, List, Tuple

from flask import Flask, jsonify, redirect, render_template, request, session, url_for

APP_DIR = Path(__file__).resolve().parent
DB_PATH = APP_DIR / "homefarm_demo.db"

# Bonus policy
# - Only pay bonus when actual >= target
# - Bonus = 0.6% * target + 6% * (actual - target)
BONUS_BASE_RATE = 0.006
BONUS_OVER_RATE = 0.06

# Daily target distribution weights by weekday (Mon..Sun)
WEEKDAY_WEIGHTS = {
    0: 1.0,  # Mon
    1: 1.2,  # Tue
    2: 1.3,  # Wed
    3: 1.4,  # Thu
    4: 1.7,  # Fri
    5: 1.8,  # Sat
    6: 2.0,  # Sun
}

app = Flask(__name__)
app.secret_key = os.environ.get("HOMEFARM_SECRET", "dev-secret-change-me")


def connect():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def month_days(year: int, month: int) -> List[date]:
    d = date(year, month, 1)
    days = []
    while d.month == month:
        days.append(d)
        d += timedelta(days=1)
    return days


def parse_month_str(month_str: str) -> Tuple[int, int]:
    parts = month_str.split("-")
    return int(parts[0]), int(parts[1])


def parse_day_str(day_str: str) -> date:
    return datetime.strptime(day_str, "%Y-%m-%d").date()


def format_iso(d: date) -> str:
    return d.isoformat()


def calc_bonus(target_vnd: int, actual_vnd: int) -> int:
    if actual_vnd < target_vnd:
        return 0
    bonus = BONUS_BASE_RATE * target_vnd + BONUS_OVER_RATE * max(0, actual_vnd - target_vnd)
    return int(round(bonus))


def fmt_vnd(n: int) -> str:
    """Format integer VND with dot thousand separators."""
    try:
        n = int(round(n))
    except Exception:
        n = 0
    return f"{n:,}".replace(",", ".")


def init_db():
    conn = connect()
    cur = conn.cursor()
    cur.executescript(
        """
        CREATE TABLE IF NOT EXISTS stores (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            region TEXT NOT NULL,
            area TEXT NOT NULL,
            is_active INTEGER NOT NULL DEFAULT 1
        );

        CREATE TABLE IF NOT EXISTS monthly_targets (
            store_id INTEGER NOT NULL,
            month TEXT NOT NULL, -- YYYY-MM
            target_month_vnd INTEGER NOT NULL,
            PRIMARY KEY (store_id, month)
        );

        CREATE TABLE IF NOT EXISTS daily_targets (
            store_id INTEGER NOT NULL,
            day TEXT NOT NULL, -- YYYY-MM-DD
            target_day_vnd INTEGER NOT NULL,
            PRIMARY KEY (store_id, day)
        );

        CREATE TABLE IF NOT EXISTS daily_sales (
            store_id INTEGER NOT NULL,
            day TEXT NOT NULL, -- YYYY-MM-DD
            revenue_vnd INTEGER NOT NULL,
            PRIMARY KEY (store_id, day)
        );

        CREATE TABLE IF NOT EXISTS users (
            username TEXT PRIMARY KEY,
            password TEXT NOT NULL,
            role TEXT NOT NULL, -- store|region|area
            store_id INTEGER,
            region TEXT,
            area TEXT
        );
        """
    )
    conn.commit()
    conn.close()


def clear_all():
    conn = connect()
    cur = conn.cursor()
    cur.executescript(
        """
        DELETE FROM daily_sales;
        DELETE FROM daily_targets;
        DELETE FROM monthly_targets;
        DELETE FROM users;
        DELETE FROM stores;
        """
    )
    conn.commit()
    conn.close()


def load_master_data() -> Tuple[List[dict], Dict[str, str], Dict[str, str]]:
    data_dir = APP_DIR / "data"
    north = data_dir / "north_2026-01.csv"
    south = data_dir / "south_2026-01.csv"
    mgr = data_dir / "region_managers.json"

    stores: List[dict] = []
    import csv

    def read_csv(path: Path, area: str):
        if not path.exists():
            return
        with open(path, "r", encoding="utf-8") as f:
            r = csv.DictReader(f)
            for row in r:
                stores.append({
                    "code": row["code"].strip().upper(),
                    "name": row["name"].strip(),
                    "region": row["region"].strip().upper(),
                    "area": area,
                    "target": int(float(row["target"])),
                })

    read_csv(north, "North")
    read_csv(south, "South")

    region_mgr: Dict[str, str] = {}
    area_head: Dict[str, str] = {}
    if mgr.exists():
        with open(mgr, "r", encoding="utf-8") as f:
            j = json.load(f)
        region_mgr.update(j.get("North", {}))
        region_mgr.update(j.get("South", {}))
        area_head.update(j.get("area_heads", {}))

    return stores, region_mgr, area_head


class Random:
    def __init__(self, seed: int):
        import random
        self._r = random.Random(seed)

    def uniform(self, a: float, b: float) -> float:
        return self._r.uniform(a, b)

    def normal(self, mean: float, std: float) -> float:
        u1 = max(1e-12, self._r.random())
        u2 = max(1e-12, self._r.random())
        z = math.sqrt(-2.0 * math.log(u1)) * math.cos(2.0 * math.pi * u2)
        return mean + std * z

    def sample(self, population, k: int):
        """Deterministic sampling helper used by demo seeding.

        Delegates to Python's built-in random.Random.sample.
        """
        return self._r.sample(population, k)


def seed_demo(month_str: str = "2026-01"):
    stores, _, _ = load_master_data()
    year, month = parse_month_str(month_str)
    days = month_days(year, month)

    conn = connect()
    cur = conn.cursor()

    store_id_by_code: Dict[str, int] = {}

    for s in stores:
        is_active = 1 if s["target"] > 0 else 0
        cur.execute(
            "INSERT INTO stores(code, name, region, area, is_active) VALUES(?,?,?,?,?)",
            (s["code"], s["name"], s["region"], s["area"], is_active),
        )
        sid = cur.lastrowid
        store_id_by_code[s["code"]] = sid
        cur.execute(
            "INSERT INTO monthly_targets(store_id, month, target_month_vnd) VALUES(?,?,?)",
            (sid, month_str, int(s["target"])),
        )

    # Daily targets
    for _, sid in store_id_by_code.items():
        cur.execute("SELECT target_month_vnd FROM monthly_targets WHERE store_id=? AND month=?", (sid, month_str))
        t_month = int(cur.fetchone()["target_month_vnd"])

        weights = [WEEKDAY_WEIGHTS[d.weekday()] for d in days]
        wsum = sum(weights) if weights else 1.0
        targets = []
        for d, w in zip(days, weights):
            val = t_month * (w / wsum)
            targets.append(int(round(val / 1000.0) * 1000))
        drift = t_month - sum(targets)
        if targets:
            targets[-1] += drift

        cur.executemany(
            "INSERT INTO daily_targets(store_id, day, target_day_vnd) VALUES(?,?,?)",
            [(sid, format_iso(d), int(v)) for d, v in zip(days, targets)],
        )
    # Daily sales (demo theo kịch bản đã thống nhất: nhấp nhô và có 80% cửa hàng về số)
    def _interp(a, b, t):
        return a + (b - a) * t

    def _ratio_curve(n: int, rng: Random, hit_final: bool) -> List[float]:
        # Anchor days (MTD ratio): 1,5,8,15,23,31
        # 1-5: tăng dần lên ~115-120%
        r1  = rng.uniform(1.05, 1.10)
        r5  = rng.uniform(1.15, 1.20)
        # Day 8: tụt về ~98%
        r8  = rng.uniform(0.97, 0.99)
        # Day 15: ngóc lên >100%
        r15 = rng.uniform(1.005, 1.02)
        # Day 23: tụt về ~95%
        r23 = rng.uniform(0.94, 0.96)
        # Final
        if hit_final:
            r31 = rng.uniform(1.035, 1.045)  # ~104%
        else:
            r31 = rng.uniform(0.92, 0.99)    # không về số

        anchors = [(1, r1), (5, r5), (8, r8), (15, r15), (23, r23), (n, r31)]
        anchors = sorted(anchors, key=lambda x: x[0])

        ratios = [0.0] * n
        for (d0, v0), (d1, v1) in zip(anchors[:-1], anchors[1:]):
            span = max(1, d1 - d0)
            for day in range(d0, d1 + 1):
                t = (day - d0) / span
                base = _interp(v0, v1, t)
                # wobble nhẹ để trông "thật" hơn
                wob = 0.008 * math.sin(2 * math.pi * day / 7.0 + rng.uniform(0, 0.4))
                ratios[day - 1] = max(0.75, min(1.30, base + wob))

        # ensure all filled (in case n==1)
        for i in range(n):
            if ratios[i] == 0.0:
                ratios[i] = ratios[i-1] if i > 0 else 1.0
        return ratios

    active_store_ids = []
    for code, sid in store_id_by_code.items():
        cur.execute("SELECT target_month_vnd FROM monthly_targets WHERE store_id=? AND month=?", (sid, month_str))
        month_target = int(cur.fetchone()["target_month_vnd"])
        if month_target > 0:
            active_store_ids.append(sid)

    # Decide which stores "về số" (80%) using stable RNG seeded by month
    global_seed = abs(hash(f"HOMEFARM-MULTI-{month_str}")) % (2**32)
    global_rng = Random(global_seed)
    hit_set = set(global_rng.sample(active_store_ids, k=max(0, int(round(0.8 * len(active_store_ids)))))) if active_store_ids else set()

    for code, sid in store_id_by_code.items():
        seed = abs(hash(f"{code}-{month_str}")) % (2**32)
        rng = Random(seed)

        cur.execute("SELECT target_month_vnd FROM monthly_targets WHERE store_id=? AND month=?", (sid, month_str))
        month_target = int(cur.fetchone()["target_month_vnd"])

        cur.execute("SELECT day, target_day_vnd FROM daily_targets WHERE store_id=? ORDER BY day", (sid,))
        trows = cur.fetchall()

        if month_target <= 0 or not trows:
            # cửa hàng đóng / không giao chỉ tiêu
            cur.executemany(
                "INSERT INTO daily_sales(store_id, day, revenue_vnd) VALUES(?,?,?)",
                [(sid, tr["day"], 0) for tr in trows],
            )
            continue

        hit_final = sid in hit_set
        n = len(trows)

        # target MTD series
        t_mtd = []
        run = 0
        for tr in trows:
            run += int(tr["target_day_vnd"])
            t_mtd.append(run)

        ratios = _ratio_curve(n, rng, hit_final)

        # desired total at end
        desired_total = int(round((month_target * ratios[-1]) / 1000.0) * 1000)

        # build actual MTD, enforcing monotonicity
        a_mtd = []
        prev = 0
        for i in range(n):
            base = int(round((t_mtd[i] * ratios[i]) / 1000.0) * 1000)
            if base < prev:
                base = prev
            a_mtd.append(base)
            prev = base

        # set last day to desired_total (cannot decrease)
        if desired_total > a_mtd[-1]:
            a_mtd[-1] = desired_total

        # ensure "không về số" stays < 100% at end (active stores only)
        if (not hit_final) and a_mtd[-1] >= month_target:
            cap = int(round((month_target * rng.uniform(0.94, 0.99)) / 1000.0) * 1000)
            cap = max(cap, a_mtd[-2] if n >= 2 else 0)
            cap = min(cap, month_target - 1000)
            if cap > (a_mtd[-2] if n >= 2 else 0):
                a_mtd[-1] = cap

        # daily actual from diff
        actuals = []
        prev = 0
        for i in range(n):
            val = a_mtd[i] - prev
            if val < 0:
                val = 0
            actuals.append(int(round(val / 1000.0) * 1000))
            prev = a_mtd[i]

        # final drift fix to match last mtd exactly
        if n:
            drift = a_mtd[-1] - sum(actuals)
            actuals[-1] += drift

        cur.executemany(
            "INSERT INTO daily_sales(store_id, day, revenue_vnd) VALUES(?,?,?)",
            [(sid, tr["day"], int(v)) for tr, v in zip(trows, actuals)],
        )


    # Users
    for code, sid in store_id_by_code.items():
        cur.execute(
            "INSERT INTO users(username, password, role, store_id, region, area) VALUES(?,?,?,?,?,?)",
            (code.lower(), "123", "store", sid, None, None),
        )

    regions = sorted({s["region"] for s in stores})
    for reg in regions:
        cur.execute(
            "INSERT INTO users(username, password, role, store_id, region, area) VALUES(?,?,?,?,?,?)",
            (f"qlv_{reg.lower()}", "123", "region", None, reg, None),
        )

    cur.execute("INSERT INTO users(username, password, role, store_id, region, area) VALUES(?,?,?,?,?,?)",
                ("tp_north", "123", "area", None, None, "North"))
    cur.execute("INSERT INTO users(username, password, role, store_id, region, area) VALUES(?,?,?,?,?,?)",
                ("tp_south", "123", "area", None, None, "South"))

    conn.commit()
    conn.close()


def require_login():
    if "user" not in session:
        return redirect(url_for("login"))
    return None


def current_user():
    return session.get("user")


def user_can_access_store(user: dict, store_id: int) -> bool:
    if not user:
        return False
    role = user.get("role")
    if role == "store":
        return int(user.get("store_id")) == int(store_id)
    if role == "region":
        conn = connect()
        cur = conn.cursor()
        cur.execute("SELECT region FROM stores WHERE id=?", (store_id,))
        row = cur.fetchone()
        conn.close()
        return row and row["region"] == user.get("region")
    if role == "area":
        conn = connect()
        cur = conn.cursor()
        cur.execute("SELECT area FROM stores WHERE id=?", (store_id,))
        row = cur.fetchone()
        conn.close()
        return row and row["area"] == user.get("area")
    return False


def get_focus_day(month_str: str) -> date:
    """Default focus day:
    - If user passes ?focus_day=YYYY-MM-DD within the month, use it.
    - Else, if today is within the selected month, use today (mô phỏng thời gian thực).
    - Else fallback to last day of month.
    """
    year, month = parse_month_str(month_str)
    days = month_days(year, month)

    qs = request.args.get("focus_day")
    if qs:
        try:
            d = parse_day_str(qs)
            if d.month == month and d.year == year:
                return d
        except Exception:
            pass

    today = date.today()
    if today.year == year and today.month == month:
        return today

    return days[-1]


def get_region_manager_maps() -> Tuple[Dict[str, str], Dict[str, str]]:
    data_dir = APP_DIR / "data"
    mgr = data_dir / "region_managers.json"
    region_mgr: Dict[str, str] = {}
    area_head: Dict[str, str] = {}
    if mgr.exists():
        with open(mgr, "r", encoding="utf-8") as f:
            j = json.load(f)
        region_mgr.update(j.get("North", {}))
        region_mgr.update(j.get("South", {}))
        area_head.update(j.get("area_heads", {}))
    return region_mgr, area_head


def kpi_store(store_id: int, month_str: str, focus: date) -> dict:
    conn = connect()
    cur = conn.cursor()

    cur.execute("SELECT code, name, region, area, is_active FROM stores WHERE id=?", (store_id,))
    store = cur.fetchone()
    if not store:
        conn.close()
        raise ValueError("Store not found")

    cur.execute("SELECT target_month_vnd FROM monthly_targets WHERE store_id=? AND month=?", (store_id, month_str))
    month_target = int(cur.fetchone()["target_month_vnd"])

    cur.execute("SELECT day, target_day_vnd FROM daily_targets WHERE store_id=? AND day LIKE ? ORDER BY day",
                (store_id, f"{month_str}-%"))
    trows = cur.fetchall()

    cur.execute("SELECT day, revenue_vnd FROM daily_sales WHERE store_id=? AND day LIKE ? ORDER BY day",
                (store_id, f"{month_str}-%"))
    arows = {r["day"]: int(r["revenue_vnd"]) for r in cur.fetchall()}

    labels = []
    target_mtd = []
    actual_mtd = []
    tgt_c = 0
    act_c = 0
    focus_str = format_iso(focus)

    detail = []
    # used for calculating "Thưởng ngày" and arrow trend in the daily table
    prev_bonus = 0
    for tr in trows:
        d = tr["day"]
        labels.append(d[-2:])
        tgt = int(tr["target_day_vnd"])
        act = int(arows.get(d, 0))

        tgt_c += tgt
        act_c += act

        target_mtd.append(tgt_c)
        actual_mtd.append(act_c)

        bonus = calc_bonus(tgt_c, act_c)
        bonus_day = bonus - prev_bonus
        if bonus > prev_bonus:
            bonus_trend = "up"
        elif bonus < prev_bonus:
            bonus_trend = "down"
        else:
            bonus_trend = "flat"

        prev_bonus = bonus
        detail.append({
            "day": d,
            "target_day": tgt,
            "actual_day": act,
            "target_mtd": tgt_c,
            "actual_mtd": act_c,
            "pct_mtd": (act_c / tgt_c * 100) if tgt_c > 0 else 0,
            "pct_month": (act_c / month_target * 100) if month_target > 0 else 0,
            "bonus_mtd": bonus,
            "bonus_day": bonus_day,
            "bonus_trend": bonus_trend,
        })

    # Focus row: last row with day <= focus
    focus_row = None
    for r in detail:
        if r["day"] <= focus_str:
            focus_row = r

    # Message by focus day performance (actual_day vs target_day)
    msg = {"title": "", "subtitle": ""}
    if focus_row and focus_row["target_day"] > 0:
        day_tgt = focus_row["target_day"]
        day_act = focus_row["actual_day"]
        ratio = day_act / day_tgt
        need = max(0, day_tgt - day_act)
        over = max(0, day_act - day_tgt)

        need_s = fmt_vnd(need)
        over_s = fmt_vnd(over)
        tgt_s = fmt_vnd(day_tgt)
        act_s = fmt_vnd(day_act)

        if ratio < 0.75:
            msg["title"] = f"Hôm nay đang hụt khá nhiều — còn thiếu {need_s} đ để về số. Cố gắng chốt thêm nhé."
        elif ratio < 0.80:
            msg["title"] = f"Còn thiếu {need_s} đ nữa là về số hôm nay. Tăng tốc nốt đoạn cuối nhé."
        elif ratio < 0.90:
            msg["title"] = f"Ổn rồi, đang tiến gần target — thêm {need_s} đ nữa thôi. Cố lên!"
        elif ratio < 0.95:
            msg["title"] = f"Sắp chạm target rồi — chỉ còn {need_s} đ nữa."
        elif ratio < 1.0:
            msg["title"] = f"Sát nút rồi — thiếu đúng {need_s} đ nữa là về số!"
        elif ratio < 1.02:
            msg["title"] = "Chúc mừng! Bạn đã về số hôm nay rồi. Giữ nhịp để bứt tiếp nhé."
        elif ratio < 1.05:
            msg["title"] = f"Tuyệt! Bạn đang vượt số {over_s} đ rồi. Cố gắng duy trì nhé."
        elif ratio < 1.10:
            msg["title"] = f"Quá gắt — vượt {over_s} đ! Giữ đà bùng nổ nhé."
        elif ratio < 1.20:
            msg["title"] = f"Không thể tin nổi — bạn vượt số {over_s} đ! Tháng này sẽ rất chiến."
        else:
            msg["title"] = f"BÙNG NỔ! Hôm nay vượt số {over_s} đ — quá đỉnh. Cố gắng nhiều nhiều lên."

        # subtitle like the earlier version: show delta + target/actual with dot separators
        if day_act >= day_tgt:
            msg["subtitle"] = f"Đang vượt {over_s} đ so với target ngày · Target: {tgt_s} đ · Actual: {act_s} đ"
        else:
            msg["subtitle"] = f"Còn thiếu {need_s} đ để về target ngày · Target: {tgt_s} đ · Actual: {act_s} đ"

    conn.close()

    return {
        "store": dict(store),
        "month_target": month_target,
        "detail": detail,
        "labels": labels,
        "target_mtd_series": target_mtd,
        "actual_mtd_series": actual_mtd,
        "focus": focus_str,
        "focus_row": focus_row,
        "message": msg,
        "store_id": store_id,
    }


def kpi_region(region: str, month_str: str, focus: date) -> dict:
    conn = connect()
    cur = conn.cursor()
    cur.execute("SELECT id, code, name, area, is_active FROM stores WHERE region=? ORDER BY code", (region,))
    stores = cur.fetchall()

    focus_str = format_iso(focus)

    year, month = parse_month_str(month_str)
    days = month_days(year, month)
    labels = [f"{d.day:02d}" for d in days]
    target_mtd_series = [0] * len(days)
    actual_mtd_series = [0] * len(days)

    month_target_total = 0
    mtd_target_total = 0
    mtd_actual_total = 0
    bonus_total = 0

    store_rows = []

    for s in stores:
        sid = int(s["id"])
        cur.execute("SELECT target_month_vnd FROM monthly_targets WHERE store_id=? AND month=?", (sid, month_str))
        mt = cur.fetchone()
        if not mt:
            continue
        month_target = int(mt["target_month_vnd"])
        month_target_total += month_target

        cur.execute("SELECT day, target_day_vnd FROM daily_targets WHERE store_id=? AND day LIKE ? ORDER BY day",
                    (sid, f"{month_str}-%"))
        t_by_day = {r["day"]: int(r["target_day_vnd"]) for r in cur.fetchall()}

        cur.execute("SELECT day, revenue_vnd FROM daily_sales WHERE store_id=? AND day LIKE ? ORDER BY day",
                    (sid, f"{month_str}-%"))
        a_by_day = {r["day"]: int(r["revenue_vnd"]) for r in cur.fetchall()}

        mtd_t = sum(v for k, v in t_by_day.items() if k <= focus_str)
        mtd_a = sum(v for k, v in a_by_day.items() if k <= focus_str)
        mtd_target_total += mtd_t
        mtd_actual_total += mtd_a

        bonus = calc_bonus(mtd_t, mtd_a)
        bonus_total += bonus

        pct_month = (mtd_a / month_target * 100) if month_target > 0 else 0
        pct_mtd = (mtd_a / mtd_t * 100) if mtd_t > 0 else 0

        store_rows.append({
            "store_id": sid,
            "code": s["code"],
            "name": s["name"],
            "is_active": int(s["is_active"]),
            "month_target": month_target,
            "mtd_target": mtd_t,
            "mtd_actual": mtd_a,
            "pct_month": pct_month,
            "pct_mtd": pct_mtd,
            "bonus_mtd": bonus,
        })

        tc = 0
        ac = 0
        for i, d in enumerate(days):
            ds = format_iso(d)
            tc += t_by_day.get(ds, 0)
            ac += a_by_day.get(ds, 0)
            target_mtd_series[i] += tc
            actual_mtd_series[i] += ac

    region_mgr, _ = get_region_manager_maps()
    manager = region_mgr.get(region, "")

    conn.close()

    return {
        "region": region,
        "manager": manager,
        "month": month_str,
        "focus": focus_str,
        "month_target_total": month_target_total,
        "mtd_target_total": mtd_target_total,
        "mtd_actual_total": mtd_actual_total,
        "pct_month_total": (mtd_actual_total / month_target_total * 100) if month_target_total > 0 else 0,
        "pct_mtd_total": (mtd_actual_total / mtd_target_total * 100) if mtd_target_total > 0 else 0,
        "bonus_total": bonus_total,
        "stores": store_rows,
        "labels": labels,
        "target_mtd_series": target_mtd_series,
        "actual_mtd_series": actual_mtd_series,
    }


def kpi_area(area: str, month_str: str, focus: date) -> dict:
    conn = connect()
    cur = conn.cursor()
    cur.execute("SELECT DISTINCT region FROM stores WHERE area=? ORDER BY region", (area,))
    regions = [r["region"] for r in cur.fetchall()]

    region_mgr, area_head = get_region_manager_maps()
    head = area_head.get(area, "")

    year, month = parse_month_str(month_str)
    days = month_days(year, month)
    labels = [f"{d.day:02d}" for d in days]
    target_series = [0] * len(days)
    actual_series = [0] * len(days)

    total_month_target = 0
    total_mtd_target = 0
    total_mtd_actual = 0
    total_bonus = 0

    region_rows = []

    for reg in regions:
        k = kpi_region(reg, month_str, focus)
        region_rows.append({
            "region": reg,
            "manager": region_mgr.get(reg, ""),
            "month_target": k["month_target_total"],
            "mtd_target": k["mtd_target_total"],
            "mtd_actual": k["mtd_actual_total"],
            "pct_month": k["pct_month_total"],
            "pct_mtd": k["pct_mtd_total"],
            "bonus": k["bonus_total"],
        })

        total_month_target += k["month_target_total"]
        total_mtd_target += k["mtd_target_total"]
        total_mtd_actual += k["mtd_actual_total"]
        total_bonus += k["bonus_total"]

        for i in range(len(days)):
            target_series[i] += k["target_mtd_series"][i]
            actual_series[i] += k["actual_mtd_series"][i]

    conn.close()

    return {
        "area": area,
        "head": head,
        "month": month_str,
        "focus": format_iso(focus),
        "regions": region_rows,
        "total_month_target": total_month_target,
        "total_mtd_target": total_mtd_target,
        "total_mtd_actual": total_mtd_actual,
        "pct_month_total": (total_mtd_actual / total_month_target * 100) if total_month_target else 0,
        "pct_mtd_total": (total_mtd_actual / total_mtd_target * 100) if total_mtd_target else 0,
        "bonus_total": total_bonus,
        "labels": labels,
        "target_mtd_series": target_series,
        "actual_mtd_series": actual_series,
    }


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = (request.form.get("username") or "").strip().lower()
        password = (request.form.get("password") or "").strip()

        conn = connect()
        cur = conn.cursor()
        cur.execute("SELECT * FROM users WHERE username=? AND password=?", (username, password))
        row = cur.fetchone()
        conn.close()

        if row:
            session["user"] = dict(row)
            return redirect(url_for("home"))

        return render_template("login.html", error="Sai tài khoản hoặc mật khẩu.")

    return render_template("login.html", error=None)


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/")
def home():
    r = require_login()
    if r:
        return r

    user = current_user()
    role = user.get("role")

    month_str = request.args.get("month", "2026-01")
    focus = get_focus_day(month_str)

    if role == "store":
        return redirect(url_for("store_dashboard", store_id=user.get("store_id"), month=month_str, focus_day=format_iso(focus)))
    if role == "region":
        return redirect(url_for("region_dashboard", region=user.get("region"), month=month_str, focus_day=format_iso(focus)))
    if role == "area":
        return redirect(url_for("area_dashboard", area=user.get("area"), month=month_str, focus_day=format_iso(focus)))

    return "Unknown role", 400


@app.route("/store/<int:store_id>")
def store_dashboard(store_id: int):
    r = require_login()
    if r:
        return r
    user = current_user()
    if not user_can_access_store(user, store_id):
        return "Không có quyền truy cập cửa hàng này.", 403

    month_str = request.args.get("month", "2026-01")
    focus = get_focus_day(month_str)
    data = kpi_store(store_id, month_str, focus)
    return render_template("store_dashboard.html", **data, month_str=month_str, user=user)


@app.route("/region/<region>")
def region_dashboard(region: str):
    r = require_login()
    if r:
        return r
    user = current_user()

    if user.get("role") == "region" and user.get("region") != region:
        return "Không có quyền truy cập vùng này.", 403
    if user.get("role") == "area":
        conn = connect()
        cur = conn.cursor()
        cur.execute("SELECT 1 FROM stores WHERE region=? AND area=? LIMIT 1", (region, user.get("area")))
        ok = cur.fetchone() is not None
        conn.close()
        if not ok:
            return "Không có quyền truy cập vùng này.", 403

    month_str = request.args.get("month", "2026-01")
    focus = get_focus_day(month_str)
    data = kpi_region(region, month_str, focus)
    return render_template("region_dashboard.html", **data, month_str=month_str, user=user)


@app.route("/area/<area>")
def area_dashboard(area: str):
    r = require_login()
    if r:
        return r
    user = current_user()

    if user.get("role") == "area" and user.get("area") != area:
        return "Không có quyền truy cập miền này.", 403
    if user.get("role") != "area":
        return "Không có quyền truy cập miền này.", 403

    month_str = request.args.get("month", "2026-01")
    focus = get_focus_day(month_str)
    data = kpi_area(area, month_str, focus)
    return render_template("area_dashboard.html", **data, month_str=month_str, user=user)


@app.route("/api/update_sales", methods=["POST"])
def api_update_sales():
    r = require_login()
    if r:
        return jsonify({"error": "not_logged_in"}), 401
    user = current_user()

    payload = request.get_json(force=True, silent=True) or {}
    store_id = int(payload.get("store_id") or 0)
    updates = payload.get("updates") or []

    if not user_can_access_store(user, store_id):
        return jsonify({"error": "forbidden"}), 403

    cleaned = []
    for u in updates:
        day = (u.get("day") or "").strip()
        rev = u.get("revenue_vnd")
        try:
            rev_i = int(rev)
        except Exception:
            rev_i = 0
        if not day or len(day) != 10:
            continue
        if rev_i < 0:
            rev_i = 0
        cleaned.append((store_id, day, rev_i))

    conn = connect()
    cur = conn.cursor()
    cur.executemany(
        "INSERT INTO daily_sales(store_id, day, revenue_vnd) VALUES(?,?,?) "
        "ON CONFLICT(store_id, day) DO UPDATE SET revenue_vnd=excluded.revenue_vnd",
        cleaned,
    )
    conn.commit()
    conn.close()

    return jsonify({"ok": True, "updated": len(cleaned)})


def ensure_seed():
    init_db()
    if os.environ.get("HOMEFARM_RESET_DEMO") == "1":
        clear_all()
        init_db()
        seed_demo("2026-01")
        return

    # If DB empty, seed
    conn = connect()
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) AS c FROM stores")
    c = int(cur.fetchone()["c"])
    conn.close()
    if c == 0:
        seed_demo("2026-01")


if __name__ == "__main__":
    ensure_seed()
    app.run(host="127.0.0.1", port=5000, debug=True)

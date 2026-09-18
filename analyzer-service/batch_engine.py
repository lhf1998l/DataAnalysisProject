"""批量追号统计引擎。

思路：把 app.py 中「按起始期号逐次查库」的流程改造成
「一次性载入 -> 内存前缀和 -> 按 (日期, 序号, 回看区间) 记忆化」的批处理。

核心事实（决定了为什么能大幅加速）：
1. 单期预测 top_k 只取决于「该期号所在日期 + 序号 + 回看区间」，
   与「以哪个期号作为起始期号」无关，因此可以在 661 个起始期号之间共享缓存。
2. 区间计数只依赖日聚合，用按日前缀和可把 O(区间天数 x 110) 降到 O(110)。
3. 每个 (日期, 序号) 在库中唯一，所以同序号计数天然是 one-hot。

对外入口：BatchRunner(date).run() -> dict
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import time
from array import array
from datetime import date, timedelta
from typing import Any, Callable

import pymysql

from app import (
    BALLS,
    CROSS_VALIDATION_MODES,
    DB_CONFIG,
    POSITION_WEIGHTS,
    STRATEGY_LOOKBACK_LABELS,
    cross_validate_position,
    format_sequence,
    move_months,
    strategy_lookback_range,
)

# 10 个名次 x 10 个号 = 100 个计数槽
SLOTS = 10 * 10

W_SD = POSITION_WEIGHTS["same_day"]
W_SS = POSITION_WEIGHTS["same_seq"]
W_R30 = POSITION_WEIGHTS["recent_30d"]
W_OV = POSITION_WEIGHTS["overall"]

ZERO_SLOTS = [0] * SLOTS


def parse_date(value: str) -> date:
    return date(int(value[:4]), int(value[4:6]), int(value[6:8]))


def date_span(start: date, end: date):
    cursor = start
    while cursor <= end:
        yield cursor
        cursor += timedelta(days=1)


def required_load_start(target_date: date, lookback_mode: str) -> date:
    """复刻 load_strategy_context 里 backtest_start_date 的推导，确定必须载入的最早日期。"""
    lo = strategy_lookback_range(target_date, lookback_mode)[0]
    lo = min(lo, target_date - timedelta(days=31))
    for mode in CROSS_VALIDATION_MODES:
        cand_start, cand_end = strategy_lookback_range(target_date, mode)
        lo = min(lo, cand_start, cand_start - timedelta(days=31))
        for cand in date_span(cand_start, cand_end):
            lo = min(lo, strategy_lookback_range(cand, mode)[0], cand - timedelta(days=31))
    return lo


class DataStore:
    """一段日期范围内开奖数据的聚合视图，提供按日期区间的计数查询。"""

    def __init__(self, start: date, end: date, seq_min: int, seq_max: int):
        self.start = start
        self.end = end
        self.n_days = (end - start).days + 1
        self.seq_min = seq_min
        self.seq_max = seq_max

        self.day_counts: dict[int, list[int]] = {di: [0] * SLOTS for di in range(self.n_days)}
        self.dom_counts: dict[int, dict[int, list[int]]] = {}
        self.balls: dict[int, dict[int, bytes]] = {di: {} for di in range(self.n_days)}
        self.row_count = 0
        self.seq_rows = 0

        self.cum_all: array | None = None
        self.cum_dom: dict[int, array] = {}
        self.cum_seq: dict[int, array] = {}
        self._shared: dict[tuple[int, str], tuple] = {}
        self._packs: dict[tuple[int, int, str], int] = {}

    # ---------- 载入 ----------

    def load(self, conn) -> None:
        """日维度计数走 SQL 聚合（每天 1 行 x 100 列），序号明细只取需要的序号区间。"""
        start_str = self.start.strftime("%Y%m%d")
        end_str = (self.end + timedelta(days=1)).strftime("%Y%m%d")
        projection = ", ".join(
            f"COALESCE(SUM(ball_{p} = {v}), 0)"
            for p in range(1, 11)
            for v in range(1, 11)
        )
        with conn.cursor(pymysql.cursors.Cursor) as cur:
            cur.execute(
                f"""
                SELECT LEFT(issue_no, 8), {projection}
                FROM lottery_record
                WHERE issue_no >= %s AND issue_no < %s
                GROUP BY LEFT(issue_no, 8)
                """,
                (start_str, end_str),
            )
            for row in cur:
                di = (parse_date(str(row[0])) - self.start).days
                if di < 0 or di >= self.n_days:
                    continue
                day = [int(value) for value in row[1 : 1 + SLOTS]]
                self.day_counts[di] = day
                self.dom_counts.setdefault((self.start + timedelta(days=di)).day, {})[di] = day

            columns = ", ".join(BALLS)
            cur.execute(
                f"""
                SELECT issue_no, {columns}
                FROM lottery_record
                WHERE issue_no >= %s AND issue_no < %s
                  AND CAST(SUBSTRING(issue_no, 9) AS UNSIGNED) BETWEEN %s AND %s
                """,
                (start_str, end_str, self.seq_min, self.seq_max),
            )
            for row in cur:
                issue_no = str(row[0])
                di = (parse_date(issue_no[:8]) - self.start).days
                if di < 0 or di >= self.n_days:
                    continue
                self.balls[di][int(issue_no[8:])] = bytes(row[1:11])
                self.seq_rows += 1
        self.row_count = sum(sum(day) for day in self.day_counts.values()) // 10
        self._build_prefix()

    def _build_prefix(self) -> None:
        size = (self.n_days + 1) * SLOTS
        cum = array("i", bytes(4 * size))
        prev = array("i", bytes(4 * SLOTS))
        for di in range(self.n_days):
            row = self.day_counts[di]
            for slot in range(SLOTS):
                prev[slot] += row[slot]
            off = (di + 1) * SLOTS
            cum[off : off + SLOTS] = prev
        self.cum_all = cum

        for dom, by_di in self.dom_counts.items():
            cum = array("i", bytes(4 * size))
            prev = array("i", bytes(4 * SLOTS))
            for di in range(self.n_days):
                row = by_di.get(di)
                if row:
                    for slot in range(SLOTS):
                        prev[slot] += row[slot]
                off = (di + 1) * SLOTS
                cum[off : off + SLOTS] = prev
            self.cum_dom[dom] = cum

    def _cum_seq_for(self, seq: int) -> array:
        cum = self.cum_seq.get(seq)
        if cum is not None:
            return cum
        size = (self.n_days + 1) * SLOTS
        cum = array("i", bytes(4 * size))
        prev = array("i", bytes(4 * SLOTS))
        for di in range(self.n_days):
            values = self.balls[di].get(seq)
            if values is not None:
                for p in range(10):
                    prev[p * 10 + values[p] - 1] += 1
            off = (di + 1) * SLOTS
            cum[off : off + SLOTS] = prev
        self.cum_seq[seq] = cum
        return cum

    # ---------- 查询 ----------

    def _clamp(self, a: int, b: int) -> tuple[int, int] | None:
        if b < a:
            return None
        a = max(a, 0)
        b = min(b, self.n_days - 1)
        if b < a:
            return None
        return a, b

    def range_all(self, a: int, b: int) -> list[int]:
        span = self._clamp(a, b)
        if span is None:
            return ZERO_SLOTS
        a, b = span
        cum = self.cum_all
        lo, hi = a * SLOTS, (b + 1) * SLOTS
        return [cum[hi + k] - cum[lo + k] for k in range(SLOTS)]

    def range_dom(self, a: int, b: int, dom: int) -> list[int]:
        span = self._clamp(a, b)
        if span is None:
            return ZERO_SLOTS
        a, b = span
        cum = self.cum_dom.get(dom)
        if cum is None:
            return ZERO_SLOTS
        lo, hi = a * SLOTS, (b + 1) * SLOTS
        return [cum[hi + k] - cum[lo + k] for k in range(SLOTS)]

    def range_seq(self, seq: int, a: int, b: int) -> list[int]:
        if seq < self.seq_min or seq > self.seq_max:
            return ZERO_SLOTS
        span = self._clamp(a, b)
        if span is None:
            return ZERO_SLOTS
        a, b = span
        cum = self._cum_seq_for(seq)
        lo, hi = a * SLOTS, (b + 1) * SLOTS
        return [cum[hi + k] - cum[lo + k] for k in range(SLOTS)]

    def actual(self, di: int, seq: int) -> bytes | None:
        if di < 0 or di >= self.n_days:
            return None
        return self.balls[di].get(seq)

    # ---------- 预测 ----------

    def _components(self, di: int, seq: int, mode: str) -> dict[str, list[int]]:
        shared = self._shared.get((di, mode))
        if shared is None:
            day = self.start + timedelta(days=di)
            lookback_start, lookback_end = strategy_lookback_range(day, mode)
            a = (lookback_start - self.start).days
            b = (lookback_end - self.start).days
            r30_a = (day - timedelta(days=31) - self.start).days
            r30_b = (day - timedelta(days=1) - self.start).days
            shared = (a, b, self.range_all(a, b), self.range_dom(a, b, day.day), self.range_all(r30_a, r30_b))
            self._shared[(di, mode)] = shared
        a, b, overall, same_day, recent_30d = shared
        return {
            "same_day": same_day,
            "same_seq": self.range_seq(seq, a, b),
            "recent_30d": recent_30d,
            "overall": overall,
        }

    def ranked(
        self, di: int, seq: int, mode: str, top_k: int, round_breakdown: bool = True
    ) -> list[list[tuple[float, int]]]:
        """复刻 app.py 的打分与排序。

        round_breakdown=True  -> assemble_position_analysis：分量先四舍五入到 2 位再加权（目标期/追号用）
        round_breakdown=False -> top5_maps_from_counts：分量原始值直接加权（回测窗口用）
        两者在临界并列时会给出不同的顺序，必须区分。
        """
        comps = self._components(di, seq, mode)
        same_day = comps["same_day"]
        same_seq = comps["same_seq"]
        recent = comps["recent_30d"]
        overall = comps["overall"]
        result: list[list[tuple[float, int]]] = []
        for p in range(10):
            base = p * 10
            csd = same_day[base : base + 10]
            css = same_seq[base : base + 10]
            cr = recent[base : base + 10]
            co = overall[base : base + 10]
            m_sd = max(csd) or 1
            m_ss = max(css) or 1
            m_r = max(cr) or 1
            m_o = max(co) or 1
            items: list[tuple[float, int]] = []
            if round_breakdown:
                for v in range(10):
                    b_sd = round(csd[v] / m_sd * 100, 2)
                    b_ss = round(css[v] / m_ss * 100, 2)
                    b_r = round(cr[v] / m_r * 100, 2)
                    b_o = round(co[v] / m_o * 100, 2)
                    score = round(b_sd * W_SD + b_ss * W_SS + b_r * W_R30 + b_o * W_OV, 2)
                    items.append((score, v + 1))
            else:
                for v in range(10):
                    b_sd = csd[v] / m_sd * 100
                    b_ss = css[v] / m_ss * 100
                    b_r = cr[v] / m_r * 100
                    b_o = co[v] / m_o * 100
                    score = round(b_sd * W_SD + b_ss * W_SS + b_r * W_R30 + b_o * W_OV, 2)
                    items.append((score, v + 1))
            items.sort(key=lambda item: (-item[0], item[1]))
            result.append(items)
        return result

    def packed(self, di: int, seq: int, mode: str, top_k: int) -> int:
        """把 11 个名次的 top_k 命中集合压成一个整数（每名次 10 bit）。"""
        key = (di, seq, mode)
        cached = self._packs.get(key)
        if cached is not None:
            return cached
        mask = 0
        for p, items in enumerate(self.ranked(di, seq, mode, top_k, round_breakdown=False)):
            shift = p * 10
            for _score, value in items[:top_k]:
                mask |= 1 << (shift + value - 1)
        self._packs[key] = mask
        return mask


_STORE_CACHE: list[DataStore] = []


def get_store(target_date: date, lookback_mode: str, seq_min: int, seq_max: int) -> DataStore:
    start = required_load_start(target_date, lookback_mode)
    for store in _STORE_CACHE:
        if store.start == start and store.end == target_date and store.seq_min == seq_min and store.seq_max == seq_max:
            return store
    store = DataStore(start, target_date, seq_min, seq_max)
    with pymysql.connect(**DB_CONFIG) as conn:
        store.load(conn)
    _STORE_CACHE.clear()
    _STORE_CACHE.append(store)
    return store


class BatchRunner:
    def __init__(
        self,
        target_date: date,
        seq_start: int = 540,
        seq_end: int = 1200,
        lookback_mode: str = "recent_2m",
        top_k: int = 5,
        position_count: int = 1,
        chase_count: int = 6,
        progress: Callable[[float, str], None] | None = None,
    ):
        self.target_date = target_date
        self.seq_start = seq_start
        self.seq_end = seq_end
        self.lookback_mode = lookback_mode
        self.top_k = top_k
        self.position_count = position_count
        self.chase_count = chase_count
        self.progress = progress or (lambda pct, msg: None)

    # ---------- 回测排行 ----------

    def _rank_mode(self, store: DataStore, mode: str, seq_start: int, avg_scores: list[float]) -> dict[str, Any]:
        cand_start, cand_end = strategy_lookback_range(self.target_date, mode)
        n_pos = 10
        wins = [0] * n_pos
        totals = [0] * n_pos
        firsts: list[list[int]] = [[] for _ in range(n_pos)]
        windows = 0
        chase = self.chase_count

        for cand in date_span(cand_start, cand_end):
            di = (cand - store.start).days
            if di < 0 or di >= store.n_days:
                continue
            packs = []
            acts = []
            ok = True
            for offset in range(chase):
                seq = seq_start + offset
                values = store.actual(di, seq)
                if values is None:
                    ok = False
                    break
                packs.append(store.packed(di, seq, mode, self.top_k))
                acts.append(values)
            if not ok:
                continue
            windows += 1
            for p in range(n_pos):
                shift = p * 10
                hit_steps = [(packs[i] >> (shift + acts[i][p] - 1)) & 1 for i in range(chase)]
                hit_count = sum(hit_steps)
                if hit_count:
                    wins[p] += 1
                    totals[p] += hit_count
                    firsts[p].append(hit_steps.index(1) + 1)

        entries = []
        for p in range(n_pos):
            first = firsts[p]
            entries.append(
                {
                    "position": p + 1,
                    "windows": windows,
                    "wins": wins[p],
                    "win_rate": round(wins[p] / windows * 100, 2) if windows else 0,
                    "total_hits": totals[p],
                    "avg_hits": round(totals[p] / windows, 3) if windows else 0,
                    "avg_first_hit_step": round(sum(first) / len(first), 2) if first else None,
                    "avg_score": avg_scores[p],
                }
            )
        entries.sort(
            key=lambda item: (
                -item["win_rate"],
                -item["avg_hits"],
                item["avg_first_hit_step"] if item["avg_first_hit_step"] is not None else 999,
                -item["avg_score"],
                item["position"],
            )
        )
        return {"windows": windows, "ranking": entries}

    # ---------- 主流程 ----------

    def run(self) -> dict[str, Any]:
        started = time.time()
        self.progress(0.02, "正在载入开奖数据…")
        store = get_store(self.target_date, self.lookback_mode, self.seq_start, self.seq_end + self.chase_count)
        load_seconds = time.time() - started

        target_di = (self.target_date - store.start).days
        chase = self.chase_count
        total = self.seq_end - self.seq_start + 1
        rows: list[dict[str, Any]] = []
        skipped: list[str] = []
        extreme_counter = {"全中": 0, "全不中": 0}
        recommended_counter: dict[int, int] = {p: 0 for p in range(1, 11)}
        processed = 0

        for index, seq_start in enumerate(range(self.seq_start, self.seq_end + 1)):
            if index % 25 == 0:
                pct = 0.05 + 0.93 * index / max(total, 1)
                self.progress(pct, f"已处理 {index}/{total} 个起始期号")
            issue_no = f"{self.target_date.strftime('%Y%m%d')}{format_sequence(seq_start)}"

            packs = []
            acts = []
            ok = True
            for offset in range(chase):
                seq = seq_start + offset
                values = store.actual(target_di, seq)
                if values is None:
                    ok = False
                    break
                packs.append(store.packed(target_di, seq, self.lookback_mode, self.top_k))
                acts.append(values)
            if not ok:
                skipped.append(issue_no)
                continue
            processed += 1

            # 目标期自身 6 期预测的 avg_score 作为回测排行的并列打破项
            ranked_target = [store.ranked(target_di, seq_start + i, self.lookback_mode, self.top_k) for i in range(chase)]
            avg_scores = [
                round(
                    sum(
                        sum(score for score, _ in ranked_target[i][p][:5]) / 5
                        for i in range(chase)
                    )
                    / chase,
                    2,
                )
                for p in range(10)
            ]

            cross_rankings = {
                mode: self._rank_mode(store, mode, seq_start, avg_scores)["ranking"]
                for mode in CROSS_VALIDATION_MODES
            }
            recommended, _chase_order, _detail = cross_validate_position(cross_rankings, self.lookback_mode)
            recommended_counter[recommended] += 1

            for p in range(10):
                shift = p * 10
                hit_steps = [(packs[i] >> (shift + acts[i][p] - 1)) & 1 for i in range(chase)]
                hit_count = sum(hit_steps)
                if hit_count not in (0, chase):
                    continue
                outcome = "全中" if hit_count == chase else "全不中"
                extreme_counter[outcome] += 1
                rows.append(
                    {
                        "target_date": self.target_date.strftime("%Y%m%d"),
                        "issue_no": issue_no,
                        "seq": seq_start,
                        "position": p + 1,
                        "is_recommended": p + 1 == recommended,
                        "recommended_position": recommended,
                        "result": outcome,
                        "hit_count": hit_count,
                        "predicted": [
                            [value for _score, value in ranked_target[i][p][: self.top_k]] for i in range(chase)
                        ],
                    }
                )

        self.progress(1.0, "完成")
        elapsed = time.time() - started
        return {
            "target_date": self.target_date.strftime("%Y%m%d"),
            "lookback_mode": self.lookback_mode,
            "lookback_label": STRATEGY_LOOKBACK_LABELS.get(self.lookback_mode, self.lookback_mode),
            "top_k": self.top_k,
            "position_count": self.position_count,
            "chase_count": chase,
            "seq_start": self.seq_start,
            "seq_end": self.seq_end,
            "data_start": store.start.strftime("%Y%m%d"),
            "data_rows": store.row_count,
            "processed_windows": processed,
            "skipped_windows": len(skipped),
            "skipped_sample": skipped[:10],
            "rows": rows,
            "summary": {
                "全中": extreme_counter["全中"],
                "全不中": extreme_counter["全不中"],
                "推荐名次分布": {str(k): v for k, v in recommended_counter.items() if v},
            },
            "timing": {"load_seconds": round(load_seconds, 2), "total_seconds": round(elapsed, 2)},
        }


TABLE_DDL = """
CREATE TABLE IF NOT EXISTS chase_batch_result (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  target_date CHAR(8) NOT NULL COMMENT '统计的日期 yyyyMMdd',
  issue_no VARCHAR(16) NOT NULL COMMENT '起始期号',
  seq_no INT NOT NULL COMMENT '起始序号',
  position TINYINT NOT NULL COMMENT '名次 1-10',
  is_recommended TINYINT NOT NULL DEFAULT 0 COMMENT '是否当期推荐名次',
  recommended_position TINYINT NULL COMMENT '当期推荐名次',
  result VARCHAR(8) NOT NULL COMMENT '全中/全不中',
  hit_count TINYINT NOT NULL COMMENT '6期命中数',
  predicted TEXT NULL COMMENT '6期预测号码 JSON',
  chase_count TINYINT NOT NULL DEFAULT 6,
  top_k TINYINT NOT NULL DEFAULT 5,
  lookback_mode VARCHAR(20) NOT NULL DEFAULT 'recent_2m',
  create_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uk_batch (target_date, issue_no, position, lookback_mode, top_k, chase_count),
  KEY idx_date (target_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
"""


def save_result(result: dict[str, Any]) -> int:
    rows = result["rows"]
    if not rows:
        return 0
    payload = [
        (
            row["target_date"],
            row["issue_no"],
            row["seq"],
            row["position"],
            1 if row["is_recommended"] else 0,
            row["recommended_position"],
            row["result"],
            row["hit_count"],
            json.dumps(row["predicted"], ensure_ascii=False),
            result["chase_count"],
            result["top_k"],
            result["lookback_mode"],
        )
        for row in rows
    ]
    with pymysql.connect(**DB_CONFIG) as conn:
        with conn.cursor() as cur:
            cur.execute(TABLE_DDL)
            # 只覆盖本次统计的序号区间，避免分区间多次跑时互相删除
            cur.execute(
                """
                DELETE FROM chase_batch_result
                WHERE target_date = %s AND lookback_mode = %s AND top_k = %s AND chase_count = %s
                  AND seq_no BETWEEN %s AND %s
                """,
                (
                    result["target_date"],
                    result["lookback_mode"],
                    result["top_k"],
                    result["chase_count"],
                    result["seq_start"],
                    result["seq_end"],
                ),
            )
            cur.executemany(
                """
                INSERT INTO chase_batch_result
                  (target_date, issue_no, seq_no, position, is_recommended, recommended_position,
                   result, hit_count, predicted, chase_count, top_k, lookback_mode)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                """,
                payload,
            )
        conn.commit()
    return len(payload)


def write_csv(result: dict[str, Any], path: str) -> None:
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["期号", "名次", "是否推荐名次", "全中/全不中", "命中数", "推荐名次"])
        for row in result["rows"]:
            writer.writerow(
                [
                    row["issue_no"],
                    row["position"],
                    "是" if row["is_recommended"] else "否",
                    row["result"],
                    row["hit_count"],
                    row["recommended_position"],
                ]
            )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="批量追号统计")
    parser.add_argument("--date", required=True, help="统计日期 yyyyMMdd，例如 20260917")
    parser.add_argument("--seq-start", type=int, default=540)
    parser.add_argument("--seq-end", type=int, default=1200)
    parser.add_argument("--lookback", default="recent_2m", choices=list(STRATEGY_LOOKBACK_LABELS))
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--position-count", type=int, default=1)
    parser.add_argument("--chase-count", type=int, default=6)
    parser.add_argument("--save", action="store_true", help="结果写入 chase_batch_result 表")
    parser.add_argument("--json-out")
    parser.add_argument("--csv-out")
    args = parser.parse_args(argv)

    def progress(pct: float, msg: str) -> None:
        sys.stdout.write(f"\r[{pct * 100:5.1f}%] {msg}")
        sys.stdout.flush()

    runner = BatchRunner(
        parse_date(args.date),
        seq_start=args.seq_start,
        seq_end=args.seq_end,
        lookback_mode=args.lookback,
        top_k=args.top_k,
        position_count=args.position_count,
        chase_count=args.chase_count,
        progress=progress,
    )
    result = runner.run()
    print()
    print(f"日期 {result['target_date']}  数据起点 {result['data_start']}  载入 {result['data_rows']} 条")
    print(
        f"处理窗口 {result['processed_windows']}，跳过 {result['skipped_windows']}；"
        f"全中 {result['summary']['全中']} 条，全不中 {result['summary']['全不中']} 条"
    )
    print(f"推荐名次分布 {result['summary']['推荐名次分布']}")
    print(f"耗时：载入 {result['timing']['load_seconds']}s，合计 {result['timing']['total_seconds']}s")

    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as fh:
            json.dump(result, fh, ensure_ascii=False, indent=2)
        print(f"JSON -> {args.json_out}")
    if args.csv_out:
        write_csv(result, args.csv_out)
        print(f"CSV  -> {args.csv_out}")
    if args.save:
        count = save_result(result)
        print(f"落库 chase_batch_result：{count} 行")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

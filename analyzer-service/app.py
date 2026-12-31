from __future__ import annotations

import json
import os
import threading
import uuid
from calendar import monthrange
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

import pymysql


DB_CONFIG = {
    "host": os.getenv("LOTTERY_DB_HOST", "81.71.97.153"),
    "port": int(os.getenv("LOTTERY_DB_PORT", "3306")),
    "user": os.getenv("LOTTERY_DB_USER", "root"),
    "password": os.getenv("LOTTERY_DB_PASSWORD", "123456"),
    "database": os.getenv("LOTTERY_DB_NAME", "lottery_db"),
    "charset": "utf8mb4",
    "connect_timeout": 10,
    "read_timeout": 60,
    "cursorclass": pymysql.cursors.DictCursor,
}

BALLS = [f"ball_{i}" for i in range(1, 11)]
POSITION_WEIGHTS = {
    "same_day": 0.10,
    "same_seq": 0.40,
    "recent_30d": 0.30,
    "overall": 0.20,
}


class InputError(ValueError):
    pass


def previous_months(yyyymm: str, count: int) -> list[str]:
    year = int(yyyymm[:4])
    month = int(yyyymm[4:6])
    months: list[str] = []
    for _ in range(count):
        month -= 1
        if month == 0:
            year -= 1
            month = 12
        months.append(f"{year:04d}{month:02d}")
    return list(reversed(months))


STRATEGY_LOOKBACK_LABELS = {
    "recent_1m": "近一个月",
    "recent_2m": "近两个月",
    "previous_month": "上个月",
}

# 推荐名次交叉验证：同时在以下三个回看区间的回测中排名靠前的名次才被推荐
CROSS_VALIDATION_MODES = ("recent_1m", "recent_2m", "previous_month")
CROSS_VALIDATION_TOP_K = 3


def move_months(value: date, offset: int) -> date:
    month_index = value.year * 12 + value.month - 1 + offset
    year, month_index = divmod(month_index, 12)
    month = month_index + 1
    day = min(value.day, monthrange(year, month)[1])
    return date(year, month, day)


def strategy_lookback_range(target_date: date, lookback_mode: str) -> tuple[date, date]:
    if lookback_mode not in STRATEGY_LOOKBACK_LABELS:
        raise InputError("回看范围无效")

    end_date = target_date - timedelta(days=1)
    if lookback_mode == "previous_month":
        current_month_start = target_date.replace(day=1)
        return move_months(current_month_start, -1), current_month_start - timedelta(days=1)

    month_count = 1 if lookback_mode == "recent_1m" else 2
    return move_months(target_date, -month_count), end_date


def months_between(start_date: date, end_date: date) -> list[str]:
    months: list[str] = []
    cursor = start_date.replace(day=1)
    end_month = end_date.replace(day=1)
    while cursor <= end_month:
        months.append(cursor.strftime("%Y%m"))
        cursor = move_months(cursor, 1)
    return months


def validate_issue(issue_no: str) -> None:
    if len(issue_no) < 11 or not issue_no.isdigit():
        raise InputError("invalid issue format, e.g. 20260901661")
    year, month, day = int(issue_no[:4]), int(issue_no[4:6]), int(issue_no[6:8])
    if not (1 <= month <= 12):
        raise InputError("issue month invalid")
    if not (1 <= day <= monthrange(year, month)[1]):
        raise InputError("issue date invalid")


def connect():
    return pymysql.connect(**DB_CONFIG)


def position_count_sql(where_sql: str) -> str:
    parts = []
    for idx, ball in enumerate(BALLS, start=1):
        parts.append(
            f"""
            SELECT {idx} AS position, {ball} AS value, COUNT(*) AS cnt
            FROM lottery_record
            WHERE {where_sql}
            GROUP BY {ball}
            """
        )
    return " UNION ALL ".join(parts)


def fetch_counts(cur, where_sql: str, params: tuple[Any, ...]) -> dict[int, dict[int, int]]:
    cur.execute(position_count_sql(where_sql), params * len(BALLS))
    counts = {pos: {val: 0 for val in range(1, 11)} for pos in range(1, 11)}
    for row in cur.fetchall():
        counts[int(row["position"])][int(row["value"])] = int(row["cnt"])
    return counts


def empty_counts() -> dict[int, dict[int, int]]:
    return {pos: {val: 0 for val in range(1, 11)} for pos in range(1, 11)}


def add_row_counts(counts: dict[int, dict[int, int]], row: dict[str, Any]) -> None:
    for pos in range(1, 11):
        counts[pos][int(row[f"ball_{pos}"])] += 1


def add_counts_into(
    target: dict[int, dict[int, int]],
    source: dict[int, dict[int, int]],
) -> None:
    for pos in range(1, 11):
        target_pos = target[pos]
        source_pos = source[pos]
        for value in range(1, 11):
            target_pos[value] += source_pos[value]


def date_range_counts(
    daily_counts: dict[date, dict[int, dict[int, int]]],
    start_date: date,
    end_date: date,
    day_of_month: int | None = None,
) -> dict[int, dict[int, int]]:
    counts = empty_counts()
    cursor = start_date
    while cursor <= end_date:
        if day_of_month is None or cursor.day == day_of_month:
            source = daily_counts.get(cursor)
            if source:
                add_counts_into(counts, source)
        cursor += timedelta(days=1)
    return counts


def count_projection() -> str:
    return ", ".join(
        f"COALESCE(SUM({ball} = {value}), 0) AS p{position}v{value}"
        for position, ball in enumerate(BALLS, start=1)
        for value in range(1, 11)
    )


def counts_from_aggregate(row: dict[str, Any] | None) -> dict[int, dict[int, int]]:
    counts = empty_counts()
    if not row:
        return counts
    for position in range(1, 11):
        for value in range(1, 11):
            counts[position][value] = int(row.get(f"p{position}v{value}") or 0)
    return counts


def fetch_backtest_aggregates(
    cur,
    start_date: str,
    end_date_exclusive: str,
    seq_values: list[str],
) -> tuple[dict[date, dict[int, dict[int, int]]], dict[str, dict[date, dict[int, dict[int, int]]]]]:
    projection = count_projection()
    cur.execute(
        f"""
        SELECT LEFT(issue_no, 8) AS issue_date, {projection}
        FROM lottery_record
        WHERE issue_no >= %s AND issue_no < %s
        GROUP BY LEFT(issue_no, 8)
        """,
        (start_date, end_date_exclusive),
    )
    daily_counts = {}
    for row in cur.fetchall():
        issue_date = row["issue_date"]
        row_date = date(int(issue_date[:4]), int(issue_date[4:6]), int(issue_date[6:8]))
        daily_counts[row_date] = counts_from_aggregate(row)

    daily_seq_counts = {seq: {} for seq in seq_values}
    placeholders = ",".join(["%s"] * len(seq_values))
    cur.execute(
        f"""
        SELECT LEFT(issue_no, 8) AS issue_date, SUBSTRING(issue_no, 9) AS seq,
               {projection}
        FROM lottery_record
        WHERE issue_no >= %s AND issue_no < %s
          AND SUBSTRING(issue_no, 9) IN ({placeholders})
        GROUP BY LEFT(issue_no, 8), SUBSTRING(issue_no, 9)
        """,
        (start_date, end_date_exclusive, *seq_values),
    )
    for row in cur.fetchall():
        issue_date = row["issue_date"]
        row_date = date(int(issue_date[:4]), int(issue_date[4:6]), int(issue_date[6:8]))
        daily_seq_counts[str(row["seq"])][row_date] = counts_from_aggregate(row)
    return daily_counts, daily_seq_counts


def fetch_strategy_counts(
    cur,
    lookback_start: str,
    lookback_end_exclusive: str,
    recent_start: str,
    recent_end_exclusive: str,
    target_day: str,
    seq_values: list[str],
) -> tuple[
    dict[int, dict[int, int]],
    dict[int, dict[int, int]],
    dict[int, dict[int, int]],
    dict[str, dict[int, dict[int, int]]],
]:
    projection = count_projection()
    scope_queries = [
        (
            "same_day",
            "issue_no >= %s AND issue_no < %s AND SUBSTRING(issue_no, 7, 2) = %s",
            (lookback_start, lookback_end_exclusive, target_day),
        ),
        (
            "recent_30d",
            "issue_no >= %s AND issue_no < %s",
            (recent_start, recent_end_exclusive),
        ),
        (
            "overall",
            "issue_no >= %s AND issue_no < %s",
            (lookback_start, lookback_end_exclusive),
        ),
    ]
    scope_sql = []
    scope_params: list[Any] = []
    for scope, where_sql, params in scope_queries:
        scope_sql.append(f"SELECT %s AS scope, {projection} FROM lottery_record WHERE {where_sql}")
        scope_params.extend([scope, *params])
    cur.execute(" UNION ALL ".join(scope_sql), tuple(scope_params))
    aggregates = {row["scope"]: counts_from_aggregate(row) for row in cur.fetchall()}

    placeholders = ",".join(["%s"] * len(seq_values))
    cur.execute(
        f"""
        SELECT SUBSTRING(issue_no, 9) AS seq, {projection}
        FROM lottery_record
        WHERE issue_no >= %s
          AND issue_no < %s
          AND SUBSTRING(issue_no, 9) IN ({placeholders})
        GROUP BY SUBSTRING(issue_no, 9)
        """,
        (lookback_start, lookback_end_exclusive, *seq_values),
    )
    same_seq_counts = {
        seq: counts_from_aggregate(None)
        for seq in seq_values
    }
    for row in cur.fetchall():
        same_seq_counts[str(row["seq"])] = counts_from_aggregate(row)

    return (
        aggregates["same_day"],
        aggregates["recent_30d"],
        aggregates["overall"],
        same_seq_counts,
    )


def fetch_counts_for_sequences(
    cur,
    start_month: str,
    end_month: str,
    seq_values: list[str],
) -> dict[str, dict[int, dict[int, int]]]:
    if not seq_values:
        return {}

    placeholders = ",".join(["%s"] * len(seq_values))
    parts = []
    params: list[Any] = []
    for idx, ball in enumerate(BALLS, start=1):
        parts.append(
            f"""
            SELECT SUBSTRING(issue_no, 9) AS seq, {idx} AS position, {ball} AS value, COUNT(*) AS cnt
            FROM lottery_record
            WHERE issue_no >= %s
              AND issue_no < %s
              AND SUBSTRING(issue_no, 9) IN ({placeholders})
            GROUP BY SUBSTRING(issue_no, 9), {ball}
            """
        )
        params.extend([start_month, end_month, *seq_values])

    cur.execute(" UNION ALL ".join(parts), tuple(params))
    counts = {seq: empty_counts() for seq in seq_values}
    for row in cur.fetchall():
        seq = str(row["seq"])
        counts.setdefault(seq, empty_counts())[int(row["position"])][int(row["value"])] = int(row["cnt"])
    return counts


def load_strategy_context(
    issue_no: str,
    lookback_mode: str,
    chase_count: int,
) -> dict[str, Any]:
    issue_no = issue_no.strip()
    validate_issue(issue_no)
    chase_count = min(max(int(chase_count), 1), 12)

    target_date = date(int(issue_no[:4]), int(issue_no[4:6]), int(issue_no[6:8]))
    target_day = issue_no[6:8]
    target_seq = int(issue_no[8:])
    seq_values = [format_sequence(target_seq + offset) for offset in range(chase_count)]

    lookback_start_date, lookback_end_date = strategy_lookback_range(target_date, lookback_mode)
    recent_start_date = target_date - timedelta(days=31)
    recent_end_date = target_date - timedelta(days=1)
    months = months_between(lookback_start_date, lookback_end_date)

    # 交叉验证需要三个回看区间的候选窗口，聚合数据按三区间并集的最早需求加载
    backtest_start_date = lookback_start_date
    candidate_union_start = lookback_start_date
    candidate_union_end = lookback_end_date
    for cross_mode in CROSS_VALIDATION_MODES:
        mode_start, mode_end = strategy_lookback_range(target_date, cross_mode)
        candidate_union_start = min(candidate_union_start, mode_start)
        candidate_union_end = max(candidate_union_end, mode_end)
        candidate_date = mode_start
        while candidate_date <= mode_end:
            historical_start, _ = strategy_lookback_range(candidate_date, cross_mode)
            backtest_start_date = min(backtest_start_date, historical_start)
            backtest_start_date = min(backtest_start_date, candidate_date - timedelta(days=31))
            candidate_date += timedelta(days=1)

    issue_rows: dict[str, dict[str, Any]] = {}
    chase_windows: dict[str, dict[int, dict[str, Any]]] = {}
    backtest_rows: list[dict[str, Any]] = []
    daily_counts: dict[date, dict[int, dict[int, int]]] = {}
    daily_seq_counts: dict[str, dict[date, dict[int, dict[int, int]]]] = {}

    with connect() as conn:
        with conn.cursor() as cur:
            daily_counts, daily_seq_counts = fetch_backtest_aggregates(
                cur,
                backtest_start_date.strftime("%Y%m%d"),
                target_date.strftime("%Y%m%d"),
                seq_values,
            )
            overall_counts = date_range_counts(daily_counts, lookback_start_date, lookback_end_date)
            same_day_counts = date_range_counts(
                daily_counts, lookback_start_date, lookback_end_date, int(target_day)
            )
            recent_30d_counts = date_range_counts(daily_counts, recent_start_date, recent_end_date)
            same_seq_counts_map = {
                seq: date_range_counts(daily_seq_counts[seq], lookback_start_date, lookback_end_date)
                for seq in seq_values
            }

            cur.execute(
                f"""
                SELECT LEFT(issue_no, 6) AS month, COUNT(*) AS records,
                       COUNT(DISTINCT LEFT(issue_no, 8)) AS days,
                       MIN(issue_no) AS min_issue, MAX(issue_no) AS max_issue
                FROM lottery_record
                WHERE issue_no >= %s AND issue_no < %s
                GROUP BY LEFT(issue_no, 6)
                ORDER BY month
                """,
                (
                    lookback_start_date.strftime("%Y%m%d"),
                    (lookback_end_date + timedelta(days=1)).strftime("%Y%m%d"),
                ),
            )
            coverage = cur.fetchall()

            placeholders = ",".join(["%s"] * len(seq_values))
            cur.execute(
                f"""
                SELECT issue_no, {",".join(BALLS)}
                FROM lottery_record
                WHERE issue_no IN ({placeholders})
                """,
                tuple(f"{issue_no[:8]}{seq}" for seq in seq_values),
            )
            for row in cur.fetchall():
                issue_rows[row["issue_no"]] = row

            cur.execute(
                f"""
                SELECT issue_no, {",".join(BALLS)}
                FROM lottery_record
                WHERE issue_no >= %s
                  AND issue_no < %s
                  AND SUBSTRING(issue_no, 9) IN ({placeholders})
                ORDER BY issue_no
                """,
                (
                    candidate_union_start.strftime("%Y%m%d"),
                    (candidate_union_end + timedelta(days=1)).strftime("%Y%m%d"),
                    *seq_values,
                ),
            )
            backtest_rows = cur.fetchall()

    lookback_start = lookback_start_date.strftime("%Y%m%d")
    lookback_end_exclusive = (lookback_end_date + timedelta(days=1)).strftime("%Y%m%d")
    for row in backtest_rows:
        issue = row["issue_no"]
        if lookback_start <= issue < lookback_end_exclusive:
            seq_num = int(issue[8:])
            offset = seq_num - target_seq
            if 0 <= offset < chase_count:
                chase_windows.setdefault(issue[:8], {})[offset] = row

    analogs = [
        issue_rows[issue]
        for issue in (f"{month}{target_day}{format_sequence(target_seq)}" for month in months)
        if issue in issue_rows
    ]

    return {
        "issue_no": issue_no,
        "target_seq": f"{target_seq}",
        "months": months,
        "lookback_mode": lookback_mode,
        "lookback_label": STRATEGY_LOOKBACK_LABELS[lookback_mode],
        "lookback_range": {
            "start": lookback_start_date.strftime("%Y%m%d"),
            "end": lookback_end_date.strftime("%Y%m%d"),
        },
        "recent_range": {
            "start": recent_start_date.strftime("%Y%m%d"),
            "end": recent_end_date.strftime("%Y%m%d"),
        },
        "same_day_counts": same_day_counts,
        "recent_30d_counts": recent_30d_counts,
        "overall_counts": overall_counts,
        "same_seq_counts_map": same_seq_counts_map,
        "coverage": coverage,
        "analogs": analogs,
        "actual": issue_rows.get(issue_no),
        "issue_rows": issue_rows,
        "chase_windows": chase_windows,
        "backtest_rows": backtest_rows,
        "daily_counts": daily_counts,
        "daily_seq_counts": daily_seq_counts,
    }


def component_scores(counts: dict[int, dict[int, int]]) -> dict[int, dict[int, float]]:
    scores = {pos: {} for pos in range(1, 11)}
    for pos, value_counts in counts.items():
        max_count = max(value_counts.values()) or 1
        for value, cnt in value_counts.items():
            scores[pos][value] = cnt / max_count * 100
    return scores


def build_position_base(issue_no: str, months_back: int = 3, include_analogs: bool = True) -> dict[str, Any]:
    issue_no = issue_no.strip()
    validate_issue(issue_no)
    months_back = min(max(int(months_back), 1), 6)

    target_date = date(int(issue_no[:4]), int(issue_no[4:6]), int(issue_no[6:8]))
    target_month = issue_no[:6]
    target_day = issue_no[6:8]
    target_seq = issue_no[8:]

    months = previous_months(target_month, months_back)
    start_month = months[0]
    end_month = target_month
    range_where = "issue_no >= %s AND issue_no < %s"
    range_params = (start_month, end_month)

    recent_start = (target_date - timedelta(days=31)).strftime("%Y%m%d")
    recent_end = (target_date - timedelta(days=1)).strftime("%Y%m%d")

    with connect() as conn:
        with conn.cursor() as cur:
            same_day_counts = fetch_counts(
                cur,
                f"{range_where} AND SUBSTRING(issue_no, 7, 2) = %s",
                (*range_params, target_day),
            )
            recent_30d_counts = fetch_counts(
                cur,
                "LEFT(issue_no, 8) BETWEEN %s AND %s",
                (recent_start, recent_end),
            )
            overall_counts = fetch_counts(cur, range_where, range_params)

            cur.execute(
                """
                SELECT LEFT(issue_no, 6) AS month, COUNT(*) AS records,
                       COUNT(DISTINCT LEFT(issue_no, 8)) AS days,
                       MIN(issue_no) AS min_issue, MAX(issue_no) AS max_issue
                FROM lottery_record
                WHERE issue_no >= %s AND issue_no < %s
                GROUP BY LEFT(issue_no, 6)
                ORDER BY month
                """,
                range_params,
            )
            coverage = cur.fetchall()

            analogs = []
            if include_analogs:
                cur.execute(
                    f"""
                    SELECT issue_no, {",".join(BALLS)}
                    FROM lottery_record
                    WHERE issue_no IN ({",".join(["%s"] * months_back)})
                    ORDER BY issue_no
                    """,
                    tuple(f"{month}{target_day}{target_seq}" for month in months),
                )
                analogs = cur.fetchall()

            cur.execute(
                f"SELECT issue_no, {','.join(BALLS)} FROM lottery_record WHERE issue_no = %s",
                (issue_no,),
            )
            actual = cur.fetchone()

    return {
        "issue_no": issue_no,
        "target_seq": target_seq,
        "months": months,
        "start_month": start_month,
        "end_month": end_month,
        "recent_range": {"start": recent_start, "end": recent_end},
        "same_day_counts": same_day_counts,
        "recent_30d_counts": recent_30d_counts,
        "overall_counts": overall_counts,
        "coverage": coverage,
        "analogs": analogs,
        "actual": actual,
    }


def assemble_position_analysis(
    base: dict[str, Any],
    same_seq_counts: dict[int, dict[int, int]],
    actual: dict[str, Any] | None = None,
    top_k: int = 5,
) -> dict[str, Any]:
    actual_row = base["actual"] if actual is None else actual
    top_k = min(max(int(top_k), 1), 10)
    components = {
        "same_day": component_scores(base["same_day_counts"]),
        "same_seq": component_scores(same_seq_counts),
        "recent_30d": component_scores(base["recent_30d_counts"]),
        "overall": component_scores(base["overall_counts"]),
    }

    positions = []
    for pos in range(1, 11):
        ranked = []
        for value in range(1, 11):
            breakdown = {key: round(components[key][pos][value], 2) for key in POSITION_WEIGHTS}
            score = sum(breakdown[key] * POSITION_WEIGHTS[key] for key in POSITION_WEIGHTS)
            ranked.append(
                {
                    "value": value,
                    "score": round(score, 2),
                    "counts": {
                        "same_day": base["same_day_counts"][pos][value],
                        "same_seq": same_seq_counts[pos][value],
                        "recent_30d": base["recent_30d_counts"][pos][value],
                        "overall": base["overall_counts"][pos][value],
                    },
                    "breakdown": breakdown,
                    "actual_hit": bool(actual_row and actual_row[f"ball_{pos}"] == value),
                }
            )
        ranked.sort(key=lambda item: (-item["score"], item["value"]))
        positions.append({"position": pos, "top5": ranked[:5], "top_k": ranked[:top_k]})

    return {
        "issue_no": base["issue_no"],
        "target_seq": base["target_seq"],
        "recent_range": base["recent_range"],
        "months": base["months"],
        "weights": POSITION_WEIGHTS,
        "coverage": base["coverage"],
        "analogs": base["analogs"],
        "actual": actual_row,
        "positions": positions,
    }


def build_position_analysis(issue_no: str, months_back: int = 3) -> dict[str, Any]:
    base = build_position_base(issue_no, months_back, include_analogs=True)
    target_seq = base["target_seq"]
    with connect() as conn:
        with conn.cursor() as cur:
            same_seq_counts = fetch_counts(
                cur,
                "issue_no >= %s AND issue_no < %s AND SUBSTRING(issue_no, 9) = %s",
                (base["start_month"], base["end_month"], target_seq),
            )
    return assemble_position_analysis(base, same_seq_counts)


def format_sequence(seq_num: int) -> str:
    return f"{seq_num:03d}" if seq_num < 1000 else str(seq_num)


def consecutive_issue_nos(issue_no: str, count: int) -> list[str]:
    date_prefix = issue_no[:8]
    seq_start = int(issue_no[8:])
    return [f"{date_prefix}{format_sequence(seq_start + offset)}" for offset in range(count)]


def fetch_actuals(issue_nos: list[str]) -> dict[str, dict[str, Any]]:
    if not issue_nos:
        return {}
    placeholders = ",".join(["%s"] * len(issue_nos))
    with connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT issue_no, {','.join(BALLS)} FROM lottery_record WHERE issue_no IN ({placeholders})",
                tuple(issue_nos),
            )
            return {row["issue_no"]: row for row in cur.fetchall()}


def position_top5_map(analysis: dict[str, Any]) -> dict[int, list[int]]:
    return {
        pos["position"]: [item["value"] for item in (pos.get("top_k") or pos["top5"])]
        for pos in analysis["positions"]
    }


def position_avg_scores(analyses: list[dict[str, Any]]) -> dict[int, float]:
    scores = {pos: [] for pos in range(1, 11)}
    for analysis in analyses:
        for position in analysis["positions"]:
            scores[position["position"]].append(
                sum(item["score"] for item in position["top5"]) / len(position["top5"])
            )
    return {pos: round(sum(values) / len(values), 2) if values else 0 for pos, values in scores.items()}


def build_run_rows(
    issue_nos: list[str],
    top5_maps: list[dict[int, list[int]]],
    position: int | list[int],
    actuals: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    positions = [position] if isinstance(position, int) else list(position)
    actuals = actuals or fetch_actuals(issue_nos)
    cumulative_hits = 0
    rows = []
    for index, issue in enumerate(issue_nos):
        actual = actuals.get(issue)
        picks = []
        hit_any = False
        for pos in positions:
            values = top5_maps[index][pos]
            actual_value = actual.get(f"ball_{pos}") if actual else None
            hit = bool(actual_value is not None and actual_value in values)
            hit_any = hit_any or hit
            picks.append(
                {
                    "position": pos,
                    "top": values,
                    "actual_value": actual_value,
                    "hit": hit,
                }
            )
        cumulative_hits += int(hit_any)
        rows.append(
            {
                "step": index + 1,
                "issue_no": issue,
                "position": positions[0],
                "positions": positions,
                "top5": picks[0]["top"],
                "picks": picks,
                "actual_value": picks[0]["actual_value"],
                "hit": hit_any,
                "status": "hit" if hit_any else ("miss" if actual else "pending"),
                "cumulative_hits": cumulative_hits,
            }
        )
    return rows


def backtest_positions(
    issue_no: str,
    analyses: list[dict[str, Any]],
    months_back: int,
    chase_count: int,
) -> list[dict[str, Any]]:
    target_seq = int(issue_no[8:])
    target_month = issue_no[:6]
    months = previous_months(target_month, months_back)
    start_month = months[0]
    end_month = target_month
    seq_end = target_seq + chase_count - 1
    top5_by_step = [position_top5_map(analysis) for analysis in analyses]
    avg_scores = position_avg_scores(analyses)

    with connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT issue_no, {",".join(BALLS)}
                FROM lottery_record
                WHERE issue_no >= %s
                  AND issue_no < %s
                  AND CAST(SUBSTRING(issue_no, 9) AS UNSIGNED) BETWEEN %s AND %s
                ORDER BY issue_no
                """,
                (start_month, end_month, target_seq, seq_end),
            )
            rows = cur.fetchall()

    by_date: dict[str, dict[int, dict[str, Any]]] = {}
    for row in rows:
        seq_num = int(row["issue_no"][8:])
        offset = seq_num - target_seq
        if 0 <= offset < chase_count:
            by_date.setdefault(row["issue_no"][:8], {})[offset] = row

    valid_windows = [items for items in by_date.values() if all(offset in items for offset in range(chase_count))]
    ranking = []
    for position in range(1, 11):
        wins = 0
        total_hits = 0
        first_hit_steps = []
        for window in valid_windows:
            window_hits = []
            for offset in range(chase_count):
                actual_value = window[offset][f"ball_{position}"]
                window_hits.append(actual_value in top5_by_step[offset][position])
            hit_count = sum(window_hits)
            if hit_count:
                wins += 1
                total_hits += hit_count
                first_hit_steps.append(window_hits.index(True) + 1)

        total_windows = len(valid_windows)
        ranking.append(
            {
                "position": position,
                "windows": total_windows,
                "wins": wins,
                "win_rate": round(wins / total_windows * 100, 2) if total_windows else 0,
                "total_hits": total_hits,
                "avg_hits": round(total_hits / total_windows, 3) if total_windows else 0,
                "avg_first_hit_step": round(sum(first_hit_steps) / len(first_hit_steps), 2) if first_hit_steps else None,
                "avg_score": avg_scores[position],
            }
        )

    ranking.sort(
        key=lambda item: (
            -item["win_rate"],
            -item["avg_hits"],
            item["avg_first_hit_step"] if item["avg_first_hit_step"] is not None else 999,
            -item["avg_score"],
            item["position"],
        )
    )
    return ranking


def backtest_positions_from_windows(
    issue_no: str,
    analyses: list[dict[str, Any]],
    chase_windows: dict[str, dict[int, dict[str, Any]]],
    chase_count: int,
) -> list[dict[str, Any]]:
    target_seq = int(issue_no[8:])
    top5_by_step = [position_top5_map(analysis) for analysis in analyses]
    avg_scores = position_avg_scores(analyses)

    valid_windows = [items for items in chase_windows.values() if all(offset in items for offset in range(chase_count))]
    ranking = []
    for position in range(1, 11):
        wins = 0
        total_hits = 0
        first_hit_steps = []
        for window in valid_windows:
            window_hits = []
            for offset in range(chase_count):
                actual_value = window[offset][f"ball_{position}"]
                window_hits.append(actual_value in top5_by_step[offset][position])
            hit_count = sum(window_hits)
            if hit_count:
                wins += 1
                total_hits += hit_count
                first_hit_steps.append(window_hits.index(True) + 1)

        total_windows = len(valid_windows)
        ranking.append(
            {
                "position": position,
                "windows": total_windows,
                "wins": wins,
                "win_rate": round(wins / total_windows * 100, 2) if total_windows else 0,
                "total_hits": total_hits,
                "avg_hits": round(total_hits / total_windows, 3) if total_windows else 0,
                "avg_first_hit_step": round(sum(first_hit_steps) / len(first_hit_steps), 2) if first_hit_steps else None,
                "avg_score": avg_scores[position],
            }
        )

    ranking.sort(
        key=lambda item: (
            -item["win_rate"],
            -item["avg_hits"],
            item["avg_first_hit_step"] if item["avg_first_hit_step"] is not None else 999,
            -item["avg_score"],
            item["position"],
        )
    )
    return ranking


def top5_maps_from_counts(
    same_day_counts: dict[int, dict[int, int]],
    same_seq_counts: dict[int, dict[int, int]],
    recent_30d_counts: dict[int, dict[int, int]],
    overall_counts: dict[int, dict[int, int]],
    top_k: int = 5,
) -> tuple[dict[int, list[int]], dict[int, float]]:
    components = {
        "same_day": component_scores(same_day_counts),
        "same_seq": component_scores(same_seq_counts),
        "recent_30d": component_scores(recent_30d_counts),
        "overall": component_scores(overall_counts),
    }
    top5_maps: dict[int, list[int]] = {}
    avg_scores: dict[int, float] = {}
    for position in range(1, 11):
        ranked = []
        for value in range(1, 11):
            score = sum(
                components[key][position][value] * POSITION_WEIGHTS[key]
                for key in POSITION_WEIGHTS
            )
            ranked.append({"value": value, "score": round(score, 2)})
        ranked.sort(key=lambda item: (-item["score"], item["value"]))
        top_k = min(max(int(top_k), 1), 10)
        top5_maps[position] = [item["value"] for item in ranked[:top_k]]
        avg_scores[position] = round(
            sum(item["score"] for item in ranked[:top_k]) / top_k,
            2,
        )
    return top5_maps, avg_scores


def collect_backtest_windows(
    issue_no: str,
    lookback_mode: str,
    rows: list[dict[str, Any]],
    chase_count: int,
    daily_counts: dict[date, dict[int, dict[int, int]]] | None = None,
    daily_seq_counts: dict[str, dict[date, dict[int, dict[int, int]]]] | None = None,
    top_k: int = 5,
) -> list[tuple[dict[int, dict[str, Any]], dict[int, dict[int, list[int]]]]]:
    target_date = date(int(issue_no[:4]), int(issue_no[4:6]), int(issue_no[6:8]))
    target_seq = int(issue_no[8:])
    seq_values = [format_sequence(target_seq + offset) for offset in range(chase_count)]
    candidate_start, candidate_end = strategy_lookback_range(target_date, lookback_mode)

    rows_by_issue = {}
    use_precomputed_counts = daily_counts is not None and daily_seq_counts is not None
    daily_counts = daily_counts or {}
    daily_seq_counts = daily_seq_counts or {seq: {} for seq in seq_values}
    row_meta = []
    for row in rows:
        issue = row["issue_no"]
        row_date = date(int(issue[:4]), int(issue[4:6]), int(issue[6:8]))
        rows_by_issue[issue] = row

        if not use_precomputed_counts:
            row_meta.append((row, row_date, issue[8:]))

    if not use_precomputed_counts:
        daily_seq_counts = {seq: {} for seq in seq_values}
        for row, row_date, row_seq in row_meta:
            day_counts = daily_counts.setdefault(row_date, empty_counts())
            add_row_counts(day_counts, row)
            if row_seq in daily_seq_counts:
                seq_day_counts = daily_seq_counts[row_seq].setdefault(row_date, empty_counts())
                add_row_counts(seq_day_counts, row)

    valid_windows = []
    candidate_date = candidate_start
    while candidate_date <= candidate_end:
        date_prefix = candidate_date.strftime("%Y%m%d")
        window_rows = {
            offset: rows_by_issue.get(f"{date_prefix}{seq}")
            for offset, seq in enumerate(seq_values)
        }
        if all(window_rows.values()):
            historical_start, historical_end = strategy_lookback_range(candidate_date, lookback_mode)
            recent_start = candidate_date - timedelta(days=31)
            recent_end = candidate_date - timedelta(days=1)
            overall_counts = date_range_counts(
                daily_counts,
                historical_start,
                historical_end,
            )
            same_day_counts = date_range_counts(
                daily_counts,
                historical_start,
                historical_end,
                candidate_date.day,
            )
            recent_30d_counts = date_range_counts(
                daily_counts,
                recent_start,
                recent_end,
            )
            same_seq_counts_map = {
                seq: date_range_counts(
                    daily_seq_counts[seq],
                    historical_start,
                    historical_end,
                )
                for seq in seq_values
            }

            top5_by_step = {
                offset: top5_maps_from_counts(
                    same_day_counts,
                    same_seq_counts_map[seq],
                    recent_30d_counts,
                    overall_counts,
                    top_k,
                )[0]
                for offset, seq in enumerate(seq_values)
            }
            valid_windows.append((window_rows, top5_by_step))
        candidate_date += timedelta(days=1)
    return valid_windows


def rolling_backtest_positions(
    issue_no: str,
    lookback_mode: str,
    analyses: list[dict[str, Any]],
    rows: list[dict[str, Any]],
    chase_count: int,
    daily_counts: dict[date, dict[int, dict[int, int]]] | None = None,
    daily_seq_counts: dict[str, dict[date, dict[int, dict[int, int]]]] | None = None,
    top_k: int = 5,
) -> list[dict[str, Any]]:
    valid_windows = collect_backtest_windows(
        issue_no, lookback_mode, rows, chase_count, daily_counts, daily_seq_counts, top_k
    )

    avg_scores = position_avg_scores(analyses)
    ranking = []
    for position in range(1, 11):
        wins = 0
        total_hits = 0
        first_hit_steps = []
        for window_rows, top5_by_step in valid_windows:
            window_hits = [
                window_rows[offset][f"ball_{position}"] in top5_by_step[offset][position]
                for offset in range(chase_count)
            ]
            hit_count = sum(window_hits)
            if hit_count:
                wins += 1
                total_hits += hit_count
                first_hit_steps.append(window_hits.index(True) + 1)

        total_windows = len(valid_windows)
        ranking.append(
            {
                "position": position,
                "windows": total_windows,
                "wins": wins,
                "win_rate": round(wins / total_windows * 100, 2) if total_windows else 0,
                "total_hits": total_hits,
                "avg_hits": round(total_hits / total_windows, 3) if total_windows else 0,
                "avg_first_hit_step": (
                    round(sum(first_hit_steps) / len(first_hit_steps), 2)
                    if first_hit_steps
                    else None
                ),
                "avg_score": avg_scores[position],
            }
        )

    ranking.sort(
        key=lambda item: (
            -item["win_rate"],
            -item["avg_hits"],
            item["avg_first_hit_step"] if item["avg_first_hit_step"] is not None else 999,
            -item["avg_score"],
            item["position"],
        )
    )
    return ranking


def cross_validate_position(
    cross_rankings: dict[str, list[dict[str, Any]]],
    lookback_mode: str,
) -> tuple[int, dict[str, Any]]:
    """在三个回看区间的回测排行里交叉验证，选出稳定靠前的名次。

    规则（逐级放宽）：
    1. 三个区间都排进前 CROSS_VALIDATION_TOP_K 名 -> 候选
    2. 若无人满足 -> 至少两个区间排进前 K 名 -> 候选
    3. 若仍无人 -> 全部名次按三区间平均排名参与
    候选内排序：三区间名次之和升序 -> 三区间 avg_hits 总和降序 -> 所选区间名次 -> 名次号
    """
    mode_labels = STRATEGY_LOOKBACK_LABELS
    mode_ranks: dict[str, dict[int, int]] = {}
    mode_stats: dict[str, dict[int, dict[str, Any]]] = {}
    for mode, entries in cross_rankings.items():
        mode_ranks[mode] = {item["position"]: idx + 1 for idx, item in enumerate(entries)}
        mode_stats[mode] = {item["position"]: item for item in entries}

    def rank_of(position: int, mode: str) -> int:
        return mode_ranks[mode].get(position, 99)

    def rank_sum(position: int) -> int:
        return sum(rank_of(position, mode) for mode in cross_rankings)

    def total_avg_hits(position: int) -> float:
        return sum(
            mode_stats[mode][position]["avg_hits"]
            for mode in cross_rankings
            if position in mode_stats[mode]
        )

    def modes_in_top_k(position: int) -> int:
        return sum(
            1
            for mode in cross_rankings
            if rank_of(position, mode) <= CROSS_VALIDATION_TOP_K
        )

    positions = list(range(1, 11))
    strict_pool = [p for p in positions if modes_in_top_k(p) == len(cross_rankings)]
    relaxed_pool = [p for p in positions if modes_in_top_k(p) >= 2]
    if strict_pool:
        pool, rule = strict_pool, (
            f"三个回看区间（{'、'.join(mode_labels[m] for m in cross_rankings)}）"
            f"回测均排名前 {CROSS_VALIDATION_TOP_K}"
        )
        strict_passed = True
    elif relaxed_pool:
        pool, rule = relaxed_pool, (
            "三个回看区间无全部靠前的名次，放宽为至少两个区间"
            f"排名前 {CROSS_VALIDATION_TOP_K}"
        )
        strict_passed = False
    else:
        pool, rule = positions, "交叉验证无显著名次，按三区间平均排名选取"
        strict_passed = False

    pool.sort(
        key=lambda p: (rank_sum(p), -total_avg_hits(p), rank_of(p, lookback_mode), p)
    )
    chosen = pool[0]
    # 名次数不足时按同一排序键从全部名次中补足（交叉验证名次优先）
    full_order = sorted(
        positions,
        key=lambda p: (rank_sum(p), -total_avg_hits(p), rank_of(p, lookback_mode), p),
    )
    chase_order = pool + [p for p in full_order if p not in pool]

    detail = {
        "rule": rule,
        "top_k": CROSS_VALIDATION_TOP_K,
        "strict_passed": strict_passed,
        "chosen_mode_rank": rank_of(chosen, lookback_mode),
        "pool": pool,
        "chase_order": chase_order,
        "modes": {
            mode: {
                "label": mode_labels[mode],
                "ranking": [
                    {
                        "position": item["position"],
                        "rank": rank_of(item["position"], mode),
                        "win_rate": item["win_rate"],
                        "avg_hits": item["avg_hits"],
                        "windows": item["windows"],
                    }
                    for item in entries
                ],
            }
            for mode, entries in cross_rankings.items()
        },
        "selected": {
            "position": chosen,
            "ranks": {mode: rank_of(chosen, mode) for mode in cross_rankings},
            "win_rates": {
                mode: mode_stats[mode][chosen]["win_rate"]
                for mode in cross_rankings
                if chosen in mode_stats.get(mode, {})
            },
            "avg_hits": {
                mode: mode_stats[mode][chosen]["avg_hits"]
                for mode in cross_rankings
                if chosen in mode_stats.get(mode, {})
            },
        },
    }
    return chosen, chase_order, detail


def combined_backtest_stats(
    issue_no: str,
    lookback_mode: str,
    rows: list[dict[str, Any]],
    chase_count: int,
    daily_counts: dict[date, dict[int, dict[int, int]]],
    daily_seq_counts: dict[str, dict[date, dict[int, dict[int, int]]]],
    positions: list[int],
    top_k: int,
) -> dict[str, Any]:
    """多名次组合追号的回测统计：任一名次命中即算该期命中。"""
    valid_windows = collect_backtest_windows(
        issue_no, lookback_mode, rows, chase_count, daily_counts, daily_seq_counts, top_k
    )
    wins = 0
    total_hits = 0
    first_hit_steps = []
    for window_rows, top5_by_step in valid_windows:
        window_hits = [
            any(
                window_rows[offset][f"ball_{position}"] in top5_by_step[offset][position]
                for position in positions
            )
            for offset in range(chase_count)
        ]
        hit_count = sum(window_hits)
        if hit_count:
            wins += 1
            total_hits += hit_count
            first_hit_steps.append(window_hits.index(True) + 1)

    total_windows = len(valid_windows)
    return {
        "positions": positions,
        "top_k": top_k,
        "windows": total_windows,
        "wins": wins,
        "win_rate": round(wins / total_windows * 100, 2) if total_windows else 0,
        "avg_hits": round(total_hits / total_windows, 3) if total_windows else 0,
        "avg_first_hit_step": (
            round(sum(first_hit_steps) / len(first_hit_steps), 2) if first_hit_steps else None
        ),
        "bets_per_period": len(positions) * top_k,
        "total_bets": len(positions) * top_k * chase_count,
    }


def build_strategy(
    issue_no: str,
    lookback_mode: str = "recent_1m",
    chase_count: int = 6,
    manual_position: int | None = None,
    top_k: int = 5,
    position_count: int = 1,
) -> dict[str, Any]:
    chase_count = min(max(int(chase_count), 1), 12)
    manual_position = int(manual_position) if manual_position else None
    if manual_position is not None and not (1 <= manual_position <= 10):
        raise InputError("manual position must be between 1 and 10")
    top_k = min(max(int(top_k), 1), 10)
    position_count = min(max(int(position_count), 1), 3)

    context = load_strategy_context(issue_no, lookback_mode, chase_count)
    issue_nos = consecutive_issue_nos(context["issue_no"], chase_count)
    seq_values = [item[8:] for item in issue_nos]
    analyses = [
        assemble_position_analysis(
            context,
            context["same_seq_counts_map"].get(seq, empty_counts()),
            context["issue_rows"].get(issue),
            top_k,
        )
        for issue, seq in zip(issue_nos, seq_values)
    ]
    cross_rankings = {
        mode: rolling_backtest_positions(
            context["issue_no"],
            mode,
            analyses,
            context["backtest_rows"],
            chase_count,
            context["daily_counts"],
            context["daily_seq_counts"],
            top_k,
        )
        for mode in CROSS_VALIDATION_MODES
    }
    ranking = cross_rankings[context["lookback_mode"]]
    recommended_position, pool, cross_validation = cross_validate_position(
        cross_rankings, context["lookback_mode"]
    )
    chase_positions = pool[:position_count]
    manual_position = manual_position or recommended_position
    top5_maps = [position_top5_map(analysis) for analysis in analyses]
    auto_run = build_run_rows(issue_nos, top5_maps, chase_positions, context["issue_rows"])
    manual_run = build_run_rows(issue_nos, top5_maps, [manual_position], context["issue_rows"])
    combined = combined_backtest_stats(
        context["issue_no"],
        context["lookback_mode"],
        context["backtest_rows"],
        chase_count,
        context["daily_counts"],
        context["daily_seq_counts"],
        chase_positions,
        top_k,
    )

    return {
        "base_issue_no": context["issue_no"],
        "months": context["months"],
        "lookback_mode": context["lookback_mode"],
        "lookback_label": context["lookback_label"],
        "lookback_range": context["lookback_range"],
        "chase_count": chase_count,
        "issue_nos": issue_nos,
        "top_k": top_k,
        "position_count": position_count,
        "chase_positions": chase_positions,
        "recommended_position": recommended_position,
        "manual_position": manual_position,
        "ranking": ranking,
        "cross_validation": cross_validation,
        "combined": combined,
        "auto_run": auto_run,
        "manual_run": manual_run,
    }


# ---------------------------------------------------------------------------
# 批量追号统计：一次性载入 + 内存缓存，按日期后台跑，前端轮询进度
# ---------------------------------------------------------------------------

BATCH_JOBS: dict[str, dict[str, Any]] = {}
BATCH_LOCK = threading.Lock()
MAX_BATCH_JOBS = 6


def start_batch_job(payload: dict[str, Any]) -> str:
    from batch_engine import BatchRunner, parse_date

    if payload.get("date"):
        raw = str(payload["date"]).replace("-", "").strip()
        if len(raw) != 8 or not raw.isdigit():
            raise InputError("日期格式应为 yyyyMMdd")
    else:
        raise InputError("请选择日期")
    target = parse_date(raw)

    job_id = uuid.uuid4().hex[:12]
    job: dict[str, Any] = {
        "id": job_id,
        "date": raw,
        "state": "running",
        "progress": 0.0,
        "message": "排队中…",
        "result": None,
        "error": None,
        "saved": 0,
        "save_error": None,
    }
    with BATCH_LOCK:
        BATCH_JOBS[job_id] = job
        while len(BATCH_JOBS) > MAX_BATCH_JOBS:
            BATCH_JOBS.pop(next(iter(BATCH_JOBS)))

    params = dict(
        target_date=target,
        seq_start=int(payload.get("seq_start", 540) or 540),
        seq_end=int(payload.get("seq_end", 1200) or 1200),
        lookback_mode=payload.get("lookback_mode") or "recent_2m",
        top_k=int(payload.get("top_k", 5) or 5),
        position_count=int(payload.get("position_count", 1) or 1),
        chase_count=int(payload.get("chase_count", 6) or 6),
    )
    if params["lookback_mode"] not in STRATEGY_LOOKBACK_LABELS:
        raise InputError("回看范围无效")
    if params["seq_end"] < params["seq_start"]:
        raise InputError("结束序号不能小于起始序号")

    def progress(pct: float, message: str) -> None:
        job["progress"] = round(float(pct), 4)
        job["message"] = message

    # 统计完成后自动落库（前端不再提供「写入数据库」按钮）
    auto_save = bool(payload.get("auto_save", True))

    def work() -> None:
        try:
            runner = BatchRunner(progress=progress, **params)
            job["result"] = runner.run()
            if auto_save:
                job["message"] = "正在写入数据库…"
                try:
                    from batch_engine import save_result

                    job["saved"] = save_result(job["result"])
                except Exception as exc:  # noqa: BLE001 - 落库失败不应让统计结果作废
                    job["save_error"] = f"{type(exc).__name__}: {exc}"
            job["state"] = "done"
        except Exception as exc:  # noqa: BLE001 - 后台线程需要兜底
            job["state"] = "error"
            job["error"] = f"{type(exc).__name__}: {exc}"

    threading.Thread(target=work, name=f"batch-{job_id}", daemon=True).start()
    return job_id


def get_batch_job(job_id: str) -> dict[str, Any]:
    with BATCH_LOCK:
        job = BATCH_JOBS.get(job_id)
    if not job:
        raise InputError("任务不存在或已过期")
    return job


def save_batch_job(job_id: str) -> int:
    from batch_engine import save_result

    job = get_batch_job(job_id)
    if job["state"] != "done" or not job["result"]:
        raise InputError("任务尚未完成，无法保存")
    count = save_result(job["result"])
    job["saved"] = count
    return count


SAVED_PAGE_SIZE_DEFAULT = 50
SAVED_PAGE_SIZE_MAX = 500


def _clean_date(value: str, label: str) -> str:
    value = (value or "").replace("-", "").strip()
    if value and (len(value) != 8 or not value.isdigit()):
        raise InputError(f"{label}格式应为 yyyyMMdd")
    return value


def _clean_int(value: Any, label: str) -> int | None:
    # 兼容 query string（str）与 JSON body（int）两种来源
    text = str(value if value is not None else "").strip()
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        raise InputError(f"{label}应为整数") from None


def query_saved_rows(query: dict[str, list[str]]) -> dict[str, Any]:
    """按条件分页查询 chase_batch_result。

    支持条件：date（单日，兼容旧调用）/ date_start + date_end（日期区间）/
    issue_no（期号前缀）/ issue_suffix（期号后缀）/ seq_start + seq_end（序号区间）/
    position / result / is_recommended；page + size 控制分页。
    """

    def one(key: str) -> str:
        return (query.get(key, [""])[0] or "").strip()

    where: list[str] = []
    args: list[Any] = []

    date = _clean_date(one("date"), "日期")
    date_start = _clean_date(one("date_start"), "起始日期")
    date_end = _clean_date(one("date_end"), "结束日期")
    if date:
        where.append("target_date = %s")
        args.append(date)
    else:
        if date_start:
            where.append("target_date >= %s")
            args.append(date_start)
        if date_end:
            where.append("target_date <= %s")
            args.append(date_end)

    issue_no = one("issue_no")
    if issue_no:
        if not issue_no.isdigit():
            raise InputError("期号应为数字")
        where.append("issue_no LIKE %s")
        args.append(f"{issue_no}%")

    issue_suffix = one("issue_suffix")
    if issue_suffix:
        if not issue_suffix.isdigit():
            raise InputError("期号后缀应为数字")
        where.append("issue_no LIKE %s")
        args.append(f"%{issue_suffix}")

    seq_start = _clean_int(one("seq_start"), "起始序号")
    if seq_start is not None:
        where.append("seq_no >= %s")
        args.append(seq_start)
    seq_end = _clean_int(one("seq_end"), "结束序号")
    if seq_end is not None:
        where.append("seq_no <= %s")
        args.append(seq_end)

    position = _clean_int(one("position"), "名次")
    if position is not None:
        where.append("position = %s")
        args.append(position)

    result_filter = one("result")
    if result_filter:
        if result_filter not in ("全中", "全不中"):
            raise InputError("结果只能为 全中 或 全不中")
        where.append("result = %s")
        args.append(result_filter)

    rec_raw = one("is_recommended")
    if rec_raw:
        if rec_raw in ("1", "true", "True", "是"):
            where.append("is_recommended = 1")
        elif rec_raw in ("0", "false", "False", "否"):
            where.append("is_recommended = 0")
        else:
            raise InputError("是否推荐名次只能为 是/否")

    where_sql = f" WHERE {' AND '.join(where)}" if where else ""

    page = _clean_int(one("page"), "页码") or 1
    page = max(1, page)
    size = _clean_int(one("size"), "每页条数") or SAVED_PAGE_SIZE_DEFAULT
    size = max(1, min(SAVED_PAGE_SIZE_MAX, size))

    with connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT COUNT(*) AS total,
                       COALESCE(SUM(result = '全中'), 0) AS hit,
                       COALESCE(SUM(result = '全不中'), 0) AS miss,
                       COALESCE(SUM(is_recommended = 1), 0) AS rec,
                       COALESCE(SUM(is_recommended = 1 AND result = '全中'), 0) AS rec_hit,
                       COALESCE(SUM(is_recommended = 1 AND result = '全不中'), 0) AS rec_miss,
                       COUNT(DISTINCT target_date) AS date_count
                FROM chase_batch_result{where_sql}
                """,
                args,
            )
            stat = cur.fetchone()
            cur.execute(
                f"""
                SELECT target_date, issue_no, seq_no, position, is_recommended, recommended_position,
                       result, hit_count, predicted, chase_count, top_k, lookback_mode
                FROM chase_batch_result{where_sql}
                ORDER BY target_date DESC, seq_no, position
                LIMIT %s OFFSET %s
                """,
                args + [size, (page - 1) * size],
            )
            rows = cur.fetchall()

    for row in rows:
        row["seq_no"] = int(row["seq_no"])
        row["position"] = int(row["position"])
        row["is_recommended"] = bool(row["is_recommended"])
        row["hit_count"] = int(row["hit_count"])
        row["chase_count"] = int(row["chase_count"])
        row["top_k"] = int(row["top_k"])
        if row.get("predicted"):
            row["predicted"] = json.loads(row["predicted"])

    total = int(stat["total"] or 0)
    return {
        "date": date,
        "count": total,
        "total": total,
        "page": page,
        "size": size,
        "pages": -(-total // size) if total else 0,
        "summary": {
            "全中": int(stat["hit"]),
            "全不中": int(stat["miss"]),
            "推荐名次": int(stat["rec"]),
            "推荐名次全中": int(stat["rec_hit"]),
            "推荐名次全不中": int(stat["rec_miss"]),
            "涉及日期数": int(stat["date_count"]),
        },
        "rows": rows,
    }


FAILURE_TABLE_DDL = """
CREATE TABLE IF NOT EXISTS actual_failure_record (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  record_date CHAR(8) NOT NULL COMMENT '投注日期 yyyyMMdd',
  issue_no VARCHAR(16) NOT NULL COMMENT '期号',
  rule_strategy VARCHAR(8) NULL COMMENT '规则策略：一同/二同/三同',
  recommended_rule VARCHAR(500) NOT NULL COMMENT '推荐规则',
  actual_rule VARCHAR(500) NOT NULL COMMENT '实际下注规则',
  create_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  update_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  KEY idx_record_date (record_date),
  KEY idx_issue_no (issue_no)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='实际投注失败记录（全部字段手工录入）'
"""

FAILURE_FIELDS = ("record_date", "issue_no", "rule_strategy", "recommended_rule", "actual_rule")
FAILURE_TEXT_MAX = 500
RULE_STRATEGIES = ("一同", "二同", "三同")


def _clean_failure_date(value: Any) -> str:
    text = str(value or "").replace("-", "").replace("/", "").strip()
    if not text:
        raise InputError("日期不能为空")
    if len(text) != 8 or not text.isdigit():
        raise InputError("日期格式应为 yyyyMMdd 或 yyyy-MM-dd")
    try:
        date(int(text[:4]), int(text[4:6]), int(text[6:8]))
    except ValueError:
        raise InputError(f"日期不存在：{text}") from None
    return text


def _clean_failure_text(value: Any, label: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise InputError(f"{label}不能为空")
    if len(text) > FAILURE_TEXT_MAX:
        raise InputError(f"{label}长度不能超过 {FAILURE_TEXT_MAX} 个字符")
    return text


def ensure_failure_table(cur) -> None:
    cur.execute(FAILURE_TABLE_DDL)
    # 兼容旧表（2026-10-15 之前建的没有 rule_strategy 列）
    cur.execute(
        """
        SELECT COUNT(*) AS c FROM information_schema.COLUMNS
        WHERE TABLE_SCHEMA = DATABASE()
          AND TABLE_NAME = 'actual_failure_record'
          AND COLUMN_NAME = 'rule_strategy'
        """
    )
    if not int(cur.fetchone()["c"] or 0):
        cur.execute(
            "ALTER TABLE actual_failure_record "
            "ADD COLUMN rule_strategy VARCHAR(8) NULL COMMENT '规则策略：一同/二同/三同' AFTER issue_no"
        )


def _failure_payload(payload: dict[str, Any]) -> dict[str, str]:
    issue_no = _clean_failure_text(payload.get("issue_no"), "期号")
    if not issue_no.isdigit():
        raise InputError("期号应为数字")
    if not 8 <= len(issue_no) <= 16:
        raise InputError("期号长度应为 8~16 位数字")
    strategy = str(payload.get("rule_strategy") or "").strip()
    if strategy not in RULE_STRATEGIES:
        raise InputError("规则策略只能为 一同 / 二同 / 三同")
    return {
        "record_date": _clean_failure_date(payload.get("record_date")),
        "issue_no": issue_no,
        "rule_strategy": strategy,
        "recommended_rule": _clean_failure_text(payload.get("recommended_rule"), "推荐规则"),
        "actual_rule": _clean_failure_text(payload.get("actual_rule"), "实际下注规则"),
    }


def query_failure_rows(query: dict[str, list[str]]) -> dict[str, Any]:
    """条件分页查询 actual_failure_record。

    支持条件：keyword（模糊匹配期号 / 推荐规则 / 实际下注规则）、rule_strategy（一同/二同/三同）、
    date_from + date_to（日期区间）；page + size 控制分页。
    """

    def one(key: str) -> str:
        return (query.get(key, [""])[0] or "").strip()

    where: list[str] = []
    args: list[Any] = []

    keyword = one("keyword")
    if keyword:
        where.append("(issue_no LIKE %s OR recommended_rule LIKE %s OR actual_rule LIKE %s)")
        like = f"%{keyword}%"
        args.extend([like, like, like])

    date_from = one("date_from")
    if date_from:
        where.append("record_date >= %s")
        args.append(_clean_failure_date(date_from))
    date_to = one("date_to")
    if date_to:
        where.append("record_date <= %s")
        args.append(_clean_failure_date(date_to))

    strategy = one("rule_strategy")
    if strategy:
        if strategy not in RULE_STRATEGIES:
            raise InputError("规则策略只能为 一同 / 二同 / 三同")
        where.append("rule_strategy = %s")
        args.append(strategy)

    where_sql = f" WHERE {' AND '.join(where)}" if where else ""

    page = _clean_int(one("page"), "页码") or 1
    page = max(1, page)
    size = _clean_int(one("size"), "每页条数") or SAVED_PAGE_SIZE_DEFAULT
    size = max(1, min(SAVED_PAGE_SIZE_MAX, size))

    with connect() as conn:
        with conn.cursor() as cur:
            ensure_failure_table(cur)
            cur.execute(f"SELECT COUNT(*) AS total FROM actual_failure_record{where_sql}", args)
            total = int(cur.fetchone()["total"] or 0)
            cur.execute(
                """
                SELECT id, record_date, issue_no, rule_strategy, recommended_rule, actual_rule,
                       create_time, update_time
                FROM actual_failure_record{where_sql}
                ORDER BY record_date DESC, issue_no DESC, id DESC
                LIMIT %s OFFSET %s
                """.format(where_sql=where_sql),
                args + [size, (page - 1) * size],
            )
            rows = cur.fetchall()

    return {
        "total": total,
        "count": total,
        "page": page,
        "size": size,
        "pages": -(-total // size) if total else 0,
        "rows": rows,
    }


def create_failure_row(payload: dict[str, Any]) -> dict[str, Any]:
    data = _failure_payload(payload)
    with connect() as conn:
        with conn.cursor() as cur:
            ensure_failure_table(cur)
            cur.execute(
                """
                INSERT INTO actual_failure_record
                    (record_date, issue_no, rule_strategy, recommended_rule, actual_rule)
                VALUES (%s, %s, %s, %s, %s)
                """,
                (
                    data["record_date"],
                    data["issue_no"],
                    data["rule_strategy"],
                    data["recommended_rule"],
                    data["actual_rule"],
                ),
            )
            new_id = int(cur.lastrowid)
        conn.commit()
    return {"id": new_id, **data}


def update_failure_row(payload: dict[str, Any]) -> dict[str, Any]:
    record_id = _clean_int(payload.get("id"), "记录ID")
    if record_id is None:
        raise InputError("缺少记录ID")
    data = _failure_payload(payload)
    with connect() as conn:
        with conn.cursor() as cur:
            ensure_failure_table(cur)
            cur.execute(
                """
                UPDATE actual_failure_record
                SET record_date = %s, issue_no = %s, rule_strategy = %s,
                    recommended_rule = %s, actual_rule = %s
                WHERE id = %s
                """,
                (
                    data["record_date"],
                    data["issue_no"],
                    data["rule_strategy"],
                    data["recommended_rule"],
                    data["actual_rule"],
                    record_id,
                ),
            )
            if cur.rowcount == 0:
                raise InputError(f"记录不存在或内容未变化：id={record_id}")
        conn.commit()
    return {"id": record_id, **data}


def delete_failure_rows(payload: dict[str, Any]) -> dict[str, Any]:
    raw_ids = payload.get("ids")
    if raw_ids is None and payload.get("id") is not None:
        raw_ids = [payload.get("id")]
    if not isinstance(raw_ids, list) or not raw_ids:
        raise InputError("请提供要删除的记录 id 或 ids 列表")
    ids = []
    for item in raw_ids:
        value = _clean_int(item, "记录ID")
        if value is None:
            raise InputError("记录ID不能为空")
        ids.append(value)
    placeholders = ",".join(["%s"] * len(ids))
    with connect() as conn:
        with conn.cursor() as cur:
            ensure_failure_table(cur)
            cur.execute(f"DELETE FROM actual_failure_record WHERE id IN ({placeholders})", ids)
            deleted = cur.rowcount
        conn.commit()
    return {"deleted": int(deleted or 0), "ids": ids}


SERVICE_INFO = {
    "service": "lottery-analyzer",
    "mode": "api-only",
    "note": "本服务只提供接口，界面统一在主应用（lottery-frontend，开发环境 5173 / 生产 nginx 80）。",
    "endpoints": [
        "POST /api/analyze",
        "POST /api/strategy",
        "POST /api/batch/run",
        "POST /api/batch/save",
        "GET  /api/batch/status?job_id=",
        "GET  /api/batch/result?job_id=",
        "GET  /api/batch/saved?date=",
        "GET  /api/failure/list",
        "POST /api/failure/create|update|delete",
        "GET  /api/daily/preview?date=YYYY-MM-DD&scope=full|standard",
        "GET  /api/daily/export?date=YYYY-MM-DD&scope=full|standard (XLS 下载)",
        "POST /api/monthly/run",
        "GET  /api/monthly/status?job_id=",
    ],
    "failure_filters": [
        "keyword（模糊匹配 期号 / 推荐规则 / 实际下注规则）",
        "rule_strategy（一同 / 二同 / 三同）",
        "date_from + date_to（日期区间）",
        "page + size（分页）",
    ],
    "batch_saved_filters": [
        "date / date_start + date_end",
        "issue_no（前缀） / issue_suffix（后缀）",
        "seq_start + seq_end",
        "position / result / is_recommended",
        "page + size（分页）",
    ],
    "batch_run_note": "POST /api/batch/run 默认 auto_save=true，统计完成后自动写入 chase_batch_result。",
}


class Handler(BaseHTTPRequestHandler):
    server_version = "LotteryAnalyzer/1.0"

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        if path in ("/", "/health", "/api"):
            self.send_json(200, SERVICE_INFO)
            return
        if path.startswith("/api/batch/"):
            try:
                query = parse_qs(parsed.query)
                if path == "/api/batch/status":
                    job = get_batch_job(query.get("job_id", [""])[0])
                    self.send_json(
                        200,
                        {
                            "job_id": job["id"],
                            "date": job["date"],
                            "state": job["state"],
                            "progress": job["progress"],
                            "message": job["message"],
                            "error": job["error"],
                            "saved": job["saved"],
                            "save_error": job.get("save_error"),
                        },
                    )
                    return
                if path == "/api/batch/result":
                    job = get_batch_job(query.get("job_id", [""])[0])
                    self.send_json(200, {"job_id": job["id"], "state": job["state"], "result": job["result"]})
                    return
                if path == "/api/batch/saved":
                    self.send_json(200, query_saved_rows(query))
                    return
                self.send_error(404)
            except InputError as exc:
                self.send_json(400, {"detail": str(exc)})
            except pymysql.MySQLError as exc:
                self.send_json(502, {"detail": f"database error: {exc}"})
            except Exception as exc:  # noqa: BLE001
                self.send_json(500, {"detail": f"server error: {exc}"})
            return
        if path.startswith("/api/failure/"):
            try:
                query = parse_qs(parsed.query)
                if path == "/api/failure/list":
                    self.send_json(200, query_failure_rows(query))
                    return
                self.send_error(404)
            except InputError as exc:
                self.send_json(400, {"detail": str(exc)})
            except pymysql.MySQLError as exc:
                self.send_json(502, {"detail": f"database error: {exc}"})
            except Exception as exc:  # noqa: BLE001
                self.send_json(500, {"detail": f"server error: {exc}"})
            return
        if path.startswith("/api/monthly/"):
            try:
                import monthly_rebuild

                query = parse_qs(parsed.query)
                if path == "/api/monthly/status":
                    self.send_json(200, monthly_rebuild.get_job(query.get("job_id", [""])[0]))
                    return
                self.send_error(404)
            except ValueError as exc:
                self.send_json(400, {"detail": str(exc)})
            except Exception as exc:  # noqa: BLE001
                self.send_json(500, {"detail": f"monthly status error: {exc}"})
            return
        if path.startswith("/api/daily/"):
            try:
                import daily_fetch

                query = parse_qs(parsed.query)
                date_str = query.get("date", [""])[0]
                scope = query.get("scope", ["full"])[0]
                if path == "/api/daily/preview":
                    self.send_json(200, daily_fetch.preview_day(date_str, scope))
                    return
                if path == "/api/daily/export":
                    rows = daily_fetch.fetch_day(date_str, scope)
                    tag = daily_fetch.validate_date(date_str).replace("-", "")
                    self.send_xls(
                        200,
                        daily_fetch.build_xls_xml(rows),
                        f"df_pk10_{tag}.xls",
                        len(rows),
                        rows[0]["issue_no"] if rows else "",
                        rows[-1]["issue_no"] if rows else "",
                    )
                    return
                self.send_error(404)
            except ValueError as exc:
                self.send_json(400, {"detail": str(exc)})
            except Exception as exc:  # noqa: BLE001
                self.send_json(502, {"detail": f"daily fetch error: {exc}"})
            return
        self.send_json(404, {"detail": f"not found: {path}"})

    def do_POST(self):
        path = urlparse(self.path).path
        try:
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length) or b"{}")
            if path == "/api/analyze":
                data = build_position_analysis(payload.get("issue_no", ""), payload.get("months_back", 3))
                self.send_json(200, data)
                return
            if path == "/api/strategy":
                lookback_mode = payload.get("lookback_mode")
                if not lookback_mode and "months_back" in payload:
                    legacy_modes = {1: "recent_1m", 2: "recent_2m", 3: "previous_month"}
                    lookback_mode = legacy_modes.get(int(payload.get("months_back", 1)), "recent_1m")
                lookback_mode = lookback_mode or "recent_1m"
                data = build_strategy(
                    payload.get("issue_no", ""),
                    lookback_mode,
                    payload.get("chase_count", 6),
                    payload.get("manual_position"),
                    payload.get("top_k", 5),
                    payload.get("position_count", 1),
                )
                self.send_json(200, data)
                return
            if path == "/api/batch/run":
                self.send_json(202, {"job_id": start_batch_job(payload)})
                return
            if path == "/api/batch/save":
                self.send_json(200, {"saved": save_batch_job(str(payload.get("job_id", "")))})
                return
            if path == "/api/monthly/run":
                import monthly_rebuild

                self.send_json(202, {"job_id": monthly_rebuild.start_monthly_job(payload)})
                return
            if path == "/api/failure/create":
                self.send_json(200, create_failure_row(payload))
                return
            if path == "/api/failure/update":
                self.send_json(200, update_failure_row(payload))
                return
            if path == "/api/failure/delete":
                self.send_json(200, delete_failure_rows(payload))
                return
            self.send_error(404)
        except InputError as exc:
            self.send_json(400, {"detail": str(exc)})
        except ValueError as exc:
            self.send_json(400, {"detail": str(exc)})
        except pymysql.MySQLError as exc:
            self.send_json(502, {"detail": f"database error: {exc}"})
        except Exception as exc:
            self.send_json(500, {"detail": f"server error: {exc}"})

    def send_json(self, status: int, data: dict[str, Any]) -> None:
        body = json.dumps(data, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_xls(
        self,
        status: int,
        xml_text: str,
        filename: str,
        row_count: int,
        first_issue: str,
        last_issue: str,
    ) -> None:
        body = xml_text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/vnd.ms-excel; charset=utf-8")
        self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Row-Count", str(row_count))
        self.send_header("X-First-Issue", first_issue)
        self.send_header("X-Last-Issue", last_issue)
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    port = int(os.getenv("PORT", "8765"))
    host = os.getenv("HOST", "127.0.0.1")
    server = ThreadingHTTPServer((host, port), Handler)
    print(f"分析服务已启动（纯接口模式）：http://{host}:{port}   健康检查 GET /health", flush=True)
    server.serve_forever()

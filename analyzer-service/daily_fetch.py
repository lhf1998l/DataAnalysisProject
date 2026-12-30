"""按日期从 m.366829.com:8760 拉取大发PK10 开奖数据，生成后端兼容的 Excel-2003-XML。

纯标准库 + curl 子进程（该站 TLS 与 Python ssl 握手不兼容，curl 正常）。
仅提供数据获取与格式化，不直接写库；入库走现有 /api/lottery/import 接口。
"""
from __future__ import annotations

import base64
import gzip
import json
import os
import subprocess
from datetime import datetime
from typing import Any
from xml.sax.saxutils import escape

class InputError(ValueError):
    pass

SOURCE_BASE = os.getenv("DAILY_SOURCE_BASE", "https://m.366829.com:8760/openaward")
GAME_ID = os.getenv("DAILY_GAME_ID", "DF1PK10")
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36"
)
PAGE_SIZE = 1440
# 与历史库口径对齐：每天 040~999（11 位）+ 1000~1319（12 位）= 1280 期
STANDARD_SEQ_MIN = 40
STANDARD_SEQ_MAX = 1319


def _curl_bin() -> str:
    return os.getenv("DAILY_CURL_BIN") or ("curl.exe" if os.name == "nt" else "curl")


def _post(path: str, payload: dict[str, Any]) -> dict[str, Any]:
    cmd = [
        _curl_bin(),
        "-k", "-sS", "--max-time", "60",
        "-H", f"User-Agent: {USER_AGENT}",
        "-H", "Content-Type: application/json",
        "-X", "POST",
        "-d", json.dumps(payload, separators=(",", ":")),
        SOURCE_BASE + path,
    ]
    try:
        raw = subprocess.check_output(cmd, timeout=75).decode("utf-8", errors="ignore").strip()
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError(f"无法访问开奖数据源（请确认服务器可访问 {SOURCE_BASE}）：{exc}") from exc
    try:
        decoded = gzip.decompress(base64.b64decode(raw)).decode("utf-8")
        return json.loads(decoded)
    except Exception as exc:
        raise RuntimeError(f"数据源响应解码失败：{raw[:160]}") from exc


def validate_date(date_str: str) -> str:
    value = (date_str or "").strip()
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError as exc:
        raise InputError("日期格式无效，应为 YYYY-MM-DD") from exc
    return value


def normalize_scope(scope: str) -> str:
    value = (scope or "full").strip().lower()
    if value not in ("full", "standard"):
        raise InputError("scope 仅支持 full（全天 1440 期）或 standard（库内口径 040~1319）")
    return value


def format_issue(date_compact: str, seq: int) -> str:
    """seq<1000 输出 11 位（3 位序号），>=1000 输出 12 位（4 位序号）。"""
    if seq < 1000:
        return f"{date_compact}{seq:03d}"
    return f"{date_compact}{seq:04d}"


def fetch_day(date_str: str, scope: str = "full") -> list[dict[str, str]]:
    date_str = validate_date(date_str)
    scope = normalize_scope(scope)
    collected: list[dict[str, Any]] = []
    start = 0
    while True:
        res = _post("/GetLotteryList", {
            "date": date_str,
            "gameid": GAME_ID,
            "rowNumber": PAGE_SIZE,
            "resultRows": start,
        })
        if res.get("code") != "200":
            raise RuntimeError(f"数据源返回异常：{res.get('code')} {res.get('msg')}")
        batch = res.get("data") or []
        collected.extend(batch)
        if len(batch) < PAGE_SIZE:
            break
        start += len(batch)

    records: list[tuple[int, str, str, str]] = []
    for item in collected:
        raw_issue = str(item.get("preDrawIssue", ""))
        if "-" not in raw_issue:
            continue
        date_compact, seq_text = raw_issue.split("-", 1)
        try:
            seq = int(seq_text)
        except ValueError:
            continue
        if scope == "standard" and not (STANDARD_SEQ_MIN <= seq <= STANDARD_SEQ_MAX):
            continue
        code = str(item.get("preDrawCode", "")).strip()
        if not code:
            continue
        records.append((seq, format_issue(date_compact, seq), code, str(item.get("preDrawTime", ""))))

    records.sort(key=lambda r: r[0])
    return [
        {"issue_no": issue, "code": code, "draw_time": draw_time}
        for _, issue, code, draw_time in records
    ]


def build_xls_xml(rows: list[dict[str, str]]) -> str:
    """输出与 df_pk10_latest_*.xls 完全一致的 Excel 2003 XML：ID / 期号 / 开奖号。"""
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<?mso-application progid="Excel.Sheet"?>',
        '<Workbook xmlns="urn:schemas-microsoft-com:office:spreadsheet"',
        ' xmlns:o="urn:schemas-microsoft-com:office:office"',
        ' xmlns:x="urn:schemas-microsoft-com:office:excel"',
        ' xmlns:ss="urn:schemas-microsoft-com:office:spreadsheet">',
        ' <Worksheet ss:Name="PK10">',
        '  <Table>',
        '   <Row>',
        '    <Cell><Data ss:Type="String">ID</Data></Cell>',
        '    <Cell><Data ss:Type="String">期号</Data></Cell>',
        '    <Cell><Data ss:Type="String">开奖号</Data></Cell>',
        '   </Row>',
    ]
    for idx, row in enumerate(rows, start=1):
        lines.extend([
            '   <Row>',
            f'    <Cell><Data ss:Type="Number">{idx}</Data></Cell>',
            f'    <Cell><Data ss:Type="String">{escape(row["issue_no"])}</Data></Cell>',
            f'    <Cell><Data ss:Type="String">{escape(row["code"])}</Data></Cell>',
            '   </Row>',
        ])
    lines.extend([
        '  </Table>',
        ' </Worksheet>',
        '</Workbook>',
    ])
    return "\n".join(lines)


def preview_day(date_str: str, scope: str = "full") -> dict[str, Any]:
    rows = fetch_day(date_str, scope)
    return {
        "date": validate_date(date_str),
        "scope": normalize_scope(scope),
        "total": len(rows),
        "first_issue": rows[0]["issue_no"] if rows else None,
        "first_code": rows[0]["code"] if rows else None,
        "last_issue": rows[-1]["issue_no"] if rows else None,
        "last_code": rows[-1]["code"] if rows else None,
    }

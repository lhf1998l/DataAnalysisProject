"""按月重建任务：逐日拉取开奖数据，分别/同时写入 lottery_record 与 dynamic_analysis_record。

复用 daily_fetch 与 rebuild_2026 中的 HTTP 调用逻辑，后台线程执行并按 job_id 查询进度。
Docker 部署时默认走容器网络 http://backend:8080；宿主机运行可用环境变量改为 http://127.0.0.1。
"""
from __future__ import annotations

import os
import tempfile
import threading
import time
import uuid
from calendar import monthrange
from datetime import datetime
from pathlib import Path
from typing import Any

import daily_fetch
from rebuild_2026 import curl_post, import_xls, save_all_dynamic

DEFAULT_IMPORT_URL = os.getenv("MONTHLY_IMPORT_URL", os.getenv("REBUILD_IMPORT_URL", "http://backend:8080/api/lottery/import"))
DEFAULT_SAVE_ALL_URL = os.getenv(
    "MONTHLY_SAVE_ALL_URL",
    os.getenv("REBUILD_SAVE_ALL_URL", "http://backend:8080/api/lottery/dynamic-rules/save-all"),
)
MODES = ("both", "records", "analysis")

_JOBS: dict[str, dict[str, Any]] = {}
_LOCK = threading.Lock()


class MonthlyInputError(ValueError):
    pass


def _validate_month(value: str) -> tuple[int, int]:
    text = (value or "").strip()
    if len(text) != 7 or text[4] != "-":
        raise MonthlyInputError("月份格式无效，应为 YYYY-MM")
    try:
        year, month = int(text[:4]), int(text[5:7])
    except ValueError as exc:
        raise MonthlyInputError("月份格式无效，应为 YYYY-MM") from exc
    if not (1 <= month <= 12):
        raise MonthlyInputError("月份应在 01~12 之间")
    if year < 2000 or year > 2100:
        raise MonthlyInputError("年份超出允许范围")
    now = datetime.now()
    if year > now.year or (year == now.year and month > now.month):
        raise MonthlyInputError("不能选择未来月份")
    return year, month


def _validate_mode(value: str) -> str:
    mode = (value or "both").strip().lower()
    if mode not in MODES:
        raise MonthlyInputError("mode 仅支持 both / records / analysis")
    return mode


def _month_dates(year: int, month: int) -> list[str]:
    return [f"{year:04d}-{month:02d}-{day:02d}" for day in range(1, monthrange(year, month)[1] + 1)]


def get_job(job_id: str) -> dict[str, Any]:
    with _LOCK:
        job = _JOBS.get(job_id)
    if job is None:
        raise MonthlyInputError("任务不存在或已过期")
    return job


def start_monthly_job(payload: dict[str, Any]) -> str:
    year, month = _validate_month(payload.get("month", ""))
    scope = daily_fetch.normalize_scope(payload.get("scope", "standard"))
    mode = _validate_mode(payload.get("mode", "both"))
    import_url = str(payload.get("import_url") or DEFAULT_IMPORT_URL)
    save_all_url = str(payload.get("save_all_url") or DEFAULT_SAVE_ALL_URL)

    with _LOCK:
        running = any(j["state"] == "running" for j in _JOBS.values())
        if running:
            raise MonthlyInputError("已有按月重建任务在运行，请等待完成后再提交")
        job_id = uuid.uuid4().hex[:12]
        dates = _month_dates(year, month)
        job: dict[str, Any] = {
            "id": job_id,
            "month": f"{year:04d}-{month:02d}",
            "scope": scope,
            "mode": mode,
            "state": "running",
            "total": len(dates),
            "done": 0,
            "failed": 0,
            "current_date": None,
            "rows_total": 0,
            "inserted_total": 0,
            "updated_total": 0,
            "results": [],
            "error": None,
            "created_at": time.time(),
        }
        _JOBS[job_id] = job
        # 只保留最近 20 个任务，避免内存无限增长
        if len(_JOBS) > 20:
            for old in sorted(_JOBS, key=lambda k: _JOBS[k]["created_at"])[:-20]:
                _JOBS.pop(old, None)

    threading.Thread(
        target=_run_job,
        args=(job_id, dates, scope, mode, import_url, save_all_url),
        daemon=True,
    ).start()
    return job_id


def _run_job(
    job_id: str,
    dates: list[str],
    scope: str,
    mode: str,
    import_url: str,
    save_all_url: str,
) -> None:
    with _LOCK:
        job = _JOBS[job_id]
    tmp_dir = Path(tempfile.gettempdir()) / "df_monthly_rebuild"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    for d in dates:
        t0 = time.time()
        item: dict[str, Any] = {"date": d, "rows": 0, "inserted": 0, "updated": 0, "skipped": 0, "analysis": False, "error": None}
        with _LOCK:
            job["current_date"] = d
        try:
            if mode in ("both", "records"):
                rows = daily_fetch.fetch_day(d, scope)
                if not rows:
                    raise RuntimeError("未拉取到任何数据行")
                xml = daily_fetch.build_xls_xml(rows)
                xls_path = tmp_dir / f"df_pk10_{d.replace('-', '')}.xls"
                xls_path.write_text(xml, encoding="utf-8")
                imported = import_xls(xls_path, xls_path.name, import_url)
                item["rows"] = len(rows)
                item["inserted"] = int(imported.get("insertedCount") or 0)
                item["updated"] = int(imported.get("updatedCount") or 0)
                item["skipped"] = int(imported.get("skippedCount") or 0)
            if mode in ("both", "analysis"):
                save_all_dynamic(d, save_all_url)
                item["analysis"] = True
        except Exception as exc:  # noqa: BLE001
            item["error"] = str(exc)[:500]
        item["elapsed"] = round(time.time() - t0, 2)

        with _LOCK:
            job["results"].append(item)
            if item["error"]:
                job["failed"] += 1
            else:
                job["done"] += 1
                job["rows_total"] += item["rows"]
                job["inserted_total"] += item["inserted"]
                job["updated_total"] += item["updated"]

    with _LOCK:
        job["state"] = "done"
        job["current_date"] = None

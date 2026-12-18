"""Lightweight sqlite3-compatible HTTP driver for Turso (libSQL Hrana v2 pipeline)."""

from __future__ import annotations

import threading
from typing import Any, Iterable, Sequence

import requests


class TursoRow(dict):
    """Row supporting both column-name dict lookup and positional index lookup like sqlite3.Row."""

    def __init__(self, columns: list[str], values: list[Any]) -> None:
        super().__init__(zip(columns, values))
        self._values = list(values)
        self._columns = list(columns)

    def __getitem__(self, key: str | int) -> Any:
        if isinstance(key, int):
            return self._values[key]
        return super().__getitem__(key)

    def keys(self):  # type: ignore[override]
        return self._columns


def _encode_arg(val: Any) -> dict[str, Any]:
    if val is None:
        return {"type": "null"}
    if isinstance(val, bool):
        return {"type": "integer", "value": "1" if val else "0"}
    if isinstance(val, int):
        return {"type": "integer", "value": str(val)}
    if isinstance(val, float):
        return {"type": "float", "value": val}
    return {"type": "text", "value": str(val)}


def _decode_cell(cell: dict[str, Any]) -> Any:
    ctype = cell.get("type")
    if ctype == "null":
        return None
    if ctype == "integer":
        return int(cell["value"])
    if ctype == "float":
        return float(cell["value"])
    return cell.get("value")


def _split_sql_script(script: str) -> list[str]:
    """Split a multi-statement SQLite DDL/DML script safely on semicolons outside strings/comments."""
    stmts: list[str] = []
    buf: list[str] = []
    in_sq = False
    in_dq = False
    i = 0
    n = len(script)
    while i < n:
        ch = script[i]
        # Handle SQL line comments -- ...
        if not in_sq and not in_dq and ch == "-" and i + 1 < n and script[i + 1] == "-":
            nl = script.find("\n", i)
            if nl == -1:
                break
            i = nl + 1
            continue
        if ch == "'" and not in_dq:
            if in_sq and i + 1 < n and script[i + 1] == "'":
                buf.append("''")
                i += 2
                continue
            in_sq = not in_sq
        elif ch == '"' and not in_sq:
            in_dq = not in_dq
        elif ch == ";" and not in_sq and not in_dq:
            stmt = "".join(buf).strip()
            if stmt:
                stmts.append(stmt)
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        stmts.append(tail)
    return stmts


class TursoCursor:
    """Cursor returned by TursoConnection.execute / executemany."""

    def __init__(self, rows: list[TursoRow] | None = None, lastrowid: int | None = None) -> None:
        self._rows = rows or []
        self._pos = 0
        self.lastrowid = lastrowid

    def fetchone(self) -> TursoRow | None:
        if self._pos >= len(self._rows):
            return None
        row = self._rows[self._pos]
        self._pos += 1
        return row

    def fetchall(self) -> list[TursoRow]:
        rem = self._rows[self._pos :]
        self._pos = len(self._rows)
        return rem


class TursoConnection:
    """sqlite3-compatible connection communicating over Turso's Hrana v2 HTTP pipeline."""

    def __init__(self, db_url: str, auth_token: str) -> None:
        base = db_url.strip()
        if base.startswith("libsql://"):
            base = "https://" + base[len("libsql://") :]
        elif base.startswith("wss://"):
            base = "https://" + base[len("wss://") :]
        self.pipeline_url = base.rstrip("/") + "/v2/pipeline"
        self._headers = {
            "Authorization": f"Bearer {auth_token.strip()}",
            "Content-Type": "application/json",
        }
        self._session = requests.Session()
        self._lock = threading.Lock()

    def _run_pipeline(self, stmts: list[dict[str, Any]]) -> list[dict[str, Any]]:
        payload = {"requests": [{"type": "execute", "stmt": s} for s in stmts] + [{"type": "close"}]}
        with self._lock:
            resp = self._session.post(
                self.pipeline_url,
                headers=self._headers,
                json=payload,
                timeout=30,
            )
        if resp.status_code != 200:
            raise RuntimeError(f"Turso HTTP {resp.status_code}: {resp.text[:300]}")
        data = resp.json()
        results = data.get("results", [])
        out = []
        for res in results:
            if res.get("type") == "error":
                err = res.get("error", {})
                raise RuntimeError(f"Turso SQL error: {err.get('message', res)}")
            if res.get("type") == "ok" and res.get("response", {}).get("type") == "execute":
                out.append(res["response"]["result"])
        return out

    def execute(self, sql: str, params: Sequence[Any] = ()) -> TursoCursor:
        sql_clean = sql.strip()
        if not sql_clean:
            return TursoCursor()
        # Ignore SQLite local pragma tuning commands gracefully on remote Turso
        if sql_clean.upper().startswith("PRAGMA JOURNAL_MODE") or sql_clean.upper().startswith("PRAGMA FOREIGN_KEYS"):
            return TursoCursor()
        stmt: dict[str, Any] = {"sql": sql_clean}
        if params:
            stmt["args"] = [_encode_arg(p) for p in params]
        results = self._run_pipeline([stmt])
        if not results:
            return TursoCursor()
        res = results[0]
        cols = [c["name"] for c in res.get("cols", [])]
        rows = [TursoRow(cols, [_decode_cell(cell) for cell in r]) for r in res.get("rows", [])]
        lrid = res.get("last_insert_rowid")
        return TursoCursor(rows=rows, lastrowid=int(lrid) if lrid is not None else None)

    def executemany(self, sql: str, seq_of_params: Iterable[Sequence[Any]]) -> TursoCursor:
        sql_clean = sql.strip()
        batch: list[dict[str, Any]] = []
        last_id: int | None = None
        for params in seq_of_params:
            batch.append({"sql": sql_clean, "args": [_encode_arg(p) for p in params]})
            if len(batch) >= 150:
                res_list = self._run_pipeline(batch)
                if res_list and res_list[-1].get("last_insert_rowid") is not None:
                    last_id = int(res_list[-1]["last_insert_rowid"])
                batch = []
        if batch:
            res_list = self._run_pipeline(batch)
            if res_list and res_list[-1].get("last_insert_rowid") is not None:
                last_id = int(res_list[-1]["last_insert_rowid"])
        return TursoCursor(lastrowid=last_id)

    def executescript(self, script: str) -> TursoCursor:
        stmts = [{"sql": s} for s in _split_sql_script(script) if s]
        for i in range(0, len(stmts), 100):
            self._run_pipeline(stmts[i : i + 100])
        return TursoCursor()

    def commit(self) -> None:
        pass

    def close(self) -> None:
        try:
            self._session.close()
        except Exception:
            pass

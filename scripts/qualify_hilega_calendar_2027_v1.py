"""Check-only reviewed NSE 2027 calendar patch; no live imports, writes, or restarts."""
import argparse
import ast
from datetime import date, timedelta
import difflib
import hashlib
from pathlib import Path

PINS = {
    "backend/market_lab/hilega_rsi_two_route_v1/calendar.py": "423ea2347fbefec8d0ac0728275945930eddba868c17439889c56b931ab73782",
    "backend/market_lab/hilega_three_minute_v1/warmup.py": "4b2a91e11be0c026d94f4c068d5bd8ef5b9a434d32f86b2a2ad0c4462e783697",
}
CIRCULARS = (
    "https://nsearchives.nseindia.com/content/circulars/CMTR78111.pdf",
    "https://nsearchives.nseindia.com/content/circulars/FAOP78112.pdf",
)
WEEKDAY_HOLIDAYS = ("01-26", "03-10", "03-22", "03-26", "04-14", "04-15",
                    "04-19", "05-17", "06-16", "10-29")
HOLIDAYS_2027 = frozenset(date.fromisoformat("2027-" + d) for d in WEEKDAY_HOLIDAYS)
OLD_POLICY = "BOUNDED_RECENT_20_EXPECTED_SESSIONS_2026_V2"

def need(ok, reason):
    if not ok:
        raise ValueError(reason)

def replace_once(src, old, new):
    need(src.count(old) == 1, "AMBIGUOUS_PATCH_ANCHOR:" + old)
    return src.replace(old, new, 1)

def candidate(src):
    # Keep the 2026 calendar, SPECIAL, cache policy tag and coverage logic
    # intact. 2027 Muhurat has no reviewed full-regular-session timing.
    src = replace_once(src, "CALENDAR_SOURCES = (", (
        "REVIEWED_YEARS = frozenset((2026, 2027))\n"
        "HOLIDAYS_2027 = frozenset(date.fromisoformat('2027-' + d) for d in (\n"
        "    '01-26', '03-10', '03-22', '03-26', '04-14', '04-15',\n"
        "    '04-19', '05-17', '06-16', '10-29'))\n"
        "# 2027-10-29: Muhurat timing not reviewed; excluded from regular warmup.\n"
        "HOLIDAYS_BY_YEAR = {2026: HOLIDAYS, 2027: HOLIDAYS_2027}\n"
        "CALENDAR_SOURCES = ("))
    src = replace_once(src, "'https://nsearchives.nseindia.com/content/circulars/CMTR76941.pdf')",
        "'https://nsearchives.nseindia.com/content/circulars/CMTR76941.pdf',\n"
        "    'https://nsearchives.nseindia.com/content/circulars/CMTR78111.pdf',\n"
        "    'https://nsearchives.nseindia.com/content/circulars/FAOP78112.pdf')")
    src = replace_once(src, "if day.year != 2026:", "if day.year not in REVIEWED_YEARS:")
    src = replace_once(src, "day not in HOLIDAYS)", "day not in HOLIDAYS_BY_YEAR[day.year])")
    return src

def projected(src):
    # Execute only calendar constants and three audited pure functions.
    # No module imports from the application or broker, no cache I/O.
    tree = ast.parse(src)
    names = {"SPECIAL", "HOLIDAYS", "REVIEWED_YEARS", "HOLIDAYS_2027", "HOLIDAYS_BY_YEAR", "CALENDAR_SOURCES"}
    functions = {"session_day", "required_sessions", "validate_rows"}
    keep = [n for n in tree.body if
            (isinstance(n, ast.Assign) and len(n.targets) == 1 and
             isinstance(n.targets[0], ast.Name) and n.targets[0].id in names)
            or (isinstance(n, ast.FunctionDef) and n.name in functions)]
    from datetime import datetime, time
    from zoneinfo import ZoneInfo
    import math
    scope = dict(date=date, timedelta=timedelta, datetime=datetime, time=time,
                 IST=ZoneInfo("Asia/Kolkata"), math=math)
    exec(compile(ast.Module(body=keep, type_ignores=[]), "<calendar projection>", "exec"), scope)
    return scope

def dates(year):
    d = date(year, 1, 1)
    while d.year == year:
        yield d
        d += timedelta(days=1)

def validate(old, new):
    compile(old, "<original>", "exec")
    compile(new, "<candidate>", "exec")
    a, b = projected(old), projected(new)
    need(all(a["session_day"](d) == b["session_day"](d) for d in dates(2026)), "2026_CLASSIFICATION_DRIFT")
    need(b["SPECIAL"] == date(2026, 11, 8), "SPECIAL_2026_DRIFT")
    need(b["HOLIDAYS_2027"] == HOLIDAYS_2027, "NSE_HOLIDAY_MISMATCH")
    for d in dates(2027):
        need(b["session_day"](d) == (d.weekday() < 5 and d not in HOLIDAYS_2027), "2027_CLASSIFICATION:" + str(d))
    for day in (date(2027, 1, 1), date(2027, 1, 4)):
        expected = []
        cursor = day - timedelta(days=1)
        while len(expected) < 20:
            if (a["session_day"](cursor) if cursor.year == 2026 else
                    cursor.weekday() < 5 and cursor not in HOLIDAYS_2027):
                expected.append(cursor)
            cursor -= timedelta(days=1)
        actual = b["required_sessions"](day)
        need(actual == sorted(expected), "CROSS_YEAR_COVERAGE:" + str(day))
        print("WARMUP_TARGET", day, "SESSIONS", len(actual), "FIRST", actual[0], "LAST", actual[-1],
              "DATES", ",".join(map(str, actual)))
    for day in (date(2025, 12, 31), date(2028, 1, 1)):
        try:
            b["session_day"](day)
        except ValueError as e:
            need(str(e) == "WARMUP_CALENDAR_YEAR_NOT_REVIEWED:" + str(day.year), "UNKNOWN_YEAR_GUARD")
        else:
            raise ValueError("UNKNOWN_YEAR_ACCEPTED:" + str(day))
    # Compare actual candle validators unchanged via AST (including special grid).
    for fn in ("required_sessions", "validate_rows"):
        left = next(n for n in ast.parse(old).body if isinstance(n, ast.FunctionDef) and n.name == fn)
        right = next(n for n in ast.parse(new).body if isinstance(n, ast.FunctionDef) and n.name == fn)
        need(ast.dump(left) == ast.dump(right), "NON_CALENDAR_LOGIC_DRIFT:" + fn)
    print("ALL_2026_DAYS_AND_2027_DAYS_PASS")
    print("UNKNOWN_YEAR_GUARD_AND_2026_SPECIAL_PASS")
    print("CROSS_YEAR_20_SESSION_PASS")
    print("CANDLE_VALIDATOR_UNCHANGED_PASS")

def scan(repo):
    needles = tuple(PINS.values()) + (OLD_POLICY, "WARMUP_CALENDAR_YEAR_NOT_REVIEWED")
    roots = [repo / k for k in ("backend", "scripts", "config", "hilega-premarket-warmup")]
    # Only specific external reviewed package roots; no environment files.
    roots += [Path.home() / "hilega-persistent-supervision-stage-v1",
              Path.home() / "hilega-lifecycle-e08-successor._sqh3vef"]
    for root in roots:
        if not root.is_dir():
            continue
        for p in sorted(root.rglob("*")):
            if p.is_symlink() or not p.is_file() or p.suffix not in (".py", ".json", ".sh", ".toml") or p.stat().st_size > 3_000_000:
                continue
            if any(x in p.parts for x in ("__pycache__", ".git", ".venv", "node_modules")):
                continue
            try:
                src = p.read_text()
            except (OSError, UnicodeError):
                continue
            found = [("SOURCE_SHA_PIN" if n in PINS.values() else "LEGACY_POLICY_REFERENCE" if n == OLD_POLICY else "YEAR_GUARD") for n in needles if n in src]
            if found:
                print("DEPENDENCY_REFERENCE", str(p), ",".join(sorted(set(found))))

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo", required=True, type=Path)
    a = p.parse_args()
    repo = a.repo.resolve()
    for rel, expected in PINS.items():
        path = repo / rel
        need(path.is_file() and not any(x.is_symlink() for x in (path, *path.parents)), "REGULAR_SOURCE_REQUIRED:" + rel)
        raw = path.read_bytes()
        need(hashlib.sha256(raw).hexdigest() == expected, "SOURCE_PIN_MISMATCH:" + rel)
        old = raw.decode("utf-8")
        new = candidate(old)
        print("SOURCE_PIN_PASS", rel)
        validate(old, new)
        print("CANDIDATE_SHA256", rel, hashlib.sha256(new.encode()).hexdigest())
        print("".join(difflib.unified_diff(old.splitlines(True), new.splitlines(True), fromfile=rel, tofile=rel+" (candidate)")))
    scan(repo)
    print("CALENDAR_2027_READ_ONLY_QUALIFICATION_PASS")
    print("NO_SOURCE_CHANGES NO_SERVICE_RESTARTS NO_DATABASE_WRITES NO_BROKER_ORDERS")

if __name__ == "__main__":
    main()

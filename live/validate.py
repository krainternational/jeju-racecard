#!/usr/bin/env python3
"""수집 데이터 검사: 공공데이터포털에서 받은 값이 정상 범위인지 확인한다.

정상 범위를 벗어난 값이 많거나 구조가 깨져 있으면 종료 코드 1로 끝나고,
호출한 작업은 그날 갱신을 멈춰 이전 데이터를 그대로 둔다.

  python collector/validate.py 새파일.json [--old 이전파일.json] [--log 기록.csv] [--source 이름]

종료 코드: 0 정상(경고 포함) · 1 차단
"""
import argparse
import collections
import csv
import datetime as dt
import json
import os
import sys

MAX_BAD_RATIO = 0.01      # 한 항목에서 범위를 벗어난 행이 1%를 넘으면 차단
MIN_KEEP_RATIO = 0.5      # 이전보다 건수가 절반 아래로 줄면 차단
BLOCK_KEYS = ("sheet", "results", "pace")


def num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def as_date(v):
    s = str(v or "").replace("/", "").replace("-", "")[:8]
    try:
        return dt.datetime.strptime(s, "%Y%m%d").date()
    except ValueError:
        return None


def seconds(t):
    try:
        m, s = str(t).split(":")
        return int(m) * 60 + float(s)
    except (ValueError, AttributeError):
        return None          # '실격', '출전취소' 같은 글자는 기록이 아니다


def between(v, lo, hi):
    n = num(v)
    return n is not None and lo <= n <= hi


def check_sheet(rows, today):
    bad, fatal = [], []
    seen = collections.Counter()
    per_race = collections.Counter()
    for r in rows:
        why = []
        d = as_date(r.get("rcDate"))
        if d is None or abs((d - today).days) > 60:
            why.append("rcDate")
        if not between(r.get("rcNo"), 1, 15): why.append("rcNo")
        if not between(r.get("chulNo"), 1, 16): why.append("chulNo")
        if not between(r.get("dusu"), 2, 16): why.append("dusu")
        if not between(r.get("rcDist"), 300, 2400): why.append("rcDist")
        if not between(r.get("wgBudam"), 40, 70): why.append("wgBudam")
        if not between(r.get("age"), 1, 25): why.append("age")
        if not str(r.get("hrName") or "").strip(): why.append("hrName")
        if r.get("meet") not in ("제주", 2, "2"): why.append("meet")
        if why:
            bad.append(why)
        k = (str(r.get("rcDate")), str(r.get("rcNo")), str(r.get("chulNo")))
        seen[k] += 1
        per_race[k[:2]] += 1
    dup = sum(1 for v in seen.values() if v > 1)
    if dup:
        fatal.append(f"같은 경주·같은 출전번호가 {dup}건 겹칩니다")
    big = [k for k, v in per_race.items() if v > 16]
    if big:
        fatal.append(f"한 경주 출전마가 16두를 넘습니다: {big[:3]}")
    return bad, fatal


def check_results(rows, today):
    bad = []
    for r in rows:
        why = []
        d = as_date(r.get("rcDate"))
        if d is None or (d - today).days > 1:
            why.append("rcDate")
        if not between(r.get("rcNo"), 1, 15): why.append("rcNo")
        if not between(r.get("rcDist"), 300, 2400): why.append("rcDist")
        w = num(r.get("wgHr"))
        if w is not None and w != 0 and not 150 <= w <= 600: why.append("wgHr")
        s = seconds(r.get("rcTime"))
        if s is not None:
            dist = num(r.get("rcDist")) or 0
            if s <= 0 or not 6 <= dist / s <= 16:      # 초속 6~16m 밖이면 기록 오류
                why.append("rcTime")
        if r.get("meet") not in ("제주", 2, "2"): why.append("meet")
        if why:
            bad.append(why)
    return bad, []


def check_pace(rows, today):
    bad = []
    for r in rows:
        why = []
        d = as_date(r.get("rcDate"))
        if d is None or (d - today).days > 1:
            why.append("rcDate")
        if not between(r.get("rcNo"), 1, 15): why.append("rcNo")
        if not between(r.get("chulNo"), 1, 16): why.append("chulNo")
        if not between(r.get("rcDist"), 300, 2400): why.append("rcDist")
        if why:
            bad.append(why)
    return bad, []


CHECKS = {"sheet": check_sheet, "results": check_results, "pace": check_pace}


def validate(new, old=None, today=None):
    """(차단 사유 목록, 경고 목록, 건수) 를 돌려준다."""
    today = today or dt.date.today()
    errors, warnings, counts = [], [], {}
    if not isinstance(new, dict):
        return ["파일 형식이 다릅니다(최상위가 객체가 아님)"], [], {}
    for key in BLOCK_KEYS:
        rows = new.get(key) or []
        if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
            errors.append(f"{key}: 목록 형식이 아닙니다")
            continue
        counts[key] = len(rows)
        if not rows:
            continue
        bad, fatal = CHECKS[key](rows, today)
        tagged = sum(1 for r in rows if any(isinstance(v, str) and ("<" in v or ">" in v) for v in r.values()))
        if tagged:
            fatal.append(f"글자 값에 HTML 기호(< >)가 든 행이 {tagged}건 있습니다")
        errors += [f"{key}: {m}" for m in fatal]
        if bad:
            fields = collections.Counter(f for why in bad for f in why).most_common(4)
            msg = f"{key}: {len(rows)}건 중 {len(bad)}건이 정상 범위 밖 ({', '.join(f'{f} {n}' for f, n in fields)})"
            (errors if len(bad) / len(rows) > MAX_BAD_RATIO else warnings).append(msg)
        # 출전표는 경주일 수에 따라 줄 수 있어 건수 비교에서 뺀다
        if key != "sheet" and old and isinstance(old.get(key), list) and len(old[key]) >= 50:
            if len(rows) < len(old[key]) * MIN_KEEP_RATIO:
                errors.append(f"{key}: 건수가 {len(old[key])}건에서 {len(rows)}건으로 절반 넘게 줄었습니다")
    return errors, warnings, counts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("new")
    ap.add_argument("--old")
    ap.add_argument("--log")
    ap.add_argument("--source", default="update")
    a = ap.parse_args()
    try:
        new = json.load(open(a.new, encoding="utf-8"))
    except (OSError, ValueError) as e:
        errors, warnings, counts = [f"파일을 읽을 수 없습니다: {e}"], [], {}
    else:
        old = None
        if a.old and os.path.exists(a.old):
            try:
                old = json.load(open(a.old, encoding="utf-8"))
            except ValueError:
                old = None
        errors, warnings, counts = validate(new, old)

    for w in warnings:
        print(f"::warning::데이터 검사 경고 · {w}")
    for e in errors:
        print(f"::error::데이터 검사 차단 · {e}")
    verdict = "차단" if errors else ("경고" if warnings else "정상")
    print(f"데이터 검사 {verdict}: {counts}")

    if a.log:
        first = not os.path.exists(a.log)
        os.makedirs(os.path.dirname(a.log) or ".", exist_ok=True)
        with open(a.log, "a", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            if first:
                w.writerow(["checked_at", "source", "verdict", "sheet", "results", "pace", "notes"])
            w.writerow([dt.datetime.now().strftime("%Y-%m-%d %H:%M"), a.source, verdict,
                        counts.get("sheet", ""), counts.get("results", ""), counts.get("pace", ""),
                        " | ".join(errors + warnings)])
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()

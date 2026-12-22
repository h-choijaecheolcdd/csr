#!/usr/bin/env python3
"""Export monthly PostgreSQL data with psql and the Python standard library."""

import argparse
from dataclasses import dataclass
from datetime import date
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory


@dataclass(frozen=True)
class Table:
    schema: str
    name: str
    period_column: str
    columns: tuple[str, ...]


# Replace these examples with each service's approved tables and columns.
# Use the agreed date column for each table, such as created_at or updated_at.
SAMPLE_TABLES = {
    name: Table("public", name, "created_at", ("id", "created_at"))
    for name in (
        "sample_institutions",
        "sample_programs",
        "sample_applications",
        "sample_evaluations",
        "sample_events",
    )
}
TABLES = {"ravis": SAMPLE_TABLES.copy(), "fairy": SAMPLE_TABLES.copy()}
PG_SERVICES = {"ravis": "ravis_prod_ro", "fairy": "fairy_prod_ro"}


def month_bounds(month: str) -> tuple[date, date]:
    if not re.fullmatch(r"[0-9]{6}", month):
        raise ValueError("조회 월을 YYYYMM 형식으로 입력하세요.")
    try:
        start = date(int(month[:4]), int(month[4:]), 1)
        if start.month == 12:
            end = date(start.year + 1, 1, 1)
        else:
            end = date(start.year, start.month + 1, 1)
    except ValueError as exc:
        raise ValueError("조회 월 또는 다음 달이 유효한 날짜 범위를 벗어났습니다.") from exc
    return start, end


def identifier(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,62}", value):
        raise ValueError(f"설정에 사용할 수 없는 식별자입니다. {value!r}")
    return f'"{value}"'


def copy_command(alias: str, table: Table, start: date, end: date) -> str:
    identifier(alias)
    schema = identifier(table.schema)
    name = identifier(table.name)
    period_column = identifier(table.period_column)
    columns = ", ".join(identifier(column) for column in table.columns)
    return (
        f"\\copy (SELECT {columns} FROM {schema}.{name} "
        f"WHERE {period_column} >= DATE '{start.isoformat()}' "
        f"AND {period_column} < DATE '{end.isoformat()}') "
        f"TO '{alias}.csv' WITH (FORMAT csv, HEADER true, ENCODING 'UTF8')"
    )


def download(
    service: str, month: str, aliases: list[str], output_dir: Path
) -> tuple[Path, list[int]]:
    start, end = month_bounds(month)
    table_config = TABLES[service]
    tables = list(dict.fromkeys(aliases)) if aliases else list(table_config)
    unknown = [alias for alias in tables if alias not in table_config]
    if unknown:
        raise ValueError(f"등록되지 않은 테이블입니다. {', '.join(unknown)}")

    # One read-only snapshot keeps all exported tables on the same DB view.
    commands = [
        "BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY",
        "SET LOCAL TIME ZONE 'Asia/Seoul'",
        "SET LOCAL DateStyle TO 'ISO, YMD'",
        "SET LOCAL search_path TO pg_catalog",
        *(copy_command(alias, table_config[alias], start, end) for alias in tables),
        "COMMIT",
    ]
    psql = ["psql", "-X", "-w", "-v", "ON_ERROR_STOP=1"]
    for command in commands:
        psql.extend(["-c", command])

    output_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    env = {
        **os.environ,
        "PGSERVICE": PG_SERVICES[service],
        "PGCONNECT_TIMEOUT": "10",
        "LC_ALL": "C",
    }
    with TemporaryDirectory(prefix=".sync-", dir=output_dir) as temporary_dir:
        staging = Path(temporary_dir)
        bundle_name = f"{service}_{month}_{staging.name.removeprefix('.sync-')}"
        bundle = staging / bundle_name
        bundle.mkdir(mode=0o700)
        result = subprocess.run(
            psql, cwd=bundle, env=env, capture_output=True,
            encoding="utf-8", errors="replace", check=True,
        )
        counts = [int(count) for count in re.findall(r"^COPY ([0-9]+)$", result.stdout, re.M)]
        if len(counts) != len(tables):
            raise ValueError("PostgreSQL이 반환한 CSV 건수를 확인할 수 없습니다.")
        published = bundle.rename(output_dir / bundle_name)

    for alias, count in zip(tables, counts):
        print(f"{alias}.csv  {count:,}건")
    return published, counts


def main() -> None:
    parser = argparse.ArgumentParser(description="라비스·페어리 운영 DB 월별 CSV 다운로드")
    parser.add_argument("command", choices=["download"])
    parser.add_argument("service", choices=sorted(TABLES))
    parser.add_argument("month", metavar="YYYYMM")
    parser.add_argument("tables", nargs="*", metavar="TABLE")
    parser.add_argument("--output-dir", type=Path, default=Path("exports"))
    args = parser.parse_args()

    try:
        published, counts = download(args.service, args.month, args.tables, args.output_dir)
    except FileNotFoundError as exc:
        if exc.filename == "psql":
            parser.exit(1, "실행 오류. PostgreSQL 클라이언트 psql을 설치하세요.\n")
        parser.exit(1, f"파일 오류. {exc}\n")
    except subprocess.CalledProcessError as exc:
        error = exc.stderr.strip() or f"psql 종료 코드 {exc.returncode}"
        parser.exit(1, f"다운로드 실패. {error}\n")
    except (OSError, ValueError) as exc:
        parser.exit(1, f"다운로드 실패. {exc}\n")

    print(f"완료. {len(counts)}개 테이블, 총 {sum(counts):,}건")
    print(published.resolve())


if __name__ == "__main__":
    main()

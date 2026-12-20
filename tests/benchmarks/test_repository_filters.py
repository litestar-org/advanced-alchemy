"""SQLite repository, filter, upsert, and session listener benchmarks."""

from __future__ import annotations

import datetime as dt

import pytest
from pytest_codspeed import BenchmarkFixture
from sqlalchemy import select
from sqlalchemy.orm import Session

from advanced_alchemy.filters import (
    ComparisonFilter,
    CursorFilter,
    ExistsFilter,
    FilterSet,
    LimitOffsetFilter,
    OrderByFilter,
    SearchFilter,
)
from advanced_alchemy.repository import SQLAlchemySyncQueryRepository, SQLAlchemySyncRepository
from tests.benchmarks.conftest import BENCH_ROW_COUNT, BenchAliasedItem, BenchAuthor, BenchBook

pytestmark = pytest.mark.benchmark


class AuthorRepo(SQLAlchemySyncRepository[BenchAuthor]):
    model_type = BenchAuthor


class AliasedItemRepo(SQLAlchemySyncRepository[BenchAliasedItem]):
    model_type = BenchAliasedItem
    id_attribute = "item_id"


class AuthorFilterSet(FilterSet[BenchAuthor]):
    filter_fields = {"name": {"contains"}, "books.title": {"contains"}}
    sort_fields = {"id", "name"}
    search_fields = {"name", "bio"}


def test_bench_repo_get_many_paginated(benchmark: BenchmarkFixture, bench_session: Session) -> None:
    repo = AuthorRepo(session=bench_session)
    filters = (LimitOffsetFilter(limit=25, offset=50), OrderByFilter(field_name="id", sort_order="asc"))

    rows = benchmark(repo.get_many, *filters)
    assert len(rows) == 25


def test_bench_repo_get_many_and_count_window(benchmark: BenchmarkFixture, bench_session: Session) -> None:
    repo = AuthorRepo(session=bench_session)
    filters = (LimitOffsetFilter(limit=25, offset=50), OrderByFilter(field_name="id", sort_order="asc"))

    rows, total = benchmark(repo.get_many_and_count, *filters, count_with_window_function=True)
    assert len(rows) == 25
    assert total == BENCH_ROW_COUNT


def test_bench_repo_get_many_and_count_basic(benchmark: BenchmarkFixture, bench_session: Session) -> None:
    repo = AuthorRepo(session=bench_session)
    filters = (LimitOffsetFilter(limit=25, offset=50), OrderByFilter(field_name="id", sort_order="asc"))

    rows, total = benchmark(repo.get_many_and_count, *filters, count_with_window_function=False)
    assert len(rows) == 25
    assert total == BENCH_ROW_COUNT


def test_bench_repo_exists_limit_1(benchmark: BenchmarkFixture, bench_session: Session) -> None:
    repo = AuthorRepo(session=bench_session)
    found = benchmark(repo.exists, SearchFilter(field_name="name", value="Author 1"))
    assert found is True


def test_bench_query_repo_empty_first_page_window(benchmark: BenchmarkFixture, bench_session: Session) -> None:
    qrepo = SQLAlchemySyncQueryRepository(session=bench_session)
    stmt = select(BenchAuthor).where(BenchAuthor.id > 999999).limit(20)

    rows, total = benchmark(qrepo.get_many_and_count, stmt, count_with_window_function=True)
    assert rows == []
    assert total == 0


def test_bench_repo_upsert_many_aliased(benchmark: BenchmarkFixture, bench_session: Session) -> None:
    repo = AliasedItemRepo(session=bench_session)
    counter = 0

    def run_upsert() -> list[BenchAliasedItem]:
        nonlocal counter
        counter += 1
        batch = [BenchAliasedItem(item_id=i, title=f"Updated {counter}-{i}", category="guides") for i in range(1, 21)]
        result = repo.upsert_many(batch, match_fields=["item_id"], auto_commit=False, auto_expunge=True)
        return list(result)

    rows = benchmark(run_upsert)
    assert len(rows) == 20


def test_bench_listener_plain_and_audited_commit(benchmark: BenchmarkFixture, listener_session: Session) -> None:
    author = listener_session.get(BenchAuthor, 1)
    plain = listener_session.get(BenchAliasedItem, 1)
    assert author is not None
    assert plain is not None
    counter = 0

    def run_commits() -> None:
        nonlocal counter
        counter += 1
        plain.title = f"Plain {counter}"
        listener_session.commit()
        author.bio = f"Bio {counter}"
        listener_session.commit()

    benchmark(run_commits)
    assert author.bio == f"Bio {counter}"


def test_bench_filter_compilation_dateeq_exists_cursor(benchmark: BenchmarkFixture) -> None:
    date_filter = ComparisonFilter(field_name="published_at", operator="dateeq", value=dt.date(2026, 1, 2))
    exists_filter = ExistsFilter(values=[BenchBook.author_id == BenchAuthor.id])
    cursor_filter = CursorFilter(keys=[("id", "asc")], limit=20)
    filterset = AuthorFilterSet(name__contains="Author", books__title__contains="Book", search_string="Author")
    base_books = select(BenchBook)
    base_authors = select(BenchAuthor)

    def compile_filters() -> tuple[str, str]:
        s1 = date_filter.append_to_statement(base_books, BenchBook)
        s2 = filterset.append_to_statement(
            cursor_filter.append_to_statement(
                exists_filter.append_to_statement(base_authors, BenchAuthor),
                BenchAuthor,
            ),
            BenchAuthor,
        )
        return str(s1), str(s2)

    sql1, sql2 = benchmark(compile_filters)
    assert "published_at >=" in sql1
    assert "EXISTS" in sql2

from __future__ import annotations

import pytest

from advanced_alchemy.utils.text import camelize, check_email, slugify


def test_check_email() -> None:
    valid_email = "test@test.com"
    valid_email_upper = "TEST@TEST.COM"

    assert check_email(valid_email) == valid_email
    assert check_email(valid_email_upper) == valid_email


@pytest.mark.parametrize(
    ("raw", "allow_unicode", "separator", "expected"),
    [
        ("This is a Test!", False, None, "this-is-a-test"),
        ("This is a Test!", False, "_", "this_is_a_test"),
        ("Café Crème!", False, None, "cafe-creme"),
        ("Café Crème!", True, None, "café-crème"),
        ("  --leading_and--trailing__  ", False, None, "leading_and-trailing"),
    ],
)
def test_slugify(raw: str, allow_unicode: bool, separator: str | None, expected: str) -> None:
    assert slugify(raw, allow_unicode=allow_unicode, separator=separator) == expected


def test_slugify_uncached_and_camelize_cache() -> None:
    camelize.cache_clear()

    assert not hasattr(slugify, "cache_info")
    assert slugify("Hello World") == "hello-world"
    assert slugify("Hello World") == "hello-world"

    assert camelize("hello_world") == "helloWorld"
    assert camelize("hello_world") == "helloWorld"
    assert camelize.cache_info().hits == 1

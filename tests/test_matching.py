from datetime import UTC, datetime

from abs_readwise.matching import find_book, normalise_id, normalise_title, surnames
from abs_readwise.models import AbsSession, ReadwiseBook

T = datetime(2026, 12, 1, tzinfo=UTC)


def session(title="Book A", authors=("Jane Doe",), isbn=None, asin=None, item="li_a"):
    return AbsSession(
        id="s1", item_id=item, media_type="book", title=title, subtitle=None, authors=authors,
        isbn=isbn, asin=asin, duration=3600.0, start_pos=0, end_pos=60, listened=60,
        started_at=T, updated_at=T,
    )


def rw(book_id, title="Book A", author="Jane Doe", isbn=None, asin=None, status="want_to_read"):
    return ReadwiseBook(book_id, title, author, status, None, isbn, asin)


def test_normalise_title():
    assert normalise_title("The Book: A Story (Unabridged) [Dramatized]") == "book"
    assert normalise_title("Café & Co") == normalise_title("Cafe and Co") == "cafe and co"
    assert normalise_title("  An  Odd—Title!  ") == "odd title"


def test_surnames():
    assert surnames("Jane Doe") == {"doe"}
    assert surnames("Doe, Jane") == {"doe"}
    assert surnames("Van Pelt, Shelby") == surnames("Shelby Van Pelt") == {"pelt"}
    assert surnames("Jane Doe, John Roe") == {"doe", "roe"}
    assert surnames("Jane Doe; John Roe") == {"doe", "roe"}
    assert surnames("") == set()


def test_normalise_id():
    assert normalise_id("978-1-4165-8791-0") == "9781416587910"
    assert normalise_id(" b00abc ") == "B00ABC"
    assert normalise_id("") is None and normalise_id(None) is None


def test_unabridged_suffix_matches():
    assert find_book(session(title="Book A (Unabridged)"), [rw(1)], {}) == (1, "title", [])


def test_missing_subtitle_matches():
    assert find_book(session(title="Book A: A Story"), [rw(1)], {}) == (1, "title", [])


def test_last_first_author():
    assert find_book(session(), [rw(1, author="Doe, Jane")], {}) == (1, "title", [])


def test_accents_and_ampersand():
    match = find_book(session(title="Café & Co", authors=("Zoë Brontë",)), [rw(1, "Cafe and Co", "Zoe Bronte")], {})
    assert match == (1, "title", [])


def test_isbn_with_hyphens():
    library = [rw(1, title="Something Else", isbn="9781416587910")]
    assert find_book(session(isbn="978-1-4165-8791-0"), library, {}) == (1, "isbn", [])


def test_asin():
    library = [rw(1, title="Something Else", asin="B000TEST01")]
    assert find_book(session(asin="b000test01"), library, {}) == (1, "asin", [])


def test_link_wins_over_title():
    assert find_book(session(), [rw(1), rw(2, title="Other")], {"li_a": 2}) == (2, "link", [])


def test_link_to_missing_book_finds_nothing():
    assert find_book(session(), [rw(1)], {"li_a": 99}) == (None, None, [])


def test_two_title_hits_are_ambiguous():
    library = [rw(1), rw(2), rw(3, title="Other")]
    book_id, matched_by, candidates = find_book(session(), library, {})
    assert (book_id, matched_by) == (None, None)
    assert [b.id for b in candidates] == [1, 2]


def test_different_author_no_match():
    assert find_book(session(), [rw(1, author="John Roe")], {}) == (None, None, [])


def test_no_authors_matches_title_alone():
    assert find_book(session(authors=()), [rw(1)], {}) == (1, "title", [])


def test_nothing_found():
    assert find_book(session(title="Book Z"), [rw(1)], {}) == (None, None, [])


def test_cyrillic_title_and_author():
    meta = session(title="Мастер и Маргарита", authors=("Михаил Булгаков",))
    assert normalise_title("Мастер и Маргарита") == "мастер и маргарита"
    assert surnames("Булгаков, Михаил") == {"булгаков"}
    assert find_book(meta, [rw(1, "Мастер и Маргарита", "Булгаков, Михаил")], {}) == (1, "title", [])


def test_japanese_title_with_full_width_colon():
    assert normalise_title("ノルウェイの森：上") == normalise_title("ノルウェイの森")
    assert normalise_title("ノルウェイの森") != ""

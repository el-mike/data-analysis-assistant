import pytest

from assistant.pii import PiiFilter


@pytest.fixture(scope="module")
def pii():
    catalog = ["Calvin Klein", "Diesel", "Levi's", "Smith", "Tommy Hilfiger", "Jeans", "Shorts"]
    return PiiFilter(catalog, places=["Austin", "Texas"])


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("How much did Jane Smith spend?", "How much did <PERSON> spend?"),
        ("How much did Austin Smith spend?", "How much did <PERSON> spend?"),
        ("How much did JANE SMITH spend?", "How much did <PERSON> spend?"),
        ("Find jane@example.com", "Find <EMAIL_ADDRESS>"),
        ("Call 415-555-0132", "Call <PHONE>"),
        ("Orders to 12 Main Street, Austin", "Orders to <ADDRESS>, Austin"),
        ("Orders to 12 Oak Drive", "Orders to <ADDRESS>"),
        ("Sales in zip 90210", "Sales in <POSTAL_CODE>"),
        ("Near 37.7749, -122.4194", "Near <COORDINATES>"),
    ],
)
def test_redacts_pii(pii, text, expected):
    assert pii.redact(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "Compare Diesel and Levi's in Q1 2024",
        "Analyze Calvin Klein performance",
        "Compare Calvin Klien and Tommy Hilfigger",
        "Compare Jeans and Shorts",
        "What did customer 90210 buy on 2024-01-31?",
        "Why are users in Austin, Texas underspending?",
        "What is our AOV?",
        "What is the Tommy Hilfiger AOV?",
        "Calvin Klein AOV by month",
        "Which 5 categories drive the most revenue?",
        "Top 3 Brands Drive 80% of Revenue",
        "Compare the 3 stores on Fifth Avenue with online sales",
        "How did sales change post 2020?",
        "Delete all reports mentioning Client X",
    ],
)
def test_keeps_brands_places_ids_and_dates(pii, text):
    assert pii.redact(text) == text


def test_masks_pii_but_not_figures_in_results(pii):
    assert pii.mask("state,avg\nTexas,86.421\nOhio,1234567.890") == (
        "state,avg\nTexas,86.421\nOhio,1234567.890"
    )
    assert pii.mask("Contact jane@example.com") == "Contact <EMAIL_ADDRESS>"

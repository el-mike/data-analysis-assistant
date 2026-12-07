import pytest
from pydantic import ValidationError

from assistant.data.users import User, load_users


def test_users_file_is_valid():
    users = load_users()
    assert users["anna"].brands == ["Diesel", "Levi's"]
    assert users["ceo"].role == "ceo"


def test_manager_without_brands_is_rejected():
    with pytest.raises(ValidationError):
        User(id="eve", role="manager")

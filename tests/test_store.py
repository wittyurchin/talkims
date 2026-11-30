import pytest

from talkims.inventory.store import Refused, Store


def test_received_and_produced_add_stock_issued_subtracts():
    store = Store()
    store.save_entry("received", "K120", 20, "Balaji Kraft")
    store.save_entry("produced", "B312", 500, "Machine 2")
    store.save_entry("issued", "K120", 30, "Machine 1")
    stock = {item["code"]: item["stock"] for item in store.list_items()}
    assert stock["K120"] == 90
    assert stock["B312"] == 600


def test_issue_beyond_stock_is_refused_and_changes_nothing():
    store = Store()
    with pytest.raises(Refused, match="Only 100 reel"):
        store.save_entry("issued", "K150", 101, "Machine 1")
    assert store.items["K150"].stock == 100
    assert store.list_entries() == []


def test_a_receipt_needs_a_supplier_and_a_batch_a_machine():
    store = Store()
    with pytest.raises(Refused, match="not a known supplier"):
        store.save_entry("received", "K120", 5, "Machine 1")
    with pytest.raises(Refused, match="not a known machine"):
        store.save_entry("produced", "B312", 5, "Balaji Kraft")


def test_undo_reverses_only_the_newest_entry():
    store = Store()
    store.save_entry("received", "K120", 20, "Balaji Kraft")
    store.save_entry("produced", "B314", 50, "Machine 3")
    removed = store.undo_entry()
    assert removed["item_code"] == "B314"
    assert store.items["B314"].stock == 100
    assert store.items["K120"].stock == 120
    assert len(store.list_entries()) == 1


def test_undo_with_nothing_to_cancel_is_refused():
    with pytest.raises(Refused):
        Store().undo_entry()

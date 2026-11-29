from app.websocket.dispatcher import ConnectorAdapter
from app.websocket.protocol import (
    ACTION_COST_CENTRE_CREATE,
    ACTION_COST_CATEGORY_CREATE,
    ACTION_GODOWN_CREATE,
    ACTION_GROUP_CREATE,
    ACTION_STOCK_GROUP_CREATE,
    ACTION_STOCK_ITEM_UPDATE,
    ACTION_STOCK_CATEGORY_CREATE,
    ACTION_STOCK_ITEM_CREATE,
    ACTION_UNIT_CREATE,
    ACTION_VOUCHER_UPDATE,
)


def command(action: str, values: dict):
    payload = {"tally_company_guid": "company-guid", "tally_company_name": "Company", **values}
    return ConnectorAdapter().to_connector(
        {"action": action, "payload": payload, "correlation_id": "corr-1", "job_id": "job-1"}
    )


def test_catalog_create_actions_map_to_bridge_job_operations():
    cases = [
        (ACTION_GROUP_CREATE, {"name": "Expenses", "parent": "Primary"}, "create_group", "group"),
        (ACTION_STOCK_GROUP_CREATE, {"name": "Finished Goods", "parent": "Primary"}, "create_stock_group", "stock_group"),
        (ACTION_STOCK_ITEM_CREATE, {"name": "Widget", "parent": "Finished Goods", "unit": "Nos", "product_code": "620429", "opening_balance": "2", "opening_rate": "5.25"}, "create_stock_item", "stock_item"),
        (ACTION_STOCK_CATEGORY_CREATE, {"name": "Color"}, "create_stock_category", "stock_category"),
        (ACTION_UNIT_CREATE, {"name": "Nos", "is_simple": True}, "create_unit", "unit"),
        (ACTION_GODOWN_CREATE, {"name": "Main", "parent": "Primary"}, "create_godown", "godown"),
        (ACTION_COST_CENTRE_CREATE, {"name": "Sales Team", "parent": "Primary", "category": "Departments"}, "create_cost_centre", "cost_centre"),
        (ACTION_COST_CATEGORY_CREATE, {"name": "Departments", "allocate_revenue": True, "allocate_non_revenue": False}, "create_cost_category", "cost_category"),
    ]
    for action, values, operation, field in cases:
        wire = command(action, values)
        assert wire["job"]["operation"] == operation
        assert wire["job"][field]["name"] == values["name"]
        if field == "stock_item":
            assert wire["job"][field]["product_code"] == values["product_code"]
        assert wire["job"]["company_guid"] == "company-guid"


def test_stock_category_create_defaults_to_a_top_level_category():
    wire = command(ACTION_STOCK_CATEGORY_CREATE, {"name": "Color"})
    assert wire["job"]["operation"] == "create_stock_category"
    assert wire["job"]["stock_category"] == {"name": "Color", "parent": ""}


def test_stock_item_update_forwards_product_code():
    wire = command(
        ACTION_STOCK_ITEM_UPDATE,
        {"target_name": "Widget", "product_code": "620429"},
    )
    assert wire["job"]["operation"] == "update_stock_item"
    assert wire["job"]["stock_item_update"]["target_name"] == "Widget"
    assert wire["job"]["stock_item_update"]["product_code"] == "620429"


def test_unit_create_forwards_simple_and_compound_unit_fields():
    simple = command(
        ACTION_UNIT_CREATE,
        {"name": "Pcs", "is_simple": True, "original_name": "Pieces", "decimal_places": 0},
    )["job"]["unit"]
    assert simple["original_name"] == "Pieces"
    assert simple["decimal_places"] == 0
    assert "conversion" not in simple
    assert "base_unit" not in simple

    compound = command(
        ACTION_UNIT_CREATE,
        {
            "name": "Doz",
            "is_simple": False,
            "base_unit": "Doz",
            "additional_unit": "Pcs",
            "conversion": "12",
        },
    )["job"]["unit"]
    assert compound["base_unit"] == "Doz"
    assert compound["additional_unit"] == "Pcs"
    assert compound["conversion"] == "12"


def test_voucher_update_includes_target_guid_and_normalized_voucher():
    wire = command(
        ACTION_VOUCHER_UPDATE,
        {
            "voucher_guid": "voucher-guid",
            "voucher_type": "Purchase",
            "date": "2026-11-20",
            "reference": "JE-1",
            "voucher_number": "MY-PUR-17",
            "supplier_reference": "SELLER-INV-42",
            "narration": "Updated",
            "auto_number": False,
            "lines": [
                {"ledger": "Rent", "amount": "100", "is_debit": True},
                {"ledger": "Cash", "amount": "100", "is_debit": False},
            ],
        },
    )
    assert wire["job"]["operation"] == "update_voucher"
    assert wire["job"]["voucher_guid"] == "voucher-guid"
    assert wire["job"]["voucher"]["voucher_type"] == "Purchase"
    assert wire["job"]["voucher"]["voucher_number"] == "MY-PUR-17"
    assert wire["job"]["voucher"]["supplier_reference"] == "SELLER-INV-42"

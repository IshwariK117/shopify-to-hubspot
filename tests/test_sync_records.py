"""Unit tests for pure helpers inside sync_records.py.

Each test is documented with a short comment describing what behaviour it
verifies so the intent stays clear.
"""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sync_records import (
    apply_transforms,
    map_properties,
    safe_get_by_path,
    validate_value,
)


# Verify we can pull a deeply nested value using dotted paths.
def test_safe_get_by_path_returns_nested_value():
    shopify_obj = {
        "customer": {
            "default_address": {
                "city": "Toronto",
            }
        }
    }

    result = safe_get_by_path(shopify_obj, "customer.default_address.city")

    assert result == "Toronto"


# Confirm missing keys gracefully return None instead of raising.
def test_safe_get_by_path_returns_none_for_missing_key():
    shopify_obj = {"customer": {"default_address": {}}}

    result = safe_get_by_path(shopify_obj, "customer.default_address.city")

    assert result is None


# Confirm a non-dict intermediate causes a graceful None response.
def test_safe_get_by_path_non_dict_intermediate_returns_none():
    shopify_obj = {"customer": "not-a-dict"}

    result = safe_get_by_path(shopify_obj, "customer.default_address")

    assert result is None


# Ensure chained transforms can cast and format numeric input.
def test_apply_transforms_casts_and_formats():
    value = 1004
    transforms = ["str", "format:Shopify Order #{}"]

    result = apply_transforms(value, transforms)

    assert result == "Shopify Order #1004"


# Make sure float casting works on numeric strings.
def test_apply_transforms_handles_float_conversion():
    value = "534.10"
    transforms = ["float"]

    result = apply_transforms(value, transforms)

    assert result == 534.10


# Validate that invalid int casting returns None rather than raising.
def test_apply_transforms_invalid_int_results_none():
    value = "not-a-number"
    transforms = ["int"]

    result = apply_transforms(value, transforms)

    assert result is None


# Confirm the helper simply returns None when no transforms are supplied.
def test_apply_transforms_no_transforms_returns_original():
    value = "unchanged"

    result = apply_transforms(value, [])

    assert result == "unchanged"


# Verify we can chain float conversion followed by formatting.
def test_apply_transforms_float_then_format():
    value = "534.10"
    transforms = ["float", "format:Amount {:.2f}"]

    result = apply_transforms(value, transforms)

    assert result == "Amount 534.10"


# Ensure unknown transform tokens simply leave the value untouched.
def test_apply_transforms_unknown_token_is_ignored():
    value = "foo"
    transforms = ["unknown", "str"]

    result = apply_transforms(value, transforms)

    assert result == "foo"


# Confirm numeric string can be converted to int successfully.
def test_apply_transforms_handles_int_cast_from_string():
    value = "42"
    transforms = ["int"]

    result = apply_transforms(value, transforms)

    assert result == 42


@pytest.mark.parametrize(
    "value,validator,expected",
    [
        ("valid@example.com", "email", "valid@example.com"),
        ("invalid-email", "email", None),
        ("+1 (555) 123-4567", "phone", "+1 (555) 123-4567"),
        ("not a phone", "phone", None),
    ],
)
def test_validate_value_handles_email_and_phone(value, validator, expected):
    assert validate_value(value, validator) == expected


# Ensure uppercase characters in email address still validate.
def test_validate_value_accepts_uppercase_email():
    value = "USER@EXAMPLE.COM"

    result = validate_value(value, "email")

    assert result == value


# Check that skipped validation leaves the value untouched.
def test_validate_value_returns_value_when_no_validator():
    value = "anything"

    result = validate_value(value, None)

    assert result == value


# Confirm unsupported validator names pass the value through untouched.
def test_validate_value_unknown_validator_returns_value():
    value = "something"

    result = validate_value(value, "unsupported")

    assert result == value


# Ensure whitespace around phone numbers still validates.
def test_validate_value_phone_with_spaces_validates():
    value = "  +1 555 123 4567  "

    result = validate_value(value, "phone")

    assert result.strip() == "+1 555 123 4567"


# Make sure alphabetic characters invalidate phone numbers.
def test_validate_value_phone_rejects_letters():
    value = "555-ABC-1234"

    result = validate_value(value, "phone")

    assert result is None


# Confirm metafield and field sources are mapped and transformed correctly.
def test_map_properties_handles_field_and_metafield_sources():
    shopify_obj = {
        "id": 123,
        "order_number": 1004,
        "customer": {"email": "test@example.com"},
        "metafields": {
            "custom": {
                "customer_tier": "gold",
            }
        },
    }

    mappings = [
        {
            "source": {"type": "field", "path": "order_number"},
            "target": "dealname",
            "transform": ["str", "format:Order #{}"],
        },
        {
            "source": {"type": "field", "path": "customer.email"},
            "target": "shopify_customer_email",
            "validate": "email",
        },
        {
            "source": {
                "type": "metafield",
                "namespace": "custom",
                "key": "customer_tier",
            },
            "target": "shopify_customer_tier",
        },
    ]

    result = map_properties(shopify_obj, mappings)

    assert result["dealname"] == "Order #1004"
    assert result["shopify_customer_email"] == "test@example.com"
    assert result["shopify_customer_tier"] == "gold"


# Ensure nested field paths (dot notation) resolve correctly in mappings.
def test_map_properties_handles_nested_field_path():
    shopify_obj = {
        "customer": {
            "default_address": {
                "city": "Toronto",
            }
        }
    }
    mappings = [
        {
            "source": {"type": "field", "path": "customer.default_address.city"},
            "target": "customer_city",
        }
    ]

    result = map_properties(shopify_obj, mappings)

    assert result["customer_city"] == "Toronto"


# Ensure invalid email is dropped when validation fails during mapping.
def test_map_properties_drops_invalid_email():
    shopify_obj = {
        "customer": {"email": "invalid-email"},
        "metafields": {"custom": {}},
    }
    mappings = [
        {
            "source": {"type": "field", "path": "customer.email"},
            "target": "shopify_customer_email",
            "validate": "email",
        }
    ]

    result = map_properties(shopify_obj, mappings)

    assert result["shopify_customer_email"] is None


# Verify mapping handles missing metafields without raising exceptions.
def test_map_properties_handles_missing_metafield():
    shopify_obj = {"metafields": {}}
    mappings = [
        {
            "source": {
                "type": "metafield",
                "namespace": "custom",
                "key": "missing",
            },
            "target": "shopify_missing",
        }
    ]

    result = map_properties(shopify_obj, mappings)

    assert result["shopify_missing"] is None


# Confirm targets still exist even when the source value is missing.
def test_map_properties_missing_source_still_sets_key():
    shopify_obj = {}
    mappings = [
        {
            "source": {"type": "field", "path": "does.not.exist"},
            "target": "missing_field",
        }
    ]

    result = map_properties(shopify_obj, mappings)

    assert "missing_field" in result and result["missing_field"] is None


# Validate that later mappings can overwrite earlier values for same target.
def test_map_properties_last_mapping_wins_for_same_target():
    shopify_obj = {"order_number": 1004}
    mappings = [
        {
            "source": {"type": "field", "path": "order_number"},
            "target": "dealname",
            "transform": ["str", "format:First {}"],
        },
        {
            "source": {"type": "field", "path": "order_number"},
            "target": "dealname",
            "transform": ["str", "format:Second {}"],
        },
    ]

    result = map_properties(shopify_obj, mappings)

    assert result["dealname"] == "Second 1004"


# Ensure transforms and validation are applied sequentially within mapping.
def test_map_properties_transform_then_validate_phone():
    shopify_obj = {
        "metafields": {
            "custom": {
                "support_number": "  +1 555 123 4567  ",
            }
        }
    }
    mappings = [
        {
            "source": {
                "type": "metafield",
                "namespace": "custom",
                "key": "support_number",
            },
            "target": "support_phone",
            "transform": ["str"],
            "validate": "phone",
        }
    ]

    result = map_properties(shopify_obj, mappings)

    assert result["support_phone"] == "  +1 555 123 4567  "


# Ensure transformations can convert to float proactively before validation.
def test_map_properties_transform_then_validate():
    shopify_obj = {"metafields": {"custom": {"amount": "534.10"}}}
    mappings = [
        {
            "source": {
                "type": "metafield",
                "namespace": "custom",
                "key": "amount",
            },
            "target": "deal_amount",
            "transform": ["float"],
        }
    ]

    result = map_properties(shopify_obj, mappings)

    assert result["deal_amount"] == 534.10


# Make sure None input combined with transforms stays None.
def test_map_properties_none_value_stays_none_through_transforms():
    shopify_obj = {"metafields": {"custom": {}}}
    mappings = [
        {
            "source": {
                "type": "metafield",
                "namespace": "custom",
                "key": "missing",
            },
            "target": "some_field",
            "transform": ["str", "format:Value {}"],
        }
    ]

    result = map_properties(shopify_obj, mappings)

    assert result["some_field"] is None


# Verify mapping handles mix of valid and invalid entries without interfering.
def test_map_properties_mixed_validity_outputs_expected_values():
    shopify_obj = {
        "customer": {"email": "invalid-email"},
        "metafields": {"custom": {"customer_tier": "silver"}},
    }
    mappings = [
        {
            "source": {"type": "field", "path": "customer.email"},
            "target": "shopify_customer_email",
            "validate": "email",
        },
        {
            "source": {
                "type": "metafield",
                "namespace": "custom",
                "key": "customer_tier",
            },
            "target": "shopify_customer_tier",
        },
    ]

    result = map_properties(shopify_obj, mappings)

    assert result["shopify_customer_email"] is None
    assert result["shopify_customer_tier"] == "silver"



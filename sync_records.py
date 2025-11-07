import os, sys, json, time, requests
from pathlib import Path
import argparse
from dotenv import load_dotenv

# Ensure project root is importable (so 'config' package is found)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config.registry import load_config, list_mappings, get_hubspot_default_group, get_hubspot_properties

load_dotenv()

SHOPIFY_STORE_URL = os.getenv("SHOPIFY_STORE_URL", "").rstrip("/")
SHOPIFY_ACCESS_TOKEN = os.getenv("SHOPIFY_ACCESS_TOKEN")
HUBSPOT_TOKEN = os.getenv("HUBSPOT_ACCESS_TOKEN")

if not (SHOPIFY_STORE_URL and SHOPIFY_ACCESS_TOKEN and HUBSPOT_TOKEN):
    raise RuntimeError("Set SHOPIFY_STORE_URL, SHOPIFY_ACCESS_TOKEN and HUBSPOT_ACCESS_TOKEN in .env")

HS_HEADERS = {"Authorization": f"Bearer {HUBSPOT_TOKEN}", "Content-Type": "application/json"}
SHOP_HEADERS = {"X-Shopify-Access-Token": SHOPIFY_ACCESS_TOKEN, "Content-Type": "application/json"}
CFG = load_config()
# Get API version from first object's source.api_version, or default
first_obj = CFG.get("objects", [{}])[0]
SHOPIFY_API_VERSION = first_obj.get("source", {}).get("api_version", "2025-01")

# --- Shopify helpers (with basic 429 backoff) ---
def _get(url, max_retries=5):
    backoff = 0.5
    for _ in range(max_retries):
        r = requests.get(url, headers=SHOP_HEADERS)
        if r.status_code != 429:
            return r
        time.sleep(backoff)
        backoff = min(backoff * 2, 8)
    return r


def fetch_all_shopify(resource_type, limit=250):
    records = []
    since_id = None
    while True:
        url = f"https://{SHOPIFY_STORE_URL}/admin/api/{SHOPIFY_API_VERSION}/{resource_type}.json?limit={limit}"
        if since_id:
            url += f"&since_id={since_id}"
        r = _get(url)
        r.raise_for_status()
        key = resource_type
        # Shopify uses plural keys, e.g., customers -> "customers"
        batch = r.json().get(key, [])
        if not batch:
            break
        records.extend(batch)
        since_id = batch[-1]["id"]
        if len(batch) < limit:
            break
        time.sleep(0.1)
    return records


def fetch_metafields(resource_type, resource_id):
    url = f"https://{SHOPIFY_STORE_URL}/admin/api/{SHOPIFY_API_VERSION}/{resource_type}/{resource_id}/metafields.json"
    r = _get(url)
    r.raise_for_status()
    metafields = {}
    for mf in r.json().get("metafields", []):
        metafields[f"{mf['namespace']}.{mf['key']}"] = mf.get("value")
    return metafields
#namespace: custom
#key:blood_group
#value:A+



def attach_metafields(resource_type, row):
    """Attach metafields for a single row into row['metafields'][namespace][key] = value."""
    try:
        mf = fetch_metafields(resource_type, row["id"])
        row.setdefault("metafields", {})
        for k, v in mf.items():
            ns, key = k.split(".", 1)
            row["metafields"].setdefault(ns, {})[key] = v
        if os.getenv("DEBUG") == "1":
            print(f"  📋 Fetched metafields for {resource_type} {row['id']}: {mf}")
    except Exception as e:
        print(f"⚠ failed to fetch {resource_type} metafields:", e)


# --- New features: Shopify metafield creation, write-back, transforms, validations ---
def _shopify_metafield_type_to_api(type_str):
    """Convert config metafield type to Shopify API type."""
    mapping = {
        "single_line_text_field": "single_line_text_field",
        "multi_line_text_field": "multi_line_text_field",
        "number_integer": "number_integer",
        "number_decimal": "number_decimal",
        "date": "date",
        "boolean": "boolean",
    }
    return mapping.get(type_str, "single_line_text_field")


def _shopify_resource_to_owner_type(resource_type):
    """Convert resource type to Shopify owner type for GraphQL."""
    mapping = {
        "customers": "CUSTOMER",
        "orders": "ORDER",
        "products": "PRODUCT",
        "variants": "PRODUCT_VARIANT",
    }
    return mapping.get(resource_type, "CUSTOMER")


def _shopify_type_to_graphql_type(type_str):
    """Convert config type to Shopify GraphQL metafield type enum."""
    mapping = {
        "single_line_text_field": "SINGLE_LINE_TEXT_FIELD",
        "multi_line_text_field": "MULTI_LINE_TEXT_FIELD",
        "number_integer": "NUMBER_INTEGER",
        "number_decimal": "NUMBER_DECIMAL",
        "date": "DATE",
        "boolean": "BOOLEAN",
        "json": "JSON",
        "url": "URL",
        "color": "COLOR",
    }
    return mapping.get(type_str, "SINGLE_LINE_TEXT_FIELD")


def ensure_shopify_metafields(resource_type, metafields_config):
    """Create metafield definitions in Shopify using GraphQL Admin API."""
    if not metafields_config:
        return
    
    owner_type = _shopify_resource_to_owner_type(resource_type)
    graphql_url = f"https://{SHOPIFY_STORE_URL}/admin/api/{SHOPIFY_API_VERSION}/graphql.json"
    
    for mf in metafields_config:
        namespace = mf.get("namespace")
        key = mf.get("key")
        mf_type = _shopify_type_to_graphql_type(mf.get("type", "single_line_text_field"))
        name = key.replace("_", " ").title()  # Use key to generate name
        description = mf.get("description", "")
        
        # First, check if metafield definition already exists
        check_query = f"""
        query {{
            metafieldDefinitions(first: 1, ownerType: {owner_type}, namespace: "{namespace}", key: "{key}") {{
                edges {{
                    node {{
                        id
                        name
                    }}
                }}
            }}
        }}
        """
        
        check_payload = {"query": check_query}
        r = requests.post(graphql_url, headers=SHOP_HEADERS, json=check_payload)
        
        if r.status_code == 200:
            check_response = r.json()
            if "errors" not in check_response:
                data = check_response.get("data", {})
                edges = data.get("metafieldDefinitions", {}).get("edges", [])
                if edges:
                    print(f"✅ Metafield definition exists: {namespace}.{key}")
                    continue
        
        # Create metafield definition via GraphQL
        # Escape description for GraphQL
        desc_escaped = description.replace('"', '\\"').replace('\n', '\\n')
        name_escaped = name.replace('"', '\\"')
        
        create_def_mutation = f"""
        mutation {{
            metafieldDefinitionCreate(
                definition: {{
                    name: "{name_escaped}"
                    namespace: "{namespace}"
                    key: "{key}"
                    description: "{desc_escaped}"
                    type: "{mf_type.lower()}"
                    ownerType: {owner_type}
                }}
            ) {{
                createdDefinition {{
                    id
                    name
                }}
                userErrors {{
                    field
                    message
                }}
            }}
        }}
        """
        
        create_payload = {"query": create_def_mutation}
        r = requests.post(graphql_url, headers=SHOP_HEADERS, json=create_payload)
        
        if r.status_code == 200:
            response_data = r.json()
            # Check for GraphQL errors
            if "errors" in response_data:
                error_msgs = [e.get("message", "") for e in response_data["errors"]]
                print(f"⚠ GraphQL errors for {namespace}.{key}: {'; '.join(error_msgs)}")
                continue
            
            data = response_data.get("data", {})
            result = data.get("metafieldDefinitionCreate", {})
            errors = result.get("userErrors", [])
            
            if errors:
                error_msg = "; ".join([e.get("message", "") for e in errors])
                if "already exists" in error_msg.lower() or "duplicate" in error_msg.lower():
                    print(f"✅ Metafield definition already exists: {namespace}.{key}")
                else:
                    print(f"⚠ Failed to create {namespace}.{key}: {error_msg}")
            else:
                created = result.get("createdDefinition")
                if created:
                    print(f"✅ Created Shopify metafield definition: {namespace}.{key}")
                else:
                    print(f"⚠ Unexpected response for {namespace}.{key}: {response_data}")
        else:
            print(f"⚠ GraphQL request failed for {namespace}.{key}: {r.status_code}")
            try:
                print(f"   Response: {r.text[:300]}")
            except:
                pass


def write_back_defaults(resource_type, resource_id, defaults_config):
    """Write default values to Shopify metafields.
    If force is enabled, overwrites existing values. Otherwise only writes if empty.
    """
    if not defaults_config or not defaults_config.get("enabled"):
        return
    
    force = defaults_config.get("force", False)
    
    for default in defaults_config.get("defaults", []):
        namespace = default.get("namespace")
        key = default.get("key")
        constant = default.get("constant", "")
        
        # Skip if constant is empty (Shopify doesn't allow blank values)
        if not constant or not str(constant).strip():
            if os.getenv("DEBUG") == "1":
                print(f"  Skipping {namespace}.{key} - constant is empty")
            continue
        
        # Always check if metafield exists first (even if created during customer creation)
        existing_metafield_id = None
        current_value = None
        try:
            # First, try to get the metafield ID directly
            mf_url = f"https://{SHOPIFY_STORE_URL}/admin/api/{SHOPIFY_API_VERSION}/{resource_type}/{resource_id}/metafields.json?namespace={namespace}&key={key}"
            mf_r = _get(mf_url)
            if mf_r.status_code == 200:
                mf_list = mf_r.json().get("metafields", [])
                if mf_list:
                    existing_metafield_id = mf_list[0].get("id")
                    current_value = mf_list[0].get("value")
            
            # If metafield exists and has a value (even if manually changed), respect it and skip
            if existing_metafield_id and current_value is not None and str(current_value).strip():
                if os.getenv("DEBUG") == "1":
                    print(f"  Skipping {namespace}.{key} - already has value (respecting user change): {current_value}")
                continue
        except Exception as e:
            if os.getenv("DEBUG") == "1":
                print(f"  Error checking metafield {namespace}.{key}: {e}")
            pass  # Continue to try setting default
        
        # Set/update default value (only if metafield is empty or doesn't exist)
        if existing_metafield_id:
            # Metafield exists but is empty - update it with default
            url = f"https://{SHOPIFY_STORE_URL}/admin/api/{SHOPIFY_API_VERSION}/metafields/{existing_metafield_id}.json"
            payload = {
                "metafield": {
                    "value": constant,
                }
            }
            r = requests.put(url, headers=SHOP_HEADERS, json=payload)
        else:
            # Create new metafield
            url = f"https://{SHOPIFY_STORE_URL}/admin/api/{SHOPIFY_API_VERSION}/metafields.json"
            payload = {
                "metafield": {
                    "namespace": namespace,
                    "key": key,
                    "value": constant,
                    "type": _shopify_metafield_type_to_api(default.get("type", "single_line_text_field")),
                    "owner_resource": resource_type,
                    "owner_id": resource_id,
                }
            }
            r = requests.post(url, headers=SHOP_HEADERS, json=payload)
        
        if r.status_code in (200, 201):
            action = "Updated" if existing_metafield_id else "Wrote"
            print(f"  ✅ {action} default {namespace}.{key} = '{constant}' for {resource_type} {resource_id}")
        elif r.status_code == 422:
            # Validation error - likely metafield definition doesn't exist or duplicate
            error_text = r.text.lower()
            try:
                error_json = r.json()
                error_msg = error_json.get("errors", {}).get("metafield", [{}])[0].get("message", "") or r.text[:200]
            except:
                error_msg = r.text[:200]
            
            if "already exists" in error_text or "duplicate" in error_text:
                # Try to update instead
                if not existing_metafield_id:
                    # Get metafield ID and update
                    mf_url = f"https://{SHOPIFY_STORE_URL}/admin/api/{SHOPIFY_API_VERSION}/{resource_type}/{resource_id}/metafields.json?namespace={namespace}&key={key}"
                    mf_r = _get(mf_url)
                    if mf_r.status_code == 200:
                        mf_list = mf_r.json().get("metafields", [])
                        if mf_list:
                            existing_metafield_id = mf_list[0].get("id")
                            # Update it
                            update_url = f"https://{SHOPIFY_STORE_URL}/admin/api/{SHOPIFY_API_VERSION}/metafields/{existing_metafield_id}.json"
                            update_payload = {"metafield": {"value": constant}}
                            update_r = requests.put(update_url, headers=SHOP_HEADERS, json=update_payload)
                            if update_r.status_code in (200, 201):
                                print(f"  ✅ Updated default {namespace}.{key} = '{constant}' for {resource_type} {resource_id}")
                            else:
                                print(f"  ⚠ Failed to update {namespace}.{key}: {update_r.status_code}")
            else:
                # Show actual error message from Shopify
                print(f"  ⚠ Skipped {namespace}.{key} - {error_msg}")
        else:
            # Other errors - log
            print(f"  ⚠ Failed to write default for {namespace}.{key}: {r.status_code} - {r.text[:100]}")


def apply_transforms(value, transforms):
    """Apply transformations to a value."""
    if not transforms or value is None:
        return value
    for t in transforms:
        if t == "str":
            value = str(value)
        elif t.startswith("format:"):
            fmt = t.replace("format:", "")
            value = fmt.format(value)
        elif t == "int":
            try:
                value = int(float(value))
            except:
                value = None
        elif t == "float":
            try:
                value = float(value)
            except:
                value = None
    return value


def validate_value(value, validation_type):
    """Validate a value (email, phone, etc.)."""
    if not validation_type or value is None:
        return value
    if validation_type == "email":
        import re
        if not re.match(r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$", str(value)):
            return None  # Invalid email
    elif validation_type == "phone":
        import re
        # Basic phone validation (digits, +, -, spaces, parentheses)
        if not re.match(r"^[\d\s\+\-\(\)]+$", str(value)):
            return None  # Invalid phone
    return value

# (Orders/products/customers all use generic fetch_all_shopify and attach_metafields)

# --- HubSpot helpers (v3) ---
def list_hubspot_properties(object_type):
    url = f"https://api.hubapi.com/crm/v3/properties/{object_type}"
    r = requests.get(url, headers=HS_HEADERS)
    r.raise_for_status()
    return r.json().get("results", [])


def create_hubspot_property(object_type, name, label, group_name, ptype="string", field_type="text"):
    url = f"https://api.hubapi.com/crm/v3/properties/{object_type}"
    payload = {
        "name": name,
        "label": label,
        "groupName": group_name,
        "type": ptype,
        "fieldType": field_type,
    }
    return requests.post(url, headers=HS_HEADERS, json=payload)


#its starts from here
#load properties from config/config.yaml
#fetch existing properties from HubSpot
#create new properties if they don't exist


def upsert_hubspot_object(hs_object, properties):
    url = f"https://api.hubapi.com/crm/v3/objects/{hs_object}"
    return requests.post(url, headers=HS_HEADERS, json={"properties": properties})


def search_hubspot_object(hs_object, prop_name, prop_value):
    """Search a HubSpot object by a property value. Returns first object dict or None."""
    url = f"https://api.hubapi.com/crm/v3/objects/{hs_object}/search"
    payload = {
        "filterGroups": [
            {
                "filters": [
                    {
                        "propertyName": prop_name,
                        "operator": "EQ",
                        "value": prop_value,
                    }
                ]
            }
        ],
        "limit": 1,
        "properties": [prop_name],
    }
    r = requests.post(url, headers=HS_HEADERS, json=payload)
    if r.status_code not in (200, 201):
        return None
    results = r.json().get("results", [])
    return results[0] if results else None


def update_hubspot_object(hs_object, object_id, properties):
    url = f"https://api.hubapi.com/crm/v3/objects/{hs_object}/{object_id}"
    return requests.patch(url, headers=HS_HEADERS, json={"properties": properties})


def upsert_hubspot_object_by_key(hs_object, properties, unique_prop=None):
    """If unique_prop is provided and present in properties, update existing; else create new."""
    if unique_prop and properties.get(unique_prop) not in (None, ""):
        existing = search_hubspot_object(hs_object, unique_prop, properties[unique_prop])
        if existing and existing.get("id"):
            return update_hubspot_object(hs_object, existing["id"], properties)
    
    # Try to create, but if we get a 409 conflict, search and update
    r = upsert_hubspot_object(hs_object, properties)
    if r.status_code == 409:
        # Contact/object already exists - try to find and update it
        if unique_prop and properties.get(unique_prop) not in (None, ""):
            existing = search_hubspot_object(hs_object, unique_prop, properties[unique_prop])
            if existing and existing.get("id"):
                return update_hubspot_object(hs_object, existing["id"], properties)
        # If we can't find it, return the 409 error
    return r


# --- Mapping helpers ---
def safe_get_by_path(obj, path):
    cur = obj
    for p in path.split("."):
        if isinstance(cur, dict) and p in cur:
            cur = cur[p]
        else:
            return None
    return cur


# (removed customer-specific helper; use attach_metafields instead)


def map_properties(shopify_obj, mappings_config):
    """Map Shopify object to HubSpot properties using mappings config with transforms and validations."""
    props = {}
    for mapping in mappings_config:
        source = mapping.get("source", {})
        target = mapping.get("target")
        transforms = mapping.get("transform", [])
        validation = mapping.get("validate")
        
        # Get source value
        if source.get("type") == "field":
            value = safe_get_by_path(shopify_obj, source.get("path"))
        elif source.get("type") == "metafield":
            ns = source.get("namespace")
            key = source.get("key")
            value = safe_get_by_path(shopify_obj, f"metafields.{ns}.{key}")
            if os.getenv("DEBUG") == "1":
                print(f"  🔍 Reading metafield {ns}.{key} = {value} (from shopify_obj)")
        else:
            value = None
        
        # Apply transforms
        value = apply_transforms(value, transforms)
        
        # Apply validation
        value = validate_value(value, validation)
        
        props[target] = value
    return props




def run_mapping(mapping):
    """Run a mapping using the new config structure."""
    source_config = mapping.get("source", {})
    target_config = mapping.get("target", {})
    mappings_config = mapping.get("mappings", [])
    
    src_system = source_config.get("system")
    src_resource = source_config.get("resource")
    src_api_version = source_config.get("api_version", SHOPIFY_API_VERSION)
    ensure_mf = source_config.get("ensure_metafields", False)
    metafields_config = source_config.get("metafields", [])
    write_back_config = source_config.get("write_back_defaults", {})
    
    tgt_system = target_config.get("system")
    tgt_object = target_config.get("object")
    ensure_props = target_config.get("ensure_properties", True)
    static_props = target_config.get("static_properties", {})
    target_properties = target_config.get("properties", [])
    upsert_config = target_config.get("upsert", {})
    
    unique_target_key = upsert_config.get("unique_property") if upsert_config.get("enabled") else None
    
    # Ensure Shopify metafields exist (non-blocking - sync continues even if creation fails)
    if ensure_mf and src_system == "shopify" and metafields_config:
        print(f"Ensuring Shopify metafields for {src_resource}...")
        ensure_shopify_metafields(src_resource, metafields_config)
        print("Note: If metafield creation failed, ensure they exist manually in Shopify Admin")
        # Small delay to allow metafield definitions to propagate
        time.sleep(1)
    
    # Ensure HubSpot properties
    if ensure_props:
        print(f"Ensuring HubSpot properties for {tgt_object}...")
        existing = {p.get("name") for p in list_hubspot_properties(tgt_object)}
        default_group = get_hubspot_default_group(tgt_object) or "contactinformation"
        for p in target_properties:
            name = p.get("name")
            if name in existing:
                continue
            label = p.get("label", name.replace("_", " ").title())
            group = p.get("groupName", default_group)
            ptype = p.get("type", "string")
            field_type = p.get("fieldType", "text")
            r = create_hubspot_property(tgt_object, name, label, group, ptype, field_type)
            if r.status_code not in (200, 201):
                print(f"Failed to create property {name}: {r.status_code}")
            else:
                print(f"✅ Created HubSpot property: {name}")
    
    # Fetch source data
    if src_system == "shopify":
        print(f"Fetching Shopify {src_resource}...")
        rows = fetch_all_shopify(src_resource)
        for row in rows:
            # Write back defaults FIRST (before reading metafields)
            if write_back_config.get("enabled"):
                write_back_defaults(src_resource, row["id"], write_back_config)
                # Small delay to ensure write completes
                time.sleep(0.2)
            # Then attach metafields (to get updated values including defaults)
            attach_metafields(src_resource, row)
    else:
        print(f"Skipping unsupported source: {src_system}")
        return
    
    print(f"Fetched {len(rows)} records")
    
    # Process each row
    for i, row in enumerate(rows, 1):
        print(f"\n--- [{i}/{len(rows)}] {src_resource} id={row.get('id')}")
        properties = map_properties(row, mappings_config)
        # Add static properties
        properties.update(static_props)
        
        payload = {"properties": properties}
        if os.getenv("LOG_JSON") == "1":
            print(json.dumps({"event": "payload", "target": tgt_object, "payload": payload}))
        else:
            print("Payload preview:", json.dumps(payload, indent=2))
        if os.getenv("DRY_RUN") == "1":
            print("[dry-run] Skipped sending to HubSpot")
            continue
        r = upsert_hubspot_object_by_key(tgt_object, properties, unique_target_key)
        print("HubSpot response:", r.status_code)
        if r.status_code not in (200, 201):
            print("  -> error:", r.text)
        time.sleep(0.1)


# ---------------- Main entrypoint ----------------
def select_mappings(mapping_name: str = None):
    """Select mappings by name, or return all if no name specified."""
    mappings = list_mappings()
    if mapping_name:
        return [m for m in mappings if m.get("name") == mapping_name]
    return mappings


def main():
    """Sync all resources defined in config.yaml, or a specific mapping if --mapping is provided."""
    parser = argparse.ArgumentParser(description="Sync Shopify data to HubSpot based on config.yaml")
    parser.add_argument("--mapping", help="Sync only a specific mapping by name (e.g., customers_to_contacts)")
    parser.add_argument("--dry-run", action="store_true", help="Run in dry-run mode (don't send data to HubSpot)")
    parser.add_argument("--log-json", action="store_true", help="Output logs in JSON format")
    args = parser.parse_args()

    # Toggle dry-run globally via env
    if args.dry_run:
        os.environ["DRY_RUN"] = "1"
    if args.log_json:
        os.environ["LOG_JSON"] = "1"

    # Get all mappings from config
    mappings = select_mappings(args.mapping)
    if not mappings:
        print("❌ No mappings found in config.yaml")
        return

    print(f"▶ Syncing {len(mappings)} mapping(s) from config.yaml...\n")

    # Run each mapping
    for mp in mappings:
        src = mp.get("source", {})
        tgt = mp.get("target", {})
        print(f"\n=== {mp.get('name')} | {src.get('system')}.{src.get('resource')} → {tgt.get('system')}.{tgt.get('object')} ===")
        run_mapping(mp)

    print("\n✅ Sync Completed")


if __name__ == "__main__":
    main()



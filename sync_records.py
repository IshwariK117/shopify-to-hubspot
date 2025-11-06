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
SHOPIFY_API_VERSION = CFG.get("shopify", {}).get("api_version", "2025-01")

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
    except Exception as e:
        print(f"⚠ failed to fetch {resource_type} metafields:", e)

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
def ensure_hubspot_properties_from_config(hs_object):
    desired = get_hubspot_properties(hs_object)
    default_group = get_hubspot_default_group(hs_object) or "contactinformation"
    existing = {p.get("name") for p in list_hubspot_properties(hs_object)}
    for name, meta in desired.items():
        if name in existing:
            continue
        label = name.replace("_", " ").title()
        ptype = meta.get("type", "string")
        field_type = meta.get("fieldType", "text")
        r = create_hubspot_property(hs_object, name, label, default_group, ptype, field_type)
        if r.status_code not in (200, 201):
            print("Failed to create property", name, r.status_code, r.text)


def ensure_hubspot_properties_for_mapping(hs_object, mapping):
    """Ensure all target properties referenced in the mapping's field_map exist in HubSpot.
    Uses mapping.target_group if present, otherwise the default group for the object.
    """
    field_map = mapping.get("field_map", {})
    targets = set(field_map.values())
    if not targets:
        return

    # System properties that already exist and shouldn't be created
    system_props = {"email", "firstname", "lastname", "phone", "dealname", "amount", "name", "createdate"}
    existing = {p.get("name") for p in list_hubspot_properties(hs_object)}

    group = mapping.get("target_group") or (get_hubspot_default_group(hs_object) or "contactinformation")
    for name in sorted(targets):
        if name in existing or name in system_props:
            continue
        label = name.replace("_", " ").title()
        r = create_hubspot_property(hs_object, name, label, group, "string", "text")
        if r.status_code in (200, 201):
            print("Created HubSpot property from mapping:", name)
        else:
            print("Failed to create mapped property", name, r.status_code, r.text)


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
    return upsert_hubspot_object(hs_object, properties)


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


def map_properties(shopify_obj, field_map):
    props = {}
    for s_field, h_field in field_map.items():
        props[h_field] = safe_get_by_path(shopify_obj, s_field)
    return props


def _is_valid_property_name(name: str) -> bool:
    return bool(name) and name.replace("_", "").isalnum() and name[0].isalpha() and name == name.lower()


def validate_mapping(mapping):
    problems = []
    # validate target property names
    for target in mapping.get("field_map", {}).values():
        if isinstance(target, str) and not _is_valid_property_name(target) and target not in {"email", "firstname", "lastname", "phone", "dealname", "amount", "name", "createdate"}:
            problems.append(f"Invalid HubSpot property name: {target}")
    # validate metafield source shapes
    for source in mapping.get("field_map", {}).keys():
        if source.startswith("metafields.") and len(source.split(".")) != 3:
            problems.append(f"Invalid metafield path (expected metafields.<ns>.<key>): {source}")
    return problems


def run_mapping(mapping):
    source = mapping.get("source", "")  # e.g., shopify.customers
    target = mapping.get("target", "")  # e.g., hubspot.contacts
    field_map = mapping.get("field_map", {})

    src_vendor, src_obj = source.split(".", 1)
    tgt_vendor, tgt_obj = target.split(".", 1)

    # Ensure HubSpot properties for target object using config
    # Validate mapping
    issues = validate_mapping(mapping)
    if issues:
        print("Config validation warnings:")
        for w in issues:
            print(" -", w)

    print(f"Ensuring HubSpot properties for target={tgt_obj}...")
    # 1) Ensure properties declared in config
    ensure_hubspot_properties_from_config(tgt_obj)
    # 2) Ensure any mapped target fields not in config (e.g., new metafields)
    ensure_hubspot_properties_for_mapping(tgt_obj, mapping)

    # Fetch source data by object type (extensible registry)
    if src_vendor == "shopify":
        print(f"Fetching Shopify {src_obj}...")
        rows = fetch_all_shopify(src_obj)
        for row in rows:
            attach_metafields(src_obj, row)
    else:
        print(f"Skipping unsupported source mapping: {source}")
        return

    print(f"Fetched {len(rows)} records from {source}")

    # Choose unique key for upsert (configurable)
    unique_target_key = mapping.get("upsert_key")
    if not unique_target_key:
        for tgt in mapping.get("field_map", {}).values():
            if isinstance(tgt, str) and tgt.endswith("_id"):
                unique_target_key = tgt
                break
        if tgt_obj == "contacts" and "email" in mapping.get("field_map", {}).values():
            unique_target_key = "email"
    for i, row in enumerate(rows, 1):
        print(f"\n--- [{i}/{len(rows)}] {src_obj} id={row.get('id')}")
        properties = map_properties(row, field_map)
        payload = {"properties": properties}
        if os.getenv("LOG_JSON") == "1":
            print(json.dumps({"event": "payload", "target": tgt_obj, "payload": payload}))
        else:
            print("Payload preview:", json.dumps(payload, indent=2))
        if os.getenv("DRY_RUN") == "1":
            print("[dry-run] Skipped sending to HubSpot")
            continue
        r = upsert_hubspot_object_by_key(tgt_obj, properties, unique_target_key)
        print("HubSpot response:", r.status_code)
        if r.status_code not in (200, 201):
            print("  -> error:", r.text)
        time.sleep(0.1)


# ---------------- Simple selectable entrypoints ----------------
# Choose what to sync: "customers" / "orders" / "products" / "all"
SYNC_OBJECT = "products"  # ← change this if running without CLI


def select_mappings(only: str = None, mapping_name: str = None):
    mappings = list_mappings()
    if mapping_name:
        return [m for m in mappings if m.get("name") == mapping_name]
    if only:
        return [m for m in mappings if (m.get("source") or "").endswith(only)]
    return mappings


def sync_contacts():
    for mp in select_mappings(only="customers"):
        print(f"\n=== {mp.get('name')} | {mp.get('source')} → {mp.get('target')} ===")
        run_mapping(mp)


def sync_orders():
    for mp in select_mappings(only="orders"):
        print(f"\n=== {mp.get('name')} | {mp.get('source')} → {mp.get('target')} ===")
        run_mapping(mp)


def sync_products():
    for mp in select_mappings(only="products"):
        print(f"\n=== {mp.get('name')} | {mp.get('source')} → {mp.get('target')} ===")
        run_mapping(mp)


def main():
    # Simple selector based on SYNC_OBJECT; optional CLI flags still supported
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--only", choices=["customers", "orders", "products"], help=argparse.SUPPRESS)
    parser.add_argument("--mapping", help=argparse.SUPPRESS)
    parser.add_argument("--dry-run", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--log-json", action="store_true", help=argparse.SUPPRESS)
    args, _ = parser.parse_known_args()

    # Toggle dry-run globally via env for simplicity in this version
    if args.dry_run:
        os.environ["DRY_RUN"] = "1"
    if args.log_json:
        os.environ["LOG_JSON"] = "1"

    if args.mapping or args.only:
        selected = select_mappings(args.only, args.mapping)
        if not selected:
            print("No mappings matched selection.")
            return
        for mp in selected:
            print(f"\n=== {mp.get('name')} | {mp.get('source')} → {mp.get('target')} ===")
            run_mapping(mp)
        return

    if SYNC_OBJECT == "customers":
        print("▶ Syncing CUSTOMERS...")
        sync_contacts()
    elif SYNC_OBJECT == "orders":
        print("▶ Syncing ORDERS...")
        sync_orders()
    elif SYNC_OBJECT == "products":
        print("▶ Syncing PRODUCTS...")
        sync_products()
    elif SYNC_OBJECT == "all":
        print("▶ Syncing ALL OBJECTS...")
        sync_contacts()
        sync_orders()
        sync_products()
    else:
        print(f"❌ Unknown sync target: {SYNC_OBJECT}")
        return

    print("✅ Sync Completed")


if __name__ == "__main__":
    main()



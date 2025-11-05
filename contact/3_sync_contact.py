import requests, yaml, json, os
from dotenv import load_dotenv

load_dotenv()

HUBSPOT_API_KEY = os.getenv("HUBSPOT_ACCESS_TOKEN")
SHOPIFY_STORE_URL = os.getenv("SHOPIFY_STORE_URL")
SHOPIFY_ACCESS_TOKEN = os.getenv("SHOPIFY_ACCESS_TOKEN")

HEADERS = {
    "Authorization": f"Bearer {HUBSPOT_API_KEY}",
    "Content-Type": "application/json"
}

print("\n========== 🛠️ Loading Config & Mappings ==========\n")

with open("config/list_object_properties.yaml") as f:
    config = yaml.safe_load(f)

with open("config/mapping.yaml") as f:
    mapping = yaml.safe_load(f)["shopify_customer_to_hubspot_contact"]["mapping"]

hubspot_properties = config["hubspot"]["fields"]

def build_property_object(name):
    return {
        "name": name,
        "label": name.replace("_", " ").title(),
        "description": f"Shopify synced field: {name}",
        "groupName": "contactinformation",
        "type": "string",
        "fieldType": "text"
    }

def hubspot_property_exists(name):
    url = f"https://api.hubapi.com/properties/v1/contacts/properties/named/{name}"
    r = requests.get(url, headers=HEADERS)
    return r.status_code == 200

def create_hubspot_property(prop):
    url = "https://api.hubapi.com/properties/v1/contacts/properties"
    r = requests.post(url, headers=HEADERS, json=prop)
    print(f"➕ Creating '{prop['name']}' → Status {r.status_code} | Response: {r.text}")

def add_to_left_panel(prop_name):
    url = "https://api.hubapi.com/crm/v3/properties/contacts/groups/contactinformation"
    requests.patch(url, headers=HEADERS, json={"properties": [prop_name]})

print("\n========== 🧱 Checking/Creating HubSpot Properties ==========\n")

for field in hubspot_properties.keys():
    if not hubspot_property_exists(field):
        print(f"⚙️ Property missing: {field} → creating...")
        create_hubspot_property(build_property_object(field))
        add_to_left_panel(field)
    else:
        print(f"✅ Exists: {field}")

def fetch_shopify_customers():
    url = f"https://{SHOPIFY_STORE_URL}/admin/api/2025-01/customers.json?limit=250"
    r = requests.get(url, headers={"X-Shopify-Access-Token": SHOPIFY_ACCESS_TOKEN})

    customers = r.json().get("customers", [])
    print(f"👥 Total Shopify customers fetched: {len(customers)}")

    return customers


def fetch_customer_metafields(customer_id):
    url = f"https://{SHOPIFY_STORE_URL}/admin/api/2025-01/customers/{customer_id}/metafields.json"
    r = requests.get(url, headers={"X-Shopify-Access-Token": SHOPIFY_ACCESS_TOKEN})
    
    metafields_dict = {}
    for mf in r.json().get("metafields", []):
        key = f"{mf['namespace']}.{mf['key']}" 
        metafields_dict[key] = mf["value"]
    return metafields_dict

def build_hubspot_payload(shopify_customer):
    metafields = fetch_customer_metafields(shopify_customer["id"])
    shopify_customer["metafields"] = {"custom": {}}

    for k, v in metafields.items():
        namespace, key = k.split(".")
        shopify_customer["metafields"].setdefault(namespace, {})
        shopify_customer["metafields"][namespace][key] = v

    properties = {}

    print("\n========== 🔍 Field Mapping Debug ==========\n")
    for s_field, h_field in mapping.items():
        value = shopify_customer
        path = s_field.split(".")
        
        for part in path:
            value = value.get(part) if isinstance(value, dict) else None

        print(f"Shopify: {s_field:30} → HubSpot: {h_field:20} | Value: {value}")
        properties[h_field] = value

    return {"properties": properties}

def debug_print_shopify_customer(customer):
    print("\n========== 🧾 RAW SHOPIFY CUSTOMER ==========\n")
    print(json.dumps(customer, indent=2))

    print("\n========== 🧬 Fetching Metafields ==========\n")
    metafields = fetch_customer_metafields(customer["id"])
    print(json.dumps(metafields, indent=2))

    if not metafields:
        print("\n⚠️ No metafields found — add in Shopify:\n namespace: custom | key: blood_group\n")
    else:
        print("\n✅ Metafields detected!\n")

def create_hubspot_contact(data):
    url = "https://api.hubapi.com/crm/v3/objects/contacts"
    r = requests.post(url, headers=HEADERS, json=data)
    print(f"\n📩 HubSpot Response {r.status_code}")
    print(r.text)

print("\n========== 🚀 Fetching All Shopify Customers ==========\n")
shopify_customers = fetch_shopify_customers()

for shopify_customer in shopify_customers:
    print(f"\n\n================ 👤 Processing Customer ID: {shopify_customer['id']} ================\n")

    debug_print_shopify_customer(shopify_customer)

    print("\n========== 🧠 Building HubSpot Payload ==========\n")
    hubspot_data = build_hubspot_payload(shopify_customer)
    print(json.dumps(hubspot_data, indent=2))

    print("\n========== 📬 Syncing to HubSpot ==========\n")
    create_hubspot_contact(hubspot_data)

print("\n✅ All customers synced!\n")

print("\n========== 🧠 Building HubSpot Payload ==========\n")
hubspot_data = build_hubspot_payload(shopify_customer)
print(json.dumps(hubspot_data, indent=2))

print("\n========== 📬 Syncing to HubSpot ==========\n")
create_hubspot_contact(hubspot_data)
print("\n✅ Done\n")

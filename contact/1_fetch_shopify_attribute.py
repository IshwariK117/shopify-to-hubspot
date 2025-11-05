import requests
import os
from dotenv import load_dotenv

load_dotenv()

SHOPIFY_STORE_URL = os.getenv("SHOPIFY_STORE_URL").rstrip('/')
SHOPIFY_ACCESS_TOKEN = os.getenv("SHOPIFY_ACCESS_TOKEN")


def get_shopify_customers():
    url = f"https://{SHOPIFY_STORE_URL}/admin/api/2025-01/customers.json"
    headers = {
        "X-Shopify-Access-Token": SHOPIFY_ACCESS_TOKEN,
        "Content-Type": "application/json"
    }

    response = requests.get(url, headers=headers)
    if response.status_code == 200:
        data = response.json()
        return data.get("customers", [])
    else:
        print(f"Error: {response.status_code} - {response.text}")
        return []

def print_attributes(data, prefix=""):
    if isinstance(data, dict):
        for key, value in data.items():
            print(f"{prefix}{key}")
            print_attributes(value, prefix + key + ".")
    elif isinstance(data, list) and len(data) > 0 and isinstance(data[0], dict):
        print(f"{prefix}[list_of_objects]")
        print_attributes(data[0], prefix)

customers = get_shopify_customers()

if customers:
    print("✅ Shopify Customer Attributes:\n")
    print_attributes(customers[0])
else:
    print("No customers found")

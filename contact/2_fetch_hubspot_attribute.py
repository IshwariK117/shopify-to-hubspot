import os, requests
from dotenv import load_dotenv
load_dotenv()

HUBSPOT_ACCESS_TOKEN = os.getenv("HUBSPOT_ACCESS_TOKEN")

def get_hubspot_contact_properties():
    url = "https://api.hubapi.com/crm/v3/properties/contacts"
    headers = {"Authorization": f"Bearer {HUBSPOT_ACCESS_TOKEN}"}

    response = requests.get(url, headers=headers)
    data = response.json()

    print("✅ HubSpot Contact Properties:\n")
    for prop in data.get("results", []):
        print(prop["name"])

get_hubspot_contact_properties()

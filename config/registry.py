import yaml
from pathlib import Path
from typing import Any, Dict, List, Optional

CONFIG_DIR = Path(__file__).parent
CONFIG_PATH = CONFIG_DIR / "config.yaml"


def _load_yaml(path: Path) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def load_config() -> Dict[str, Any]:
    """Load config from YAML file."""
    return _load_yaml(CONFIG_PATH)


def list_objects() -> List[Dict[str, Any]]:
    """Get all sync objects from config."""
    cfg = load_config()
    return cfg.get("objects", [])


def get_object_by_name(name: str) -> Dict[str, Any]:
    """Get object by name."""
    for obj in list_objects():
        if obj.get("name") == name:
            return obj
    return {}


def list_mappings() -> List[Dict[str, Any]]:
    """Get all mappings (objects)."""
    return list_objects()


def get_mapping(mapping_name: str) -> Dict[str, Any]:
    """Get mapping by name."""
    return get_object_by_name(mapping_name)


def get_hubspot_default_group(object_name: str) -> Optional[str]:
    """Get default property group for HubSpot object."""
    defaults = {
        "contacts": "contactinformation",
        "deals": "dealinformation",
        "products": "productinformation"
    }
    return defaults.get(object_name)


def get_hubspot_properties(object_name: str) -> Dict[str, Dict[str, str]]:
    """Get HubSpot properties from config for an object."""
    props = {}
    for obj in list_objects():
        if obj.get("target", {}).get("object") == object_name:
            for p in obj.get("target", {}).get("properties", []):
                props[p.get("name")] = {
                    "type": p.get("type", "string"),
                    "fieldType": p.get("fieldType", "text")
                }
            break
    return props

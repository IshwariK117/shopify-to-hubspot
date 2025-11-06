import yaml
from pathlib import Path
from typing import Any, Dict, List, Optional

CONFIG_DIR = Path(__file__).parent
CONFIG_PATH = CONFIG_DIR / "config.yaml"


def _load_yaml(path: Path) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def load_config() -> Dict[str, Any]:
    return _load_yaml(CONFIG_PATH)


# Generic getters
def get_shopify_object_definition(object_name: str) -> Dict[str, Any]:
    cfg = load_config()
    return cfg.get("shopify", {}).get("objects", {}).get(object_name, {})


def get_hubspot_object_definition(object_name: str) -> Dict[str, Any]:
    cfg = load_config()
    return cfg.get("hubspot", {}).get("objects", {}).get(object_name, {})


def get_hubspot_default_group(object_name: str) -> Optional[str]:
    cfg = load_config()
    return cfg.get("hubspot", {}).get("api", {}).get("default_groups", {}).get(object_name)


def list_mappings() -> List[Dict[str, Any]]:
    cfg = load_config()
    return cfg.get("mappings", [])


def get_mapping(mapping_name: str) -> Dict[str, Any]:
    for m in list_mappings():
        if m.get("name") == mapping_name:
            return m
    return {}


def get_field_map(mapping_name: str) -> Dict[str, str]:
    mapping = get_mapping(mapping_name)
    return mapping.get("field_map", {})


def get_upsert_keys(source_object_name: str) -> List[str]:
    src_def = get_shopify_object_definition(source_object_name)
    return src_def.get("upsert_keys", [])


def get_hubspot_properties(object_name: str) -> Dict[str, Dict[str, str]]:
    hs_def = get_hubspot_object_definition(object_name)
    return hs_def.get("properties", {})



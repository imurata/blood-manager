"""Read an optional local catalog. This module never accesses the network."""
import json
from pathlib import Path


def load(directory):
    path = Path(directory) / 'catalog.json'
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else None

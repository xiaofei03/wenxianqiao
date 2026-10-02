"""Common desktop defaults, Chinese copy and release identity; no user settings."""
import json
from pathlib import Path

CONTRACT_PATH = Path(__file__).with_name('product_contract.json')
CONTRACT = json.loads(CONTRACT_PATH.read_text(encoding='utf-8'))
if CONTRACT.get('schema_version') != 1:
    raise RuntimeError('unsupported_product_contract')
RELEASE = CONTRACT['release']
DEFAULTS = CONTRACT['defaults']
LABELS = CONTRACT['labels']
COLORS = CONTRACT['colors']
TOKENS = CONTRACT['design_tokens']
STATE_LABELS = CONTRACT['state_labels']
REASON_LABELS = CONTRACT['reason_labels']
STAGE_LABELS = CONTRACT['stage_labels']


def common_spec():
    """Specification only; NOT an observation of an installed application."""
    return {key: CONTRACT[key] for key in
            ('defaults', 'labels', 'design_tokens', 'minimum_client_size')}

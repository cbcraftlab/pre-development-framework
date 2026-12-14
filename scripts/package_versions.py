"""Current-format compatibility; the frozen 0.9 validator stays independent."""
from pathlib import Path

CURRENT_VERSION = (Path(__file__).resolve().parents[1] / 'VERSION').read_text(encoding='utf-8').strip()
PREVIOUS_VERSIONS = frozenset({'0.10.0-candidate.1', '0.10.0-candidate.2'})
SUPPORTED_CURRENT_VERSIONS = PREVIOUS_VERSIONS | {CURRENT_VERSION}

"""The demo vehicle must not look like a connected car (no sync errors)."""
import os


def test_seed_clears_connector_fields():
    src = open(os.path.join(os.path.dirname(__file__), '..', 'tools', 'seed_demo.py')).read()
    assert 'api_brand=None' in src and 'auto_sync=False' in src

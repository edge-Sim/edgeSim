"""Ephemeral device identities for the local simulation's lineage events."""
from base64 import b64encode
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from .store import canonical_json


class SourceIdentities:
    def __init__(self, device_ids):
        self.keys = {device: Ed25519PrivateKey.generate() for device in device_ids}

    def sign(self, event):
        key = self.keys[event["device_id"]]
        signature = key.sign(canonical_json(event).encode())
        return {**event, "source_signature": signature.hex()}

    def verify(self, event):
        key = self.keys[event["device_id"]].public_key()
        source = dict(event)
        signature = bytes.fromhex(source.pop("source_signature"))
        key.verify(signature, canonical_json(source).encode())
        return {"source": source, "algorithm": "Ed25519",
                "signature": b64encode(signature).decode(),
                "public_key": b64encode(key.public_bytes_raw()).decode()}

import unittest

from cryptography.exceptions import InvalidSignature
from demo.signatures import SourceIdentities


class SourceSignatureTest(unittest.TestCase):
    def test_signature_binds_source_and_contents(self):
        ids = SourceIdentities(["F-3", "R-5"])
        signed = ids.sign({"device_id":"F-3", "kind":"pipeline_run", "payload":{"value":480}})
        self.assertEqual(ids.verify(signed)["algorithm"], "Ed25519")
        for patch in ({"device_id":"R-5"}, {"payload":{"value":18}}):
            with self.assertRaises(InvalidSignature):
                ids.verify({**signed, **patch})

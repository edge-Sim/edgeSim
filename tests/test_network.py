from datetime import datetime, timedelta, timezone
import unittest

from demo.network import Network


START = datetime(2026, 12, 2, tzinfo=timezone.utc)


def event(device, site, when, serial):
    return {"device_id": device, "site": site, "valid_time": when.isoformat(),
            "id": f"{device}-{serial}"}


class NetworkTest(unittest.TestCase):
    def test_thirty_second_partition(self):
        remote = {f"R-{i}": "Remote" for i in range(1, 9)}
        net = Network({**remote, "F-3": "Factory"})
        net.partition("Remote")
        net.set_profile("Factory", "degraded")
        received = []
        generated = []
        for i in range(15):
            when = START + timedelta(seconds=i * 2)
            for device in remote:
                item = event(device, "Remote", when, i)
                generated.append(item)
                net.submit(item, when)
            net.submit(event("F-3", "Factory", when, i), when)
            net.flush(when, received.append)
            data = net.stats()["Remote"]
            self.assertEqual(data["generated"], len(generated))
            self.assertEqual(data["queued"], len(generated))
            self.assertEqual(data["delivered"], 0)
        self.assertGreater(len(received), 0)
        self.assertTrue(all(item["site"] == "Factory" for item in received))
        now = START + timedelta(seconds=30)
        self.assertEqual(net.heal("Remote", now, received.append), 120)
        self.assertEqual(net.heal("Remote", now, received.append), 0)
        self.assertEqual([item for item in received if item["site"] == "Remote"], generated)
        self.assertEqual(net.stats()["Remote"]["queued"], 0)

    def test_loss_and_retry_preserve_records(self):
        net = Network({"R-5": "Remote"})
        net.set_profile("Remote", "degraded")
        records = [event("R-5", "Remote", START, i) for i in range(100)]
        for record in records:
            net.submit(record, START)
        sink = []
        for i in range(100):
            net.flush(START + timedelta(seconds=i), sink.append)
            counts = net.stats()["Remote"]
            self.assertEqual(counts["generated"], counts["queued"] + counts["delivered"])
        self.assertGreater(counts["retries"], 0)
        self.assertEqual(sink, records)

    def test_overlapping_faults_and_sink_failure(self):
        net = Network({"R-1": "Remote", "R-5": "Remote"})
        for device in ("R-1", "R-5"):
            net.submit(event(device, "Remote", START, 0), START)
        net.partition("Remote")
        net.partition("R-1")
        net.kill("R-5")
        with self.assertRaises(ValueError):
            net.submit(event("R-5", "Remote", START, 1), START)
        received = []
        self.assertEqual(net.heal("Remote", START, received.append), 0)

        def offline(record):
            raise ConnectionError("sink temporarily offline")

        with self.assertRaises(ConnectionError):
            net.heal("R-1", START, offline)
        self.assertEqual(net.stats()["Remote"]["queued"], 2)
        net.heal("R-1", START, received.append)
        net.restore("R-5")
        net.flush(START + timedelta(seconds=2), received.append)
        self.assertEqual([r["device_id"] for r in received], ["R-1", "R-5"])

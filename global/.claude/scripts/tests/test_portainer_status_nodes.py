"""Invented Swarm data for portainer_status.py --nodes: counts, names and sizes only, GET only."""

from pathlib import Path
import re
import sys
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import portainer_status as ps  # noqa: E402

GIB = 2 ** 30

NODES = [
    {"ID": "n2", "Spec": {"Role": "worker", "Availability": "active"}, "Status": {"State": "ready"},
     "Description": {"Hostname": "worker-b", "Resources": {
         "NanoCPUs": 8_000_000_000, "MemoryBytes": 32 * GIB,
         "GenericResources": [{"NamedResourceSpec": {"Kind": "gpu", "Value": "GPU-1"}}]}}},
    {"ID": "n1", "Spec": {"Role": "manager", "Availability": "active"}, "Status": {"State": "ready"},
     "Description": {"Hostname": "mgr-a", "Resources": {"NanoCPUs": 4_000_000_000, "MemoryBytes": int(15.2 * GIB)}}},
]
TASKS = [
    {"ServiceID": "s1", "NodeID": "n1", "Status": {"State": "running"}},
    {"ServiceID": "s1", "NodeID": "n1", "Status": {"State": "failed"}},
    {"ServiceID": "s2", "NodeID": "n2", "Status": {"State": "running"}},
    {"ServiceID": "s2", "NodeID": "n2", "Status": {"State": "running"}},
]
SERVICES = [
    {"ID": "s1", "Spec": {"Name": "web", "TaskTemplate": {"ContainerSpec": {"Env": ["TOKEN=leak-me"]}}}},
    {"ID": "s2", "Spec": {"Name": "stack_localai", "TaskTemplate": {
        "ContainerSpec": {"Env": ["TOKEN=leak-me"]},
        "Resources": {"Limits": {"NanoCPUs": 2_000_000_000, "MemoryBytes": 4 * GIB},
                      "Reservations": {"MemoryBytes": 1 * GIB}}}}},
]


class NodeRows(unittest.TestCase):
    def test_sizes_roles_generic_and_running_counts(self):
        rows = ps.node_rows(NODES, TASKS)
        self.assertEqual([r["hostname"] for r in rows], ["mgr-a", "worker-b"])
        mgr, worker = rows
        self.assertEqual((mgr["role"], mgr["cpus"], mgr["mem_gib"], mgr["running_tasks"]), ("manager", 4.0, 15.2, 1))
        self.assertEqual((worker["cpus"], worker["mem_gib"], worker["generic"], worker["running_tasks"]),
                         (8.0, 32.0, ["gpu=GPU-1"], 2))

    def test_service_placement_reads_only_numbers(self):
        out = ps.service_placement(SERVICES, TASKS, NODES, re.compile("localai"))
        self.assertEqual(out, [("stack_localai", ["worker-b", "worker-b"],
                                "limit 2 CPU / 4.00 GiB, reserved none / 1.00 GiB")])
        self.assertNotIn("leak-me", repr(out))


class ShowNodes(unittest.TestCase):
    def run_show(self, match="."):
        args = mock.Mock(env="x", prefix="P", match=match)
        answers = {"/nodes": NODES, "/tasks": TASKS, "/services": SERVICES}
        methods = []

        def fake_call(method, url, token=None, body=None):
            methods.append(method)
            if method == "POST":
                return 200, {"jwt": "t"}
            return 200, answers[url[url.rindex("/"):]]

        env = {"URL": "https://p.example", "USER": "u", "PASSWORD": "pw", "ENDPOINT_ID": "1"}
        with mock.patch.object(ps, "read_env", return_value=env), mock.patch.object(ps, "call", fake_call), \
                mock.patch("builtins.print") as pr:
            rc = ps.show_nodes(args)
        text = "\n".join(str(c.args[0]) for c in pr.call_args_list)
        return rc, text, methods

    def test_prints_every_node_and_only_gets(self):
        rc, text, methods = self.run_show("localai")
        self.assertEqual(rc, 0)
        self.assertIn("2 nodes", text)
        self.assertIn("mgr-a  role manager", text)
        self.assertIn("generic gpu=GPU-1  running tasks 2", text)
        self.assertIn("service stack_localai  on worker-b,worker-b", text)
        self.assertEqual(methods, ["POST", "GET", "GET", "GET"])  # one auth POST, then GET only
        for secret in ("leak-me", "pw"):
            self.assertNotIn(secret, text)


if __name__ == "__main__":
    unittest.main()

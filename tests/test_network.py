"""Tests for lin_commander.models.network: the pure parts. Nothing is mounted."""

import os
import socket
import tempfile
import time
import unittest

from lin_commander.models import network as n

TAILSCALE_JSON = """
{
  "Self": { "HostName": "me", "Online": true, "TailscaleIPs": ["100.1.1.1"] },
  "Peer": {
    "nodekey:a": { "HostName": "zed-pc", "DNSName": "zed-pc.tail.ts.net.", "OS": "windows",
                   "Online": true, "TailscaleIPs": ["fd7a::1", "100.86.39.108"] },
    "nodekey:b": { "HostName": "asleep", "OS": "linux", "Online": false, "TailscaleIPs": ["100.2.2.2"] },
    "nodekey:c": { "HostName": "", "DNSName": "alpha.tail.ts.net.", "OS": "linux",
                   "Online": true, "TailscaleIPs": ["100.3.3.3"] }
  }
}
"""


class NetworkPathsAreTakenApart(unittest.TestCase):
    def test_paths(self):
        self.assertTrue(n.is_network_path("//pc/share/dir"))
        self.assertTrue(n.is_network_path(r"\\pc\share\dir"))
        self.assertTrue(n.is_network_path("smb://pc/share"))
        self.assertFalse(n.is_network_path("/home/x"))
        self.assertFalse(n.is_network_path(r"\\?\C:\dir"))
        self.assertFalse(n.is_network_path(r"\\.\pipe\x"))
        self.assertFalse(n.is_network_path("//"))
        self.assertFalse(n.is_network_path(None))

        self.assertEqual(n.server("//100.86.39.108/Projects/a"), "100.86.39.108")
        self.assertEqual(n.server("smb://bob@pc/share"), "pc")
        self.assertTrue(n.is_server_only("//pc") and n.is_server_only("//pc/"))
        self.assertFalse(n.is_server_only("//pc/share"))
        self.assertEqual(n.share_root("//pc/share/a/b"), "//pc/share")
        self.assertIsNone(n.share_root("//pc"))
        self.assertEqual(n.tidy("//pc/"), "//pc")
        self.assertEqual(n.tidy("//pc/share/"), "//pc/share/")
        self.assertTrue(n.is_drive_share("C$") and n.is_drive_share("d$"))
        for name in ("ADMIN$", "IPC$", "C", "1$"):
            self.assertFalse(n.is_drive_share(name), name)
        self.assertEqual(n.last_name("//pc/share/"), "share")
        self.assertEqual(n.last_name("//pc"), "pc")
        self.assertEqual(n.last_name("/home/x/"), "x")
        self.assertEqual(n.last_name("/"), "/")

    def test_parent(self):
        self.assertEqual(n.parent("//pc/share/a/b"), "//pc/share/a")
        self.assertEqual(n.parent("//pc/share"), "//pc")
        self.assertIsNone(n.parent("//pc"))
        self.assertEqual(n.parent("/a/b/"), "/a")
        self.assertEqual(n.parent("/a"), "/")
        self.assertIsNone(n.parent("/"))

    def test_normalize(self):
        self.assertEqual(n.normalize(r"\\pc\share\a"), "//pc/share/a")
        self.assertEqual(n.normalize("smb://pc/share/"), "//pc/share")
        self.assertEqual(n.normalize("smb://bob@pc/My%20Docs/x"), "//pc/My Docs/x")
        self.assertEqual(n.normalize("//pc/share/"), "//pc/share")
        self.assertEqual(n.normalize("/home/x"), "/home/x")
        self.assertEqual(
            n.normalize("/run/user/1000/gvfs/smb-share:server=pc,share=data/a/b"),
            "//pc/data/a/b")
        self.assertEqual(n.to_uri("//pc/My Docs"), "smb://pc/My%20Docs/")
        self.assertEqual(n.to_uri("//pc"), "smb://pc/")


class LocalPaths(unittest.TestCase):
    def test_round_trip_with_a_fake_base(self):
        base = "/run/user/4242/gvfs"
        local = n.to_local("//pc/data/a/b.txt", base=base)
        self.assertEqual(local, base + "/smb-share:server=pc,share=data/a/b.txt")
        self.assertEqual(n.from_local(local, base=base), "//pc/data/a/b.txt")
        self.assertEqual(n.from_local(n.to_local("//pc/data", base=base), base=base), "//pc/data")
        self.assertEqual(n.to_local("/home/x", base=base), "/home/x")
        self.assertEqual(n.to_local("//pc", base=base), "//pc")
        self.assertEqual(n.from_local("/home/x", base=base), "/home/x")
        self.assertEqual(n.from_local(local, base="/elsewhere/gvfs"), local)

    def test_existing_mount_with_user_is_found(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = os.path.join(tmp, "gvfs")
            mounted = os.path.join(base, "smb-share:domain=WG,server=pc,share=data,user=bob")
            os.makedirs(mounted)
            self.assertEqual(n.to_local("//PC/Data/x", base=base), os.path.join(mounted, "x"))
            self.assertEqual(n.from_local(os.path.join(mounted, "x"), base=base), "//pc/data/x")
            self.assertTrue(n.folder_exists(mounted))

    def test_gvfs_base(self):
        self.assertEqual(n.gvfs_base(uid=4242), "/run/user/4242/gvfs")


class TailscaleStatusIsRead(unittest.TestCase):
    def test_parse(self):
        computers = n.parse_tailscale_status(TAILSCALE_JSON)
        self.assertEqual([c.name for c in computers], ["alpha", "zed-pc"])
        zed = next(c for c in computers if c.name == "zed-pc")
        self.assertEqual(zed.root, "//100.86.39.108")
        self.assertEqual(zed.os, "windows")
        self.assertEqual(n.parse_tailscale_status("not json"), [])
        self.assertEqual(n.parse_tailscale_status("[]"), [])

    def test_missing_tailscale_gives_nothing(self):
        self.assertIsInstance(n.tailscale_computers(), list)


class AskingWithATimeLimit(unittest.TestCase):
    def test_closed_port_answers_false_quickly(self):
        # Port 445 on loopback is almost certainly closed here; check rather than assume.
        s = socket.socket()
        busy = s.connect_ex(("127.0.0.1", 445)) == 0
        s.close()
        if busy:
            self.skipTest("something listens on 127.0.0.1:445")
        t = time.monotonic()
        self.assertFalse(n.answers("127.0.0.1", timeout_ms=2500))
        self.assertLess(time.monotonic() - t, 1.0)

    def test_within(self):
        self.assertEqual(n.within(lambda: 5, 0), 5)
        t = time.monotonic()
        self.assertEqual(n.within(lambda: time.sleep(2) or 1, "late", timeout_ms=100), "late")
        self.assertLess(time.monotonic() - t, 1.0)
        self.assertEqual(n.within(lambda: 1 / 0, "failed"), "failed")


class Errors(unittest.TestCase):
    def test_needs_login(self):
        self.assertTrue(n.needs_login(n.LOGIN_NEEDED))
        self.assertTrue(n.needs_login(n.BAD_LOGIN))
        self.assertTrue(n.needs_login("Permission denied"))
        self.assertFalse(n.needs_login(n.describe("Connection refused")))
        self.assertFalse(n.needs_login(None))

    def test_describe(self):
        from gi.repository import Gio, GLib
        self.assertEqual(n.describe("Connection refused"), n.UNREACHABLE)
        err = GLib.Error.new_literal(Gio.io_error_quark(), "nope", int(Gio.IOErrorEnum.HOST_NOT_FOUND))
        self.assertEqual(n.describe(err), n.UNREACHABLE)
        denied = GLib.Error.new_literal(Gio.io_error_quark(), "x", int(Gio.IOErrorEnum.PERMISSION_DENIED))
        self.assertEqual(n.describe(denied), n.ACCESS_DENIED)
        self.assertTrue(n.needs_login(denied))
        self.assertEqual(n.describe("something odd"), "something odd")


if __name__ == "__main__":
    unittest.main()

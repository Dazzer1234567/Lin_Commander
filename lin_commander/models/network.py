"""Other computers' shared folders.

Ported from DAZ Commander's Services/NetworkPlaces.cs. On Windows a share is
``\\\\server\\share\\folder`` and the file APIs open it directly. On Linux the
shares are reached through GVfs: ``smb://server/share`` is mounted (as
``gio mount`` would) and then appears as an ordinary folder under
``$XDG_RUNTIME_DIR/gvfs/smb-share:server=<server>,share=<share>``.

The paths the user sees and types are ``//server/share/folder``; ``\\\\server\\share``
and ``smb://server/share`` are accepted too and :func:`normalize` turns them
(and a GVfs mount path) into that form. :func:`to_local` gives the GVfs path
to do the actual IO on, and :func:`from_local` goes back.

A computer on its own, ``//server``, is not a folder: the pane lists its
shares instead (:func:`list_shares`), and that list is the parent of each
share, so ``..`` climbs from the top of a share back to it.

Nothing here touches GTK. Everything that can wait on the network blocks, so
callers run it off the main thread or through :func:`within`; :func:`mount`
is safe to call from the main thread too.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import threading
from dataclasses import dataclass
from typing import Callable, TypeVar
from urllib.parse import quote, unquote

T = TypeVar("T")

SMB_PORT = 445
MOUNT_TIMEOUT_S = 20.0

LOGIN_NEEDED = "A login is needed."
BAD_LOGIN = "The user name or password is not right."
ACCESS_DENIED = "Access is denied."
UNREACHABLE = "The computer cannot be reached. It may be off or asleep, or not sharing files."
NO_SUCH_SHARE = "That computer has no share by that name."
NO_NETWORK = "The network is not there."
NO_GVFS = ("This system cannot open other computers' shared folders: "
           "GVfs and its SMB support (gvfs-backends) are not installed.")
TIMED_OUT = "The computer took too long to answer."


@dataclass(frozen=True)
class NetworkComputer:
    """A computer on the Tailscale network, as the drive list offers it."""

    name: str
    address: str
    os: str = ""

    @property
    def root(self) -> str:
        """The computer itself as a path, ``//100.86.39.108``: its list of shares."""
        return "//" + self.address


# ================= Paths =================


def _body(path: str | None) -> str | None:
    """What follows the network prefix (``//``, ``\\\\``, ``smb://``), or None."""
    if not path or not isinstance(path, str):
        return None
    p = path.strip()
    if p[:6].lower() == "smb://":
        return p[6:]
    if len(p) > 2 and p[0] in "/\\" and p[1] in "/\\" and p[2] not in "?.":
        return p[2:]
    return None


def _segments(path: str) -> list[str]:
    body = _body(path) or ""
    return [s for s in re.split(r"[\\/]+", body) if s]


def is_network_path(path: str | None) -> bool:
    """A path on another computer: ``//server/...`` (or a typed ``\\\\`` / ``smb://``
    form). Not the Windows ``\\\\?\\`` and ``\\\\.\\`` device forms."""
    body = _body(path)
    if body is None:
        return False
    segs = _segments(path)  # type: ignore[arg-type]
    return bool(segs) and bool(segs[0].strip())


def server(path: str | None) -> str | None:
    """The computer a network path is on, or None if it is not one."""
    if not is_network_path(path):
        return None
    name = _segments(path)[0]  # type: ignore[arg-type]
    if path.strip()[:6].lower() == "smb://":  # type: ignore[union-attr]
        name = unquote(name.rsplit("@", 1)[-1])     # smb://user@server/
    return name


_server_of = server


def is_server_only(path: str | None) -> bool:
    """Just a computer, ``//server``, with no share after it."""
    return is_network_path(path) and len(_segments(path)) == 1  # type: ignore[arg-type]


def share_root(path: str | None) -> str | None:
    """The share a network path is in, ``//server/share``, or None."""
    if not is_network_path(path):
        return None
    segs = _segments(path)  # type: ignore[arg-type]
    return None if len(segs) < 2 else f"//{server(path)}/{segs[1]}"


def tidy(path: str) -> str:
    """A computer stays ``//server`` without a trailing separator. Anything
    else is left as it is."""
    return "//" + server(path) if is_server_only(path) else path  # type: ignore[operator]


def parent(path: str) -> str | None:
    """The folder above. The top of a share has its computer's list of shares
    above it. None for a computer, and for ``/``."""
    if not is_network_path(path):
        p = path.rstrip("/")
        if not p:
            return None
        up = os.path.dirname(p)
        return up or None

    segs = _segments(path)
    srv = server(path)
    if len(segs) == 1:
        return None
    return "//" + "/".join([srv] + segs[1:-1])  # type: ignore[list-item]


def last_name(path: str) -> str:
    """The last part of a path: a folder's name, a share's name, or a computer's."""
    if is_network_path(path):
        segs = _segments(path)
        return server(path) if len(segs) == 1 else segs[-1]  # type: ignore[return-value]
    p = path.rstrip("/")
    return os.path.basename(p) if p else "/"


def is_drive_share(name: str) -> bool:
    """A whole drive, as Windows shares it to administrators: a letter and a ``$``."""
    return len(name) == 2 and name[0].isascii() and name[0].isalpha() and name[1] == "$"


# ================= Local GVfs paths =================


def gvfs_base(uid: int | None = None) -> str:
    """Where GVfs puts its FUSE mounts: ``$XDG_RUNTIME_DIR/gvfs``, else
    ``/run/user/<uid>/gvfs``."""
    if uid is None:
        runtime = os.environ.get("XDG_RUNTIME_DIR")
        if runtime:
            return os.path.join(runtime, "gvfs")
        uid = os.getuid()
    return f"/run/user/{uid}/gvfs"


_GVFS_SMB = re.compile(r"^(?P<base>.*/gvfs)/smb-share:(?P<spec>[^/]+)(?P<rest>/.*)?$")


def _parse_spec(spec: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in spec.split(","):
        key, sep, value = part.partition("=")
        if sep:
            out[key] = unquote(value)
    return out


def from_local(path: str, base: str | None = None) -> str:
    """A GVfs mount path back to ``//server/share/...``; anything else unchanged."""
    if not path:
        return path
    m = _GVFS_SMB.match(path)
    if not m:
        return path
    if base is not None and m.group("base") != base.rstrip("/"):
        return path
    spec = _parse_spec(m.group("spec"))
    if "server" not in spec or "share" not in spec:
        return path
    rest = (m.group("rest") or "").rstrip("/")
    return f"//{spec['server']}/{spec['share']}{rest}"


def normalize(path: str) -> str:
    """``\\\\server\\share``, ``smb://[user@]server/share/`` and GVfs mount paths
    become ``//server/share``. Other paths are returned unchanged."""
    if not path:
        return path
    p = path.strip()
    local = from_local(p)
    if local != p:
        return local
    if not is_network_path(p):
        return path
    segs = _segments(p)
    srv = server(p)
    if p[:6].lower() == "smb://":
        segs = [unquote(s) for s in segs]
    return "//" + "/".join([srv] + segs[1:])  # type: ignore[list-item]


def to_uri(path: str) -> str:
    """``//server/share/x`` as ``smb://server/share/x``, escaped for GIO."""
    p = normalize(path)
    segs = _segments(p)
    if not segs:
        return p
    uri = "smb://" + "/".join(quote(s, safe="") for s in segs)
    return uri + "/" if len(segs) <= 2 else uri


def _mount_dir(srv: str, share: str, base: str) -> str:
    return os.path.join(base, f"smb-share:server={srv},share={share}")


def computed_local(path: str, base: str | None = None) -> str:
    """Where GVfs would put ``//server/share/x``, worked out rather than asked.
    An existing mount whose server and share match case-blind is preferred,
    as is one made with a user name (``...,user=name``)."""
    p = normalize(path)
    segs = _segments(p)
    if len(segs) < 2:
        return path
    base = base or gvfs_base()
    srv, share, rest = segs[0], segs[1], segs[2:]
    folder = _mount_dir(srv, share, base)
    if not os.path.isdir(folder):
        try:
            for entry in os.listdir(base):
                if not entry.startswith("smb-share:"):
                    continue
                spec = _parse_spec(entry[len("smb-share:"):])
                if (spec.get("server", "").lower() == srv.lower()
                        and spec.get("share", "").lower() == share.lower()):
                    folder = os.path.join(base, entry)
                    break
        except OSError:
            pass
    return os.path.join(folder, *rest) if rest else folder


def to_local(path: str, base: str | None = None) -> str:
    """The local path to do IO on for ``//server/share/x``: asks GIO where it
    is mounted, falling back to :func:`computed_local`. Non-network paths, and a
    computer on its own (not a folder), come back unchanged. With ``base``
    given GIO is not asked (for tests, and for a known mount location)."""
    if not is_network_path(path) or is_server_only(path):
        return path
    if base is None:
        try:
            Gio, _GLib = _gio()
            local = Gio.File.new_for_uri(to_uri(path)).get_path()
            if local:
                return local
        except Exception:
            pass
    return computed_local(path, base)


# ================= Asking with a time limit =================


def answers(server: str, timeout_ms: int = 2500) -> bool:
    """Whether a computer answers on the file-sharing port. Quick to say no."""
    try:
        with socket.create_connection((server, SMB_PORT), timeout=timeout_ms / 1000):
            return True
    except (OSError, ValueError):
        return False        # refused, timed out, or a name that does not resolve


def within(fn: Callable[[], T], otherwise: T, timeout_ms: int = 8000) -> T:
    """``fn()``, or ``otherwise`` if it takes too long or fails. The question
    carries on in a daemon thread and its answer is dropped."""
    box: list = []

    def run() -> None:
        try:
            box.append(fn())
        except Exception:
            pass

    worker = threading.Thread(target=run, daemon=True, name="lc-network-within")
    worker.start()
    worker.join(timeout_ms / 1000)
    return box[0] if box else otherwise


def folder_exists(path: str, timeout_ms: int = 6000) -> bool:
    """Whether a folder is there, giving up after a while on another computer."""
    if not is_network_path(path):
        return os.path.isdir(path)
    if is_server_only(path):
        return False
    return within(lambda: os.path.isdir(to_local(path)), False, timeout_ms)


# ================= Tailscale =================

_TAILSCALE_EXES = ("/usr/bin/tailscale", "/usr/sbin/tailscale")


def tailscale_computers(timeout_ms: int = 3000) -> list[NetworkComputer]:
    """The other computers Tailscale says are online. Empty when Tailscale is
    not installed or not running."""
    candidates = []
    found = shutil.which("tailscale")
    if found:
        candidates.append(found)
    candidates += [e for e in _TAILSCALE_EXES if e not in candidates]

    for exe in candidates:
        if not os.path.isfile(exe) or not os.access(exe, os.X_OK):
            continue
        try:
            run = subprocess.run([exe, "status", "--json"], capture_output=True,
                                 text=True, timeout=timeout_ms / 1000)
        except subprocess.TimeoutExpired:
            return []
        except OSError:
            continue
        return parse_tailscale_status(run.stdout)
    return []


def parse_tailscale_status(json_text: str) -> list[NetworkComputer]:
    """Reads ``tailscale status --json``. Only peers that are online and have an
    IPv4 address are kept; this computer is not a peer of itself."""
    found: list[NetworkComputer] = []
    try:
        doc = json.loads(json_text)
    except (ValueError, TypeError):
        return found
    peers = doc.get("Peer") if isinstance(doc, dict) else None
    if not isinstance(peers, dict):
        return found

    def text(peer: dict, key: str) -> str:
        value = peer.get(key)
        return value if isinstance(value, str) else ""

    for peer in peers.values():
        if not isinstance(peer, dict) or peer.get("Online") is not True:
            continue
        ips = peer.get("TailscaleIPs")
        address = None
        if isinstance(ips, list):
            address = next((i for i in ips if isinstance(i, str) and "." in i), None)
        if address is None:
            continue
        name = text(peer, "HostName")
        if not name.strip():
            name = text(peer, "DNSName").split(".")[0]
        if not name.strip():
            name = address
        found.append(NetworkComputer(name, address, text(peer, "OS")))

    return sorted(found, key=lambda c: c.name.upper())


# ================= GIO =================


def _gio():
    import gi
    gi.require_version("Gio", "2.0")
    from gi.repository import Gio, GLib
    return Gio, GLib


def _in_own_context(start: Callable[[Callable[[object], None], object], None],
                    timeout_s: float) -> tuple[bool, object]:
    """Runs asynchronous GIO work on a worker thread with its own main context
    and loop, and blocks the caller until it is done.

    ``start(done, cancellable)`` is called in that context and must end by
    calling ``done(result)``. Because the work never touches the caller's main
    context, this is safe from the GTK main thread. Returns (finished, result);
    on a timeout the work is cancelled and (False, None) returned.
    """
    Gio, GLib = _gio()
    event = threading.Event()
    box: list = []
    cancellable = Gio.Cancellable()
    holder: dict = {}

    def worker() -> None:
        ctx = GLib.MainContext.new()
        ctx.push_thread_default()
        loop = GLib.MainLoop.new(ctx, False)
        holder["ctx"], holder["loop"] = ctx, loop

        def done(result: object) -> None:
            if not box:
                box.append(result)
            loop.quit()

        def kick() -> bool:
            try:
                start(done, cancellable)
            except Exception as exc:      # noqa: BLE001 - reported, not raised
                done(exc)
            return False

        source = GLib.idle_source_new()
        source.set_callback(kick)
        source.attach(ctx)
        try:
            loop.run()
        finally:
            ctx.pop_thread_default()
            event.set()

    threading.Thread(target=worker, daemon=True, name="lc-gio-mount").start()
    if not event.wait(timeout_s):
        cancellable.cancel()
        return False, None
    return (True, box[0]) if box else (False, None)


def mount(uri_or_path: str, user: str | None = None, domain: str | None = None,
          password: str | None = None, remember: bool = False) -> str | None:
    """Mounts a share (or a computer's share list, ``//server``) through GVfs.

    With a user name the credentials are given when GVfs asks; with none the
    mount is tried anonymously where the server allows it and otherwise given
    up, returning :data:`LOGIN_NEEDED` so the caller can ask for a login.
    ``remember`` has the GNOME keyring keep the password.

    None on success (being mounted already counts), else a readable message.
    """
    try:
        Gio, GLib = _gio()
    except (ImportError, ValueError):
        return NO_GVFS

    uri = uri_or_path if uri_or_path.lower().startswith("smb://") and "\\" not in uri_or_path \
        else to_uri(uri_or_path)
    keep: list = []
    asked = {"count": 0, "had_credentials": user is not None, "gave_up": False}

    def start(done, cancellable) -> None:
        op = Gio.MountOperation()

        def on_ask_password(op, message, default_user, default_domain, flags):
            asked["count"] += 1
            if asked["count"] > 1:
                # The first answer was turned down: ours to report, not to retry.
                asked["gave_up"] = True
                op.reply(Gio.MountOperationResult.ABORTED)
                return
            if user is not None:
                op.set_anonymous(False)
                op.set_username(user)
                if domain is not None:
                    op.set_domain(domain)
                elif default_domain:
                    op.set_domain(default_domain)
                op.set_password(password or "")
                op.set_password_save(Gio.PasswordSave.PERMANENTLY if remember
                                     else Gio.PasswordSave.NEVER)
                op.reply(Gio.MountOperationResult.HANDLED)
            elif flags & Gio.AskPasswordFlags.ANONYMOUS_SUPPORTED:
                op.set_anonymous(True)
                op.set_password_save(Gio.PasswordSave.NEVER)
                op.reply(Gio.MountOperationResult.HANDLED)
            else:
                asked["gave_up"] = True
                op.reply(Gio.MountOperationResult.ABORTED)

        def on_ask_question(op, message, choices):
            op.reply(Gio.MountOperationResult.ABORTED)

        op.connect("ask-password", on_ask_password)
        op.connect("ask-question", on_ask_question)
        gfile = Gio.File.new_for_uri(uri)

        def finished(source, result, _data=None):
            try:
                source.mount_enclosing_volume_finish(result)
                done(None)
            except GLib.Error as exc:
                done(exc)

        keep.append(op)     # alive until the callback has run
        gfile.mount_enclosing_volume(Gio.MountMountFlags.NONE, op, cancellable, finished, None)

    ok, result = _in_own_context(start, MOUNT_TIMEOUT_S)
    if not ok:
        return TIMED_OUT
    if result is None:
        return None
    if isinstance(result, GLib.Error):
        if result.matches(Gio.io_error_quark(), Gio.IOErrorEnum.ALREADY_MOUNTED):
            return None
        if asked["gave_up"]:
            return BAD_LOGIN if asked["had_credentials"] else LOGIN_NEEDED
        return describe(result)
    return str(result)


def list_shares(server: str) -> tuple[list[str], str | None]:
    """The folders a computer shares, by name, and its whole drives (``C$``).
    Other hidden shares (``ADMIN$``, ``IPC$``, ``print$``) are left out; they
    can still be typed. Returns (names, None) or ([], error message)."""
    try:
        Gio, GLib = _gio()
    except (ImportError, ValueError):
        return [], NO_GVFS

    srv = (_server_of(server) or "") if is_network_path(server) else server
    error = mount("smb://" + quote(srv, safe="") + "/")
    if error:
        return [], error

    shares: list[str] = []
    try:
        root = Gio.File.new_for_uri("smb://" + quote(srv, safe="") + "/")
        children = root.enumerate_children("standard::name,standard::display-name,standard::type",
                                           Gio.FileQueryInfoFlags.NONE, None)
        try:
            while True:
                info = children.next_file(None)
                if info is None:
                    break
                name = info.get_display_name() or info.get_name()
                if not name:
                    continue
                if name.endswith("$") and not is_drive_share(name):
                    continue
                shares.append(name)
        finally:
            children.close(None)
    except GLib.Error as exc:
        return [], describe(exc)
    return sorted(shares, key=str.upper), None


# ================= Errors =================

_LOGIN_WORDS = ("permission denied", "access denied", "access is denied", "password",
                "login", "logon", "log in", "authenticat", "user name")


def needs_login(error) -> bool:
    """Whether an error is one a login could get past: a message (as
    :func:`mount` returns), a GIO error code, or a GLib.Error."""
    if error is None:
        return False
    if isinstance(error, int):
        try:
            Gio, _ = _gio()
            return error in (int(Gio.IOErrorEnum.PERMISSION_DENIED),
                             int(Gio.IOErrorEnum.FAILED_HANDLED))
        except (ImportError, ValueError):
            return False
    message = getattr(error, "message", None) or str(error)
    if hasattr(error, "code") and hasattr(error, "domain"):
        try:
            Gio, _ = _gio()
            if error.matches(Gio.io_error_quark(), Gio.IOErrorEnum.PERMISSION_DENIED):
                return True
        except Exception:
            pass
    low = message.lower()
    return any(word in low for word in _LOGIN_WORDS)


def describe(error) -> str:
    """A sentence for an error met while going to another computer."""
    if error is None:
        return ""
    if isinstance(error, str):
        low = error.lower()
        if error in (LOGIN_NEEDED, BAD_LOGIN, ACCESS_DENIED, UNREACHABLE, NO_SUCH_SHARE,
                     NO_NETWORK, NO_GVFS, TIMED_OUT):
            return error
        if "permission denied" in low or "access denied" in low:
            return ACCESS_DENIED
        if any(w in low for w in ("connection refused", "no route", "host is down",
                                  "unreachable", "not resolve", "name or service",
                                  "failed to connect", "timed out")):
            return UNREACHABLE
        return error

    try:
        Gio, _ = _gio()
    except (ImportError, ValueError):
        return str(error)

    code = error if isinstance(error, int) else None
    if code is None and hasattr(error, "matches"):
        if not error.matches(Gio.io_error_quark(), error.code):
            return describe(getattr(error, "message", str(error)))
        code = error.code
    if code is None:
        return str(error)

    E = Gio.IOErrorEnum
    table = {
        int(E.PERMISSION_DENIED): ACCESS_DENIED,
        int(E.FAILED_HANDLED): LOGIN_NEEDED,
        int(E.HOST_NOT_FOUND): UNREACHABLE,
        int(E.HOST_UNREACHABLE): UNREACHABLE,
        int(E.CONNECTION_REFUSED): UNREACHABLE,
        int(E.TIMED_OUT): UNREACHABLE,
        int(E.NETWORK_UNREACHABLE): NO_NETWORK,
        int(E.NOT_FOUND): NO_SUCH_SHARE,
        int(E.NOT_SUPPORTED): NO_GVFS,
        int(E.CANCELLED): TIMED_OUT,
    }
    if int(code) in table:
        return table[int(code)]
    return describe(getattr(error, "message", "") or f"Error {code}.")


__all__ = [
    "NetworkComputer", "is_network_path", "server", "is_server_only", "share_root",
    "tidy", "parent", "last_name", "normalize", "to_uri", "to_local", "from_local",
    "computed_local", "gvfs_base", "answers", "within", "folder_exists",
    "tailscale_computers", "parse_tailscale_status", "list_shares", "is_drive_share",
    "mount", "needs_login", "describe", "LOGIN_NEEDED", "BAD_LOGIN",
]

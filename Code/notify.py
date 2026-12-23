"""Windows notifications (toasts), clickable while the app runs.

Toasts are a WinRT API. The handful of calls they take are made straight
through ctypes, so the app needs no WinRT package. The interface IDs and the
method numbers below come from Windows' own metadata (Windows.UI.winmd,
Windows.Data.winmd); 0-5 are IUnknown and IInspectable, an interface's own
methods start at 6.

A toast belongs to an app ID; the installer's Start menu shortcut gives ours
its name and icon. When the app's notifications are turned off in Windows, or a
toast can't be delivered, show() ends in a "failed" event and the caller can
use show_card() instead.

All WinRT work happens on one thread of our own: it keeps COM alive for the
click handlers, and a slow notification service can't freeze the chip. Clicks
arrive on yet another thread, so nothing here touches Tk: the chip's loop
collects the events with poll().
"""

import ctypes
import queue
import threading
import time
import tkinter as tk
import uuid
from collections import deque
from ctypes import POINTER, WINFUNCTYPE, byref, c_int, c_int64, c_uint32, c_void_p, c_wchar_p
from xml.sax.saxutils import escape

HRESULT = ctypes.HRESULT                   # as a return type it raises OSError on failure
S_OK, E_NOINTERFACE = 0, 0x80004002 - (1 << 32)
SOUND = "ms-winsoundevent:Notification.Reminder"
REPLACE_S = 30                             # a toast older than this makes room for a new one


class GUID(ctypes.Structure):
    _fields_ = [("data", ctypes.c_ubyte * 16)]

    def __init__(self, text):
        super().__init__((ctypes.c_ubyte * 16)(*uuid.UUID(text).bytes_le))


IID_XML_DOCUMENT = GUID("f7f3a506-1e87-42d6-bcfb-b8c809fa5494")
IID_XML_DOCUMENT_IO = GUID("6cd0e74e-ee65-4489-9ebf-ca43e87ba637")
IID_TOAST_MANAGER = GUID("50ac103f-d235-4598-bbef-98fe4d1a3ad4")      # ...Statics
IID_TOAST_FACTORY = GUID("04124b20-82c6-4229-b109-fd9ed4662b53")
# what our event handlers answer to: IUnknown, IAgileObject (callable from any
# thread) and TypedEventHandler<ToastNotification, ...> for the Activated event
# (... = Object) and the Failed event (... = ToastFailedEventArgs)
HANDLER_IIDS = {uuid.UUID(t).bytes_le for t in (
    "00000000-0000-0000-c000-000000000046", "94ea2b94-e9cc-49e0-c0ff-ee64ca8f5b90",
    "ab54de2d-97d9-5528-b6ad-105afe156530", "95e3e803-c969-5e3a-9753-ea2ad22a9a33")}


def _method(obj, index, *types):
    """Method `index` of a COM object, ready to call without the object itself."""
    table = ctypes.cast(obj, POINTER(POINTER(c_void_p)))[0]
    fn = WINFUNCTYPE(HRESULT, c_void_p, *types)(table[index])
    return lambda *args: fn(obj, *args)


def _query(obj, iid):
    out = c_void_p()
    _method(obj, 0, POINTER(GUID), POINTER(c_void_p))(byref(iid), byref(out))
    return out


class _Handler:
    """A COM object whose Invoke() runs a Python function: an event handler."""

    _QUERY = WINFUNCTYPE(ctypes.c_long, c_void_p, POINTER(ctypes.c_ubyte * 16), POINTER(c_void_p))
    _COUNT = WINFUNCTYPE(ctypes.c_ulong, c_void_p)
    _INVOKE = WINFUNCTYPE(ctypes.c_long, c_void_p, c_void_p, c_void_p)

    def __init__(self, on_event):
        # Windows only borrows this object. Toasts keeps it for as long as its
        # toast can be clicked, so there is nothing to count.
        def query(this, iid, out):
            known = bytes(iid.contents) in HANDLER_IIDS
            out[0] = this if known else None
            return S_OK if known else E_NOINTERFACE

        def invoke(_this, _sender, _args):
            on_event()
            return S_OK

        one = self._COUNT(lambda _this: 1)
        self._methods = (self._QUERY(query), one, one, self._INVOKE(invoke))
        self._table = (c_void_p * 4)(*(ctypes.cast(m, c_void_p) for m in self._methods))
        self._object = c_void_p(ctypes.addressof(self._table))
        self.pointer = ctypes.addressof(self._object)


class Toasts:
    """Shows toasts for one app ID. Never raises: what happened comes from poll()."""

    def __init__(self, app_id):
        self.app_id = app_id
        self._jobs, self._events = queue.SimpleQueue(), queue.SimpleQueue()
        self._thread = None
        # Toasts with their event handlers, for as long as they can be clicked:
        # Windows keeps an app's last 20 in the notification centre.
        self._kept = deque(maxlen=30)

    def show(self, title, lines, tag=None, sound=True):
        """Queue a toast: a title and up to two lines of text."""
        text = "".join(f"<text>{escape(t)}</text>" for t in (title, *lines))
        audio = f'<audio src="{SOUND}"/>' if sound else '<audio silent="true"/>'
        self._jobs.put((f'<toast duration="long"><visual><binding template="ToastGeneric">{text}'
                        f"</binding></visual>{audio}</toast>", tag))
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="toasts", daemon=True)
            self._thread.start()

    def poll(self):
        """The next (what, tag): "shown", "clicked" or "failed"; None if nothing happened."""
        try:
            return self._events.get_nowait()
        except queue.Empty:
            return None

    # on the toast thread --------------------------------------------------------
    def _run(self):
        ready = False
        while True:
            xml, tag = self._jobs.get()
            try:
                if not ready:
                    self._start()
                    ready = True
                self._show(xml, tag)
                self._events.put(("shown", tag))
            except Exception:
                self._events.put(("failed", tag))

    def _start(self):
        dll = self._dll = ctypes.WinDLL("combase")
        for name, *types in (("RoInitialize", c_int),
                             ("WindowsCreateString", c_wchar_p, c_uint32, POINTER(c_void_p)),
                             ("RoActivateInstance", c_void_p, POINTER(c_void_p)),
                             ("RoGetActivationFactory", c_void_p, POINTER(GUID), POINTER(c_void_p))):
            fn = getattr(dll, name)
            fn.argtypes, fn.restype = types, HRESULT
        dll.WindowsDeleteString.argtypes = (c_void_p,)
        dll.RoInitialize(1)                # multithreaded: handlers may run on any thread
        manager = self._factory("Windows.UI.Notifications.ToastNotificationManager", IID_TOAST_MANAGER)
        self._make = self._factory("Windows.UI.Notifications.ToastNotification", IID_TOAST_FACTORY)
        self._notifier = c_void_p()
        self._with_text(self.app_id, lambda s: _method(manager, 7, c_void_p, POINTER(c_void_p))(
            s, byref(self._notifier)))

    def _with_text(self, text, use):
        """Call use() with a temporary WinRT string."""
        s = c_void_p()
        self._dll.WindowsCreateString(text, len(text.encode("utf-16-le")) // 2, byref(s))
        try:
            return use(s)
        finally:
            self._dll.WindowsDeleteString(s)

    def _factory(self, name, iid):
        out = c_void_p()
        self._with_text(name, lambda s: self._dll.RoGetActivationFactory(s, byref(iid), byref(out)))
        return out

    def _show(self, xml, tag):
        setting = c_int(0)                 # 0 = enabled
        try:
            _method(self._notifier, 8, POINTER(c_int))(byref(setting))
        except OSError:
            pass                           # not known before an app ID's first toast
        if setting.value != 0:
            raise OSError("notifications are turned off")
        doc = c_void_p()
        self._with_text("Windows.Data.Xml.Dom.XmlDocument",
                        lambda s: self._dll.RoActivateInstance(s, byref(doc)))
        self._with_text(xml, _method(_query(doc, IID_XML_DOCUMENT_IO), 6, c_void_p))
        toast, token = c_void_p(), c_int64()
        _method(self._make, 6, c_void_p, POINTER(c_void_p))(_query(doc, IID_XML_DOCUMENT), byref(toast))
        handlers = []
        for index, what in ((11, "clicked"), (13, "failed")):      # add_Activated, add_Failed
            handlers.append(_Handler(lambda w=what: self._events.put((w, tag))))
            _method(toast, index, c_void_p, POINTER(c_int64))(handlers[-1].pointer, byref(token))
        # While nobody is at the PC, Windows leaves a toast up and queues the next
        # one behind it. Take the old one down, so the news is what is on screen.
        if self._kept and time.monotonic() - self._kept[-1][2] > REPLACE_S:
            try:
                _method(self._notifier, 7, c_void_p)(self._kept[-1][0])
            except OSError:
                pass                       # it was gone already
        self._kept.append((toast, handlers, time.monotonic()))
        _method(self._notifier, 6, c_void_p)(toast)


# Our own card -----------------------------------------------------------------------
def show_card(root, anchor, scale, palette, title, lines, accent, on_click, ms=25000):
    """The same message as a card above the chip, for when Windows won't show a
    toast. A click on it calls on_click. Returns the window."""
    from updater import place_above
    hx = lambda c: "#%02x%02x%02x" % tuple(c)
    s, bg = scale, hx(palette["bg"])
    win = tk.Toplevel(root)
    win.overrideredirect(True)
    win.attributes("-topmost", True)
    win.configure(bg=bg)
    tk.Frame(win, bg=hx(accent), width=round(4 * s)).pack(side="left", fill="y")
    body = tk.Frame(win, bg=bg, padx=round(14 * s), pady=round(11 * s))
    body.pack(side="left", fill="both")
    head = tk.Frame(body, bg=bg)
    head.pack(fill="x")
    tk.Label(head, text=title, bg=bg, fg=hx(palette["fg"]),
             font=("Segoe UI Semibold", 11)).pack(side="left")
    close = tk.Label(head, text="\u2715", bg=bg, fg=hx(palette["dim"]), font=("Segoe UI", 9))
    close.pack(side="right", padx=(round(14 * s), 0))
    for k, line in enumerate(lines):
        tk.Label(body, text=line, bg=bg, fg=hx(palette["dim" if k else "fg"]), font=("Segoe UI", 9),
                 justify="left", wraplength=round(340 * s)).pack(anchor="w", pady=(round(3 * s), 0))

    def click(e):
        win.destroy()
        if e.widget is not close:
            on_click()

    win.bind("<Button-1>", click)          # also runs for clicks on anything inside
    for w in (win, body, head, *body.winfo_children(), *head.winfo_children()):
        w.configure(cursor="hand2")
    place_above(win, anchor(), s, palette["border"])
    win.after(ms, win.destroy)
    return win

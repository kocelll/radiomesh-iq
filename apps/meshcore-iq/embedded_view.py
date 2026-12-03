"""A frame that stands in for a Toplevel, so a module window can live inside the main window.

hf_scan_ui.Window and aviation_ui.Window were written for their own Toplevel (self.w). In the
one-window layout they get a Host instead: window-manager calls are ignored or passed to the
real top-level window, and keyboard shortcuts bound on the host work while the view is shown.
"""
import re
import tkinter as tk
from tkinter import ttk

KEY_EVENT = re.compile(r'^<(?:(?:Control|Alt|Shift|Mod1|Command)-)*(?:Key(?:Press|Release)?(?:-.+)?|F\d{1,2}|Escape|Return|'
                       r'Left|Right|Up|Down|Prior|Next|Home|End|Delete|space|Tab|[A-Za-z0-9])>$')


class Host(ttk.Frame):
    def __init__(self, parent, **kw):
        super().__init__(parent, **kw)
        self.on_close = None
        self.on_fullscreen = None   # callback(bool): the main window hides its own bars
        self.caption = ''

    # Window-manager calls of a Toplevel.
    def title(self, text=None):
        if text is None:
            return self.caption
        self.caption = str(text)
        return ''

    wm_title = title

    def protocol(self, name=None, func=None):
        if name == 'WM_DELETE_WINDOW' and func is not None:
            self.on_close = func
        return ''

    wm_protocol = protocol

    def attributes(self, *args):
        if len(args) == 2 and args[0] == '-fullscreen' and self.on_fullscreen is not None:
            self.on_fullscreen(bool(args[1]))
        return self.winfo_toplevel().attributes(*args)

    wm_attributes = attributes

    def geometry(self, *args):
        return ''

    def minsize(self, *args):
        return ''

    def resizable(self, *args):
        return ''

    def deiconify(self):
        self.winfo_toplevel().deiconify()

    def iconify(self):
        self.winfo_toplevel().iconify()

    def withdraw(self):
        return ''

    def report_callback_exception(self, *args):
        return self.winfo_toplevel().report_callback_exception(*args)

    def bind(self, sequence=None, func=None, add=None):
        """Keyboard shortcuts go to the top-level window and act only while this view is shown."""
        if sequence and func and KEY_EVENT.match(sequence):
            def handler(event, func=func):
                try:
                    if not self.winfo_exists() or not self.winfo_viewable():
                        return None
                except tk.TclError:
                    return None
                return func(event)
            return self.winfo_toplevel().bind(sequence, handler, add='+')
        return super().bind(sequence, func, add)

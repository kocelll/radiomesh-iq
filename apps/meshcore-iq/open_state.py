"""Highlight what is open or switched on (UX53-r36).

Every ttk.Button that unfolds something already says so in its text: ▾ =
closed, ▴ = open ("Opcje ▾" / "Opcje ▴"), or switches between a pair of
texts ("Pełna mapa" / "Wyjdź · Esc").  install() hooks ttk.Button once, so
every such button — existing and future — is drawn in the accent style while
its panel is open or its mode is on, and goes back to its normal style when
closed.  No module has to remember to do it.
"""
import tkinter as tk
from tkinter import ttk

ACTIVE = {'': 'Accent.TButton', 'TButton': 'Accent.TButton', 'MapBar.TButton': 'MapBarActive.TButton'}
# Texts shown while a mode is ON (the button offers to leave it).
ON_TEXTS = ('Przywróć · Esc', 'Wyjdź · Esc', 'Wznów', 'Zwiń widmo', 'Ukryj opis')
_installed = False


def state(text):
    """True = open / on, False = closed / off, None = not a toggle."""
    text = str(text or '').strip()
    if text.endswith('▴'):
        return True
    if text.endswith('▾'):
        return False
    if text in ON_TEXTS:
        return True
    return None


def _text(button):
    try:
        variable = str(button.cget('textvariable'))
        if variable:
            return button.getvar(variable)
        return button.cget('text')
    except tk.TclError:
        return ''


def apply(button):
    if getattr(button, '_rm_open_busy', False):
        return
    opened = state(_text(button))
    base = getattr(button, '_rm_open_base', None)
    if base is None:
        return
    active = ACTIVE.get(base)
    if active is None:
        return
    if opened is None:
        # Not a toggle (any more): only undo our own highlight, never a style the module chose.
        if not getattr(button, '_rm_open_lit', False):
            return
        wanted = base
    else:
        wanted = active if opened else base
    button._rm_open_lit = wanted == active
    try:
        if str(button.cget('style')) != wanted:
            button._rm_open_busy = True
            try:
                _configure(button, style=wanted)
            finally:
                button._rm_open_busy = False
    except tk.TclError:
        pass


def _watch_variable(button):
    try:
        name = str(button.cget('textvariable'))
    except tk.TclError:
        return
    if not name or getattr(button, '_rm_open_var', None) == name:
        return
    variable = tk.StringVar(button, name=name)
    variable.trace_add('write', lambda *_: apply(button) if button.winfo_exists() else None)
    button._rm_open_var = name
    button._rm_open_variable = variable      # keep the wrapper alive


_init = ttk.Button.__init__
_configure = ttk.Button.configure


def _new_init(self, master=None, **kw):
    _init(self, master, **kw)
    self._rm_open_base = str(kw.get('style') or '')
    _watch_variable(self)
    apply(self)


def _new_configure(self, cnf=None, **kw):
    result = _configure(self, cnf, **kw)
    keys = set(kw)
    if isinstance(cnf, dict):
        keys |= set(cnf)
    if not keys or getattr(self, '_rm_open_busy', False):
        return result
    if 'style' in keys:
        style = kw.get('style', (cnf or {}).get('style') if isinstance(cnf, dict) else None)
        if str(style or '') not in ACTIVE.values():
            self._rm_open_base = str(style or '')     # the module chose a new normal style
    if 'textvariable' in keys:
        _watch_variable(self)
    if keys & {'text', 'textvariable', 'style'}:
        apply(self)
    return result


def install():
    global _installed
    if _installed:
        return
    _installed = True
    ttk.Button.__init__ = _new_init
    ttk.Button.configure = _new_configure
    ttk.Button.config = _new_configure

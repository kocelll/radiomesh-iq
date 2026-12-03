"""Visible Bias-Tee switch for the top bar of each module window.

The same variable as the checkbox inside "Odbiornik" settings, so both stay in step.
Switching it on asks once for confirmation: the tuner then puts DC on the antenna socket.
"""
import tkinter as tk
from tkinter import ttk, messagebox

WARNING = ('Bias-Tee podaje napięcie (ok. 4,5 V) na gniazdo antenowe odbiornika.\n\n'
           'Włączaj tylko z anteną aktywną lub przedwzmacniaczem zasilanym po kablu. '
           'Zwykła antena albo zwarcie w kablu może uszkodzić sprzęt.\n\n'
           'Zasilanie włącza się przy Start odbioru. Włączyć Bias-Tee?')


def bias_toggle(parent, variable, *, busy=lambda: False, status=None, ask=None):
    check = ttk.Checkbutton(parent, text='Bias-Tee', variable=variable)

    def changed():
        confirm = ask or messagebox.askyesno
        if variable.get() and not confirm('Bias-Tee', WARNING, parent=parent.winfo_toplevel()):
            variable.set(False)
            return
        if status is not None:
            if busy():
                status('Bias-Tee zmieni się po Stop → Start odbioru.')
            else:
                status('Bias-Tee włączy się przy Start odbioru.' if variable.get() else 'Bias-Tee wyłączony.')

    check.configure(command=changed)
    return check

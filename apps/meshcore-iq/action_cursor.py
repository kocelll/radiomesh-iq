"""Show a hand over actions while respecting text, resize and map tools."""

from tkinter import TclError, ttk


def set_hand(widget, active):
    cursor = str(widget.cget('cursor'))
    if active and cursor in ('', 'arrow'):
        widget.configure(cursor='hand2')
    elif not active and cursor == 'hand2':
        widget.configure(cursor='')


def bind_canvas(canvas, hit):
    def motion(event):
        if not event.state & 0x100:  # Button 1 held: let the drag handler own the cursor.
            set_hand(canvas, bool(hit(event)))

    canvas.bind('<Enter>', motion, add='+')
    canvas.bind('<Motion>', motion, add='+')
    canvas.bind('<Leave>', lambda event: set_hand(canvas, False), add='+')


def install(root):
    def active(event):
        widget = event.widget
        if isinstance(widget, str):
            return  # Some native Tk popdowns have no Python widget wrapper.
        if isinstance(widget, ttk.Widget):
            if widget.instate(('disabled',)):
                set_hand(widget, False)
                return
        elif widget.cget('state') == 'disabled':
            set_hand(widget, False)
            return

        x, y = event.x, event.y
        clickable = True
        if isinstance(widget, ttk.Notebook):
            try:
                clickable = widget.tab(f'@{x},{y}', 'state') == 'normal'
            except TclError:
                clickable = False
        elif isinstance(widget, ttk.Treeview):
            region = widget.identify_region(x, y)
            clickable = region in ('tree', 'cell') and bool(widget.identify_row(y))
            if region == 'heading':
                column = widget.identify_column(x)
                clickable = bool(column and widget.heading(column, 'command'))
        elif isinstance(widget, (ttk.Combobox, ttk.Spinbox)):
            clickable = widget.instate(('readonly',)) or 'arrow' in widget.identify(x, y)
        elif widget.winfo_class() == 'Listbox':
            bounds = widget.bbox(widget.nearest(y))
            clickable = bool(bounds and bounds[1] <= y < bounds[1] + bounds[3])
        set_hand(widget, clickable)

    def leave(event):
        if not isinstance(event.widget, str):
            set_hand(event.widget, False)

    for widget_class in ('TButton', 'TCheckbutton', 'TRadiobutton', 'TMenubutton',
                         'Button', 'Checkbutton', 'Radiobutton', 'Menubutton',
                         'TCombobox', 'TSpinbox', 'TScale', 'Scale', 'TNotebook',
                         'Treeview', 'Listbox'):
        root.bind_class(widget_class, '<Enter>', active, add='+')
        root.bind_class(widget_class, '<Motion>', active, add='+')
        root.bind_class(widget_class, '<Leave>', leave, add='+')

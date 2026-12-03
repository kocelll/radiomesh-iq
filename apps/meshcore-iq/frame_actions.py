"""Explicit actions for a selected received frame."""
import tkinter as tk
from tkinter import ttk

class Actions(ttk.Frame):
    def __init__(self,parent,tree,records,on_route,on_map):
        super().__init__(parent)
        self.tree=tree;self.records=records;self.on_route=on_route;self.on_map=on_map
        self.route=ttk.Button(self,text='Trasa pakietu',command=lambda:self.run(self.on_route),state='disabled');self.route.pack(side='left')
        self.map=ttk.Button(self,text='Wyświetl na mapie',command=lambda:self.run(self.on_map),state='disabled');self.map.pack(side='left',padx=6)
        self.info=tk.StringVar(value='Zaznacz ramkę w tabeli.');ttk.Label(self,textvariable=self.info).pack(side='left',padx=8)
        self.menu=tk.Menu(tree,tearoff=False)
        self.menu.add_command(label='Trasa pakietu',command=lambda:self.run(self.on_route))
        self.menu.add_command(label='Wyświetl na mapie',command=lambda:self.run(self.on_map))
        tree.bind('<<TreeviewSelect>>',lambda e:self.refresh(),add='+')
        tree.bind('<Button-3>',self.popup)
    def selected(self):
        selection=self.tree.selection()
        return self.records.get(selection[0]) if selection else None
    def refresh(self):
        record=self.selected();state='normal' if record else 'disabled'
        self.route.configure(state=state);self.map.configure(state=state)
        self.info.set(f"Wybrana ramka: {record.get('capture','—')}" if record else 'Zaznacz ramkę w tabeli.')
    def run(self,callback):
        record=self.selected()
        if record:callback(record)
    def popup(self,event):
        row=self.tree.identify_row(event.y)
        if row not in self.records:return
        self.tree.selection_set(row);self.tree.focus(row);self.refresh()
        try:self.menu.tk_popup(event.x_root,event.y_root)
        finally:self.menu.grab_release()

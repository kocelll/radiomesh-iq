"""Shared scanner-style workspace for existing receive-only module windows.

Keep widgets and their bindings alive: Tk's pack -in supports a descendant
of the widget's parent, so docking never recreates receiver controls.
"""
import tkinter as tk
from tkinter import ttk
from scanner_layout import Drawer


def compact(widget):
    """Stack form rows within the narrow drawer, including hidden sections."""
    children=widget.winfo_children()
    for child in children:
        if isinstance(child,ttk.Label):child.configure(wraplength=380)
        if isinstance(child,ttk.Combobox):child.configure(width=25)
        compact(child)
    packed=widget.pack_slaves()
    if any(c.pack_info().get('side') in ('left','right') for c in packed):
        for child in packed:
            child.pack_configure(side='top',fill='x',expand=False,padx=2,pady=3)
    gridded=widget.grid_slaves()
    if gridded:
        ordered=sorted(gridded,key=lambda c:(int(c.grid_info()['row']),int(c.grid_info()['column'])))
        for i,child in enumerate(ordered):
            child.grid_configure(row=i,column=0,columnspan=1,sticky='ew',padx=2,pady=2)
        for col in range(widget.grid_size()[0]):widget.columnconfigure(col,weight=0)
        widget.columnconfigure(0,weight=1)


class Dock:
    def __init__(self,parent,keep,receiver,tools,frequency=None,mode=None,source=None,*,readout_host=None,compact_readout=False):
        self.parent=parent;self.receiver=receiver;self.tools=list(tools)
        self.sections=[receiver,*self.tools];self.timer=None;self.readout_bar=None;self.traces=[]
        receiver._dock_owner=self
        children=list(parent.pack_slaves())
        self.body=ttk.Frame(parent);self.body.pack(fill='both',expand=True)
        self.drawer=Drawer(self.body)
        self.workspace=ttk.Frame(self.body);self.workspace.pack(side='left',fill='both',expand=True)
        self.drawer.workspace=self.workspace
        for child in children:
            if child in keep:continue
            packed=child.pack_info();packed.pop('in',None)
            child.pack_forget()
            if child in self.sections:
                child._dock_target=self.drawer.content;child._dock_refresh=self.refresh
                child.pack(in_=self.drawer.content,fill='x',pady=6)
            else:child.pack(in_=self.workspace,**packed)
            # pack -in changes the geometry container, not the stacking parent.
            # Original siblings must be raised above the newly created body.
            child.lift()
        for section in self.sections:
            section._dock_target=self.drawer.content;section._dock_refresh=self.refresh
            section.lift()
            compact(section)
            section.bind('<Map>',self.schedule,add='+');section.bind('<Unmap>',self.schedule,add='+')
            self.bind_scroll(section)
        # The docked sections stay children of `parent`, so the drawer canvas
        # does not clip them: scrolled up they were drawn over the header.
        # Keep the fixed top bars above them in the stacking order.
        for widget in keep:
            try:widget.lift()
            except tk.TclError:pass
        if frequency is not None:
            self.readout=tk.StringVar(parent)
            if readout_host is not None:
                bar=readout_host
                dial=tk.StringVar(parent)
                caption=tk.StringVar(parent)
                ttk.Label(bar,textvariable=dial,style='MainDial.TLabel',font=('Consolas',20,'bold')).pack(anchor='w')
                ttk.Label(bar,textvariable=caption,style='MainMuted.TLabel',wraplength=260).pack(anchor='w')
            else:
                bar=ttk.Frame(self.workspace,padding=(4,2) if compact_readout else (8,8))
                self.readout_bar=bar
                bar.pack(fill='x',before=self.workspace.pack_slaves()[0])
                ttk.Label(bar,textvariable=self.readout,style='Readout.TLabel',font=('Consolas',16,'bold')).pack(anchor='w')
                if source is not None and not compact_readout:ttk.Label(bar,textvariable=source).pack(anchor='w')
            def update(*args):
                try:freq=f'{float(frequency.get())/1e6:.6f} MHz'
                except ValueError:freq='Ustaw częstotliwość'
                if source is not None and source.get().startswith('Sieć'):freq='Dane sieciowe'
                self.readout.set(freq+(' · '+mode.get() if mode is not None else ''))
                if readout_host is not None:
                    dial.set(freq)
                    caption.set(' · '.join(variable.get() for variable in (mode,source) if variable is not None))
            for variable in (frequency,mode,source):
                if variable is not None:self.traces.append((variable,variable.trace_add('write',update)))
            update()
        parent.bind('<Destroy>',self.destroy,add='+')
        self.refresh()

    def destroy(self,event):
        if event.widget is not self.parent:return
        for variable,trace in self.traces:variable.trace_remove('write',trace)
        self.traces.clear()
        if self.timer is not None:
            self.parent.after_cancel(self.timer);self.timer=None
        for section in self.sections:
            for attr in ('_dock_owner','_dock_target','_dock_refresh'):
                if hasattr(section,attr):delattr(section,attr)

    def set_full(self,value):
        if self.readout_bar is None:return
        self.readout_bar.pack_forget()
        if not value:self.readout_bar.pack(fill='x',before=self.workspace.pack_slaves()[0])

    def bind_scroll(self,widget):
        def scroll(event):
            if self.drawer.canvas.winfo_height()<self.drawer.content.winfo_reqheight():
                self.drawer.canvas.yview_scroll(-1 if event.delta>0 else 1,'units')
            return 'break'
        # Spinboxes / combos keep their value while the surrounding panel scrolls.
        widget.bind('<MouseWheel>',scroll)
        widget.bind('<Button-4>',lambda e:self.drawer.canvas.yview_scroll(-1,'units'))
        widget.bind('<Button-5>',lambda e:self.drawer.canvas.yview_scroll(1,'units'))
        for child in widget.winfo_children():self.bind_scroll(child)

    def schedule(self,event=None):
        if self.timer is None:self.timer=self.parent.after_idle(self.refresh)

    def refresh(self):
        self.timer=None
        if not self.parent.winfo_exists():return
        visible=any(s.winfo_manager()=='pack' for s in self.sections)
        if visible and not self.drawer.frame.winfo_manager():
            self.drawer.frame.pack(side='right',fill='y',before=self.workspace)
        elif not visible:self.drawer.frame.pack_forget()

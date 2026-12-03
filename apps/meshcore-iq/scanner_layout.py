"""Scanner-only side drawer; no changes to receiver ownership or DSP."""
import tkinter as tk
from tkinter import ttk


class Drawer:
    def __init__(self,parent):
        self.frame=ttk.Frame(parent,width=430,padding=(10,0,0,0))
        self.frame.pack_propagate(False)
        self.canvas=tk.Canvas(self.frame,width=418,highlightthickness=0,bg='#eef4f5')
        scroll=ttk.Scrollbar(self.frame,orient='vertical',command=self.canvas.yview)
        scroll.pack(side='right',fill='y');self.canvas.pack(side='left',fill='both',expand=True)
        self.canvas.configure(yscrollcommand=scroll.set)
        self.content=ttk.Frame(self.canvas)
        self.item=self.canvas.create_window((0,0),window=self.content,anchor='nw')
        self.content.bind('<Configure>',lambda e:self.canvas.configure(scrollregion=self.canvas.bbox('all')))
        self.canvas.bind('<Configure>',lambda e:self.canvas.itemconfigure(self.item,width=e.width))
        self.canvas.bind('<MouseWheel>',lambda e:self.canvas.yview_scroll(-int(e.delta/120),'units'))


class Panels:
    def __init__(self,toolbar,drawer,receiver,tools,restore,*,receiver_open=True):
        self.drawer=drawer;self.receiver=receiver;self.tools=tools;self.restore=restore
        self.receiver_open=receiver_open;self.tools_open=False;self.full=False
        self.receiver_button=ttk.Button(toolbar,text='Odbiornik ▾',command=lambda:self.toggle('receiver'))
        self.receiver_button.pack(side='left',padx=3)
        self.tools_button=ttk.Button(toolbar,text='Narzędzia ▾',command=lambda:self.toggle('tools'))
        self.tools_button.pack(side='left',padx=3);self.sync()

    def toggle(self,kind):
        if self.full:self.restore();setattr(self,kind+'_open',True)
        else:setattr(self,kind+'_open',not getattr(self,kind+'_open'))
        self.sync()

    def set_full(self,value):self.full=bool(value);self.sync()

    def sync(self):
        self.drawer.frame.pack_forget()
        if not self.full and (self.receiver_open or self.tools_open):self.drawer.frame.pack(side='right',fill='y',before=self.drawer.workspace)
        for kind in ('receiver','tools'):
            widget=getattr(self,kind);widget.pack_forget();opened=getattr(self,kind+'_open') and not self.full
            if opened:widget.pack(fill='x',pady=(0,10))
            getattr(self,kind+'_button').configure(text=('Odbiornik' if kind=='receiver' else 'Narzędzia')+(' ▴' if opened else ' ▾'))

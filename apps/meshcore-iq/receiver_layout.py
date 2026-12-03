"""Shared receiver/tools drawers, preserving their state across full views."""
from tkinter import ttk


def cancel_callbacks(window):
    """Cancel timers owned by this window's widgets, leaving other modules alive."""
    commands={}
    def collect(widget):
        commands.update((command,widget) for command in (getattr(widget,'_tclCommands',None) or ()))
        for child in widget.winfo_children():collect(child)
    collect(window)
    for timer in window.tk.call('after','info'):
        script=window.tk.call('after','info',timer)[0]
        owner=commands.get(str(script).split()[0])
        if owner is not None:owner.after_cancel(timer)


class Panels:
    def __init__(self,toolbar,receiver,tools,before,restore,*,receiver_open=True):
        self.receiver=receiver;self.tools=tools;self.before=before;self.restore=restore
        self.receiver_open=receiver_open;self.tools_open=False;self.full=False
        self.receiver_button=ttk.Button(toolbar,text='Odbiornik ▴',command=lambda:self.toggle('receiver'))
        self.receiver_button.pack(side='left',padx=4)
        self.tools_button=ttk.Button(toolbar,text='Narzędzia ▾',command=lambda:self.toggle('tools'))
        self.tools_button.pack(side='left',padx=4)
        self.sync()

    def toggle(self,kind):
        if self.full:
            self.restore()
            setattr(self,kind+'_open',True)
        else:setattr(self,kind+'_open',not getattr(self,kind+'_open'))
        self.sync()

    def set_full(self,value):
        self.full=bool(value)
        dock=getattr(self.receiver,'_dock_owner',None)
        if dock:dock.set_full(value)
        self.sync()

    def sync(self):
        for kind in ('receiver','tools'):
            widget=getattr(self,kind);widget.pack_forget()
            opened=getattr(self,kind+'_open')
            if opened and not self.full:
                target=getattr(widget,'_dock_target',None)
                if target is not None:widget.pack(in_=target,fill='x',pady=6)
                else:widget.pack(fill='x',before=self.before,pady=4)
            getattr(self,kind+'_button').configure(text=('Odbiornik' if kind=='receiver' else 'Narzędzia')+(' ▴' if opened and not self.full else ' ▾'))
        refresh=getattr(self.receiver,'_dock_refresh',None)
        if refresh:refresh()

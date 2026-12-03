"""Per-module parameter reset, without deleting captures, keys or profiles."""
from tkinter import ttk,TclError
class Defaults:
    def __init__(self,parent,preferences,busy,changed=lambda:None,scope=None,status=None):
        self.preferences=preferences;self.busy=busy;self.changed=changed;self.scope=scope;self.status=status;self.timer=None
        first=next((w for w in parent.winfo_children() if w.winfo_manager()=='pack'),None)
        self.button=ttk.Button(parent,text='Ustawienia domyślne',command=self.reset)
        self.button.pack(fill='x',pady=5,**({'before':first} if first is not None else {}))
        self.button.bind('<Destroy>',self.close,add='+');self.tick()
    def reset(self):
        if self.busy():return False
        self.preferences.reset_values();self.changed()
        if self.scope:self.scope.controls.reset()
        if self.scope and hasattr(self.scope,'frequency_bar'):
            self.scope.frequency_bar.step.set('100 Hz');self.scope.frequency_bar.sync()
        self.preferences.save(self.preferences.saved.get('extra',{}))
        if self.status:self.status.set('Przywrócono parametry domyślne. Dane, klucze i historia pozostały; odbiór uruchom przyciskiem Start.')
        return True
    def tick(self):
        self.button.configure(state='disabled' if self.busy() else 'normal')
        self.timer=self.button.after(200,self.tick)
    def close(self,event=None):
        if self.timer is not None:
            try:self.button.after_cancel(self.timer)
            except TclError:pass
            self.timer=None

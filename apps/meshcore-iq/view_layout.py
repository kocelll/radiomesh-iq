"""Reversible packed-widget visibility without recreating receiver controls."""
from tkinter import ttk


def fit_window(window, width, height, min_width=1, min_height=1):
    """Size the initial window to leave room for its frame and the taskbar."""
    available_width = window.winfo_screenwidth()
    available_height = window.winfo_screenheight() - 48
    if window.tk.call('tk', 'windowingsystem') == 'win32':
        import ctypes
        from ctypes.wintypes import RECT

        area = RECT()
        if ctypes.windll.user32.SystemParametersInfoW(0x30, 0, ctypes.byref(area), 0):
            available_width = min(available_width, area.right - area.left)
            available_height = area.bottom - area.top
    available_width = max(1, available_width - 20)
    available_height = max(1, available_height - 55)
    window.minsize(min(min_width, available_width), min(min_height, available_height))
    window.geometry(f'{min(width, available_width)}x{min(height, available_height)}')


def wrap_toolbar(frame):
    """Wrap a static group of controls when its container becomes narrow."""
    controls = frame.pack_slaves()
    for control in controls:
        control.pack_forget()

    def arrange(_event):
        available = frame.winfo_width()
        x = y = 3
        row_height = 0
        for control in controls:
            width, height = control.winfo_reqwidth(), control.winfo_reqheight()
            if x > 3 and x + width + 3 > available:
                y += row_height + 4
                x, row_height = 3, 0
            control.place(x=x,y=y)
            x += width + 6
            row_height = max(row_height,height)
        height = y + row_height + 3
        if int(frame.cget('height')) != height:
            frame.configure(height=height)

    frame.configure(height=max(control.winfo_reqheight() for control in controls)+6)
    frame.bind('<Configure>', arrange, add='+')
    for control in controls:
        control.bind('<Configure>', arrange, add='+')


class FullView:
    """Keep only the selected workspace and one small, explicit control bar."""
    def __init__(self,container,target,actions,*,window=None,restore=None):
        self.container=container;self.target=target;self.saved=[];self.active=False
        self.padding=container.cget('padding')
        self.bar=ttk.Frame(container,padding=(2,2))
        self.buttons={}
        for label,command in actions:
            button=ttk.Button(self.bar,text=label,command=command,style='Start.TButton' if label.startswith('Start') else 'TButton')
            button.pack(side='left',padx=2)
            self.buttons[label]=button
        self.plot_paused=False
        if window is not None:
            self.pause_button=ttk.Button(self.bar,text='Pauza widma',command=self.toggle_plot)
            self.pause_button.pack(side='left',padx=2)
            def minimize():
                restore()
                window.after_idle(window.iconify)
            ttk.Button(self.bar,text='Minimalizuj',command=minimize).pack(side='left',padx=2)

    def toggle_plot(self):
        self.plot_paused=not self.plot_paused
        self.pause_button.configure(text='Wznów widmo' if self.plot_paused else 'Pauza widma')

    def add_readout(self,variable):
        ttk.Label(self.bar,textvariable=variable,style='Readout.TLabel',font=('Consolas',11,'bold')).pack(side='right',padx=8)

    def set(self,value):
        if bool(value)==self.active:return
        self.active=bool(value)
        if value:
            self.container.configure(padding=0)
            self.target_spacing={key:self.target.pack_info()[key] for key in ('padx','pady')}
            self.target.pack_configure(padx=0,pady=0)
            self.saved=[];child=self.target
            while child is not self.container:
                parent=child.nametowidget(child.pack_info()['in'])
                siblings=list(parent.pack_slaves())
                hidden=[]
                for widget in siblings:
                    if widget is child or widget is self.bar:continue
                    options=widget.pack_info();options.pop('in',None)
                    hidden.append((widget,options));widget.pack_forget()
                self.saved.append((parent,siblings,hidden));child=parent
            self.bar.pack(fill='x',before=child.pack_slaves()[0])
        else:
            if self.plot_paused:self.toggle_plot()
            self.bar.pack_forget()
            self.container.configure(padding=self.padding)
            self.target.pack_configure(**self.target_spacing)
            for parent,order,hidden in reversed(self.saved):
                options=dict(hidden)
                following=None
                for widget in reversed(order):
                    if widget in options:
                        kw=options[widget]
                        widget.pack(in_=parent,**kw,**({'before':following} if following else {}))
                    if widget.winfo_manager()=='pack':following=widget
            self.saved=[]

class Fold:
    def __init__(self,widgets,before):
        self.widgets=widgets;self.before=before;self.saved=[];self.hidden=False
    def hide(self):
        if self.hidden:return
        self.saved=[]
        for widget in self.widgets:
            if widget.winfo_manager()=='pack':
                options=widget.pack_info();options.pop('in',None)
                self.saved.append((widget,options));widget.pack_forget()
        self.hidden=True
        self.refresh()
    def show(self):
        if not self.hidden:return
        for widget,options in self.saved:
            target=getattr(widget,'_dock_target',None)
            if target is not None:widget.pack(in_=target,fill='x',pady=6)
            else:widget.pack(before=self.before,**options)
        self.saved=[];self.hidden=False
        self.refresh()
    def refresh(self):
        for widget in self.widgets:
            fn=getattr(widget,'_dock_refresh',None)
            if fn:fn()
    def toggle(self):
        self.show() if self.hidden else self.hide()

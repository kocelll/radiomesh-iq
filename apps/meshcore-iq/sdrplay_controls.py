"""Shared SDRplay settings; discovery runs outside Tk and the GUI process."""
import tkinter as tk
from tkinter import ttk
import threading,queue

class Controls:
    def __init__(self,parent,source,compact=False):
        self.source=source;self.frame=ttk.LabelFrame(parent,text='SDRplay USB · API 3.15',padding=4)
        self.vars={'rsp_serial':tk.StringVar(),'rsp_agc':tk.BooleanVar(value=True),'rsp_gr':tk.StringVar(value='50'),
                   'rsp_lna':tk.StringVar(value='0'),'rsp_antenna':tk.StringVar(value='A')}
        self.status=tk.StringVar(value='Zainstaluj SDRplay API 3.15 wraz z usługą. RSPduo: pojedynczy tuner A. Gain RTL jest pomijany.')
        row=ttk.Frame(self.frame);row.pack(fill='x')
        self.serial=ttk.Combobox(row,textvariable=self.vars['rsp_serial'],width=20);self.serial.pack(side='left')
        self.detect=ttk.Button(row,text='Wykryj SDRplay',command=self.discover);self.detect.pack(side='left',padx=4)
        ttk.Checkbutton(row,text='AGC',variable=self.vars['rsp_agc']).pack(side='left')
        for k,label in [('rsp_gr','Redukcja IF dB'),('rsp_lna','Stan LNA')]:
            ttk.Label(row,text=label).pack(side='left');ttk.Entry(row,textvariable=self.vars[k],width=5).pack(side='left',padx=3)
        ttk.Label(row,text='Antena').pack(side='left');ttk.Combobox(row,textvariable=self.vars['rsp_antenna'],values=['A','B','C','Hi-Z'],state='readonly',width=5).pack(side='left')
        if compact:
            children=row.winfo_children()
            for widget in children:widget.pack_forget()
            positions=[(0,0,2),(1,0,1),(1,1,1),(2,0,1),(2,1,1),(3,0,1),(3,1,1),(4,0,1),(4,1,1)]
            for widget,(r,c,span) in zip(children,positions):
                widget.grid(row=r,column=c,columnspan=span,sticky='ew',padx=2,pady=3)
            row.columnconfigure(0,weight=1);row.columnconfigure(1,weight=1)
        ttk.Label(self.frame,textvariable=self.status,wraplength=280 if compact else 1000).pack(fill='x')
        self.result=queue.Queue();self.timer=None
        source.trace_add('write',lambda *a:self.show());self.show()
    def show(self):
        anchor=getattr(self,'anchor',None)   # keep the SDRplay box right under the receiver choice
        if self.source.get().startswith('SDRplay'):
            self.frame.pack(fill='x',pady=3,**({'after':anchor} if anchor is not None and anchor.winfo_manager() else {}))
        else:self.frame.pack_forget()
    def config(self):
        d={k:v.get() for k,v in self.vars.items()};d['rsp_gr']=int(d['rsp_gr']);d['rsp_lna']=int(d['rsp_lna'])
        if not 20<=d['rsp_gr']<=59 or not 0<=d['rsp_lna']<=27:raise ValueError('SDRplay: redukcja IF 20–59 dB; LNA zależy od modelu i pasma. Zacznij od 0.')
        return d
    def discover(self):
        if self.timer is not None:return
        self.detect.configure(state='disabled');self.status.set('Wykrywanie RSP…')
        def work():
            try:
                from sdrplay_input import enumerate_devices
                self.result.put((enumerate_devices(),None))
            except Exception as e:self.result.put((None,str(e)))
        threading.Thread(target=work,daemon=True).start();self.timer=self.frame.after(100,self.poll)
    def poll(self):
        try:rows,error=self.result.get_nowait()
        except queue.Empty:self.timer=self.frame.after(100,self.poll);return
        self.timer=None;self.detect.configure(state='normal')
        if error:self.status.set(error);return
        self.serial['values']=[r['serial'] for r in rows]
        if rows:self.vars['rsp_serial'].set(rows[0]['serial'])
        self.status.set(' · '.join(f"{r['model']} {r['serial']}" for r in rows) or 'Brak RSP. Sprawdź USB i usługę SDRplay API.')

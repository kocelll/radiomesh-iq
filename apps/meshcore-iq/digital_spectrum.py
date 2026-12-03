"""Audio-band spectrum/waterfall; preview never changes decoder samples."""
import math,time
import tkinter as tk
from tkinter import ttk
from tkinter.font import Font
import numpy as np
from scipy.signal import resample_poly
from spectrum_render import FFT_SIZE,HISTORY_ROWS,averaged_db,waterfall_rgb,trace_points
from level_meter import SpectrumMeter
from ui_theme import LIGHT,palette,scope_palette

def preview_samples(data,rate):
    divisor=math.gcd(int(rate),8000)
    return resample_poly(np.asarray(data),8000//divisor,int(rate)//divisor)

class Spectrum(ttk.Frame):
    def __init__(self,parent,*,monitor=None):
        super().__init__(parent);self.rows=[];self.photo=None;self.latest=None;self.rf_center=None
        self.row_times=[]
        self.maximum_span=None
        from spectrum_controls import Controls
        self.on_tune=None;self.plot_bounds=None;self.marker_pixels=[];self.drag_marker=None;self.press_x=None
        self.controls=Controls(self,self.draw,compact_options=True);self.controls.pack(fill='x')
        self.info=tk.StringVar(value='Widmo i wodospad • pasmo audio • najnowsze u góry • dBFS/prążek FFT')
        self.info_label=ttk.Label(self,textvariable=self.info,style='MainMuted.TLabel')
        self.info_label.pack(anchor='w')
        self.canvas=tk.Canvas(self,bg='#071426',height=240,highlightthickness=0);self.canvas.pack(fill='both',expand=True)
        self.controls.attach_split_control()
        self.meter=SpectrumMeter(self.canvas,monitor) if monitor is not None else None
        self.marker_font=Font(root=self,family='Segoe UI',size=9)
        self.canvas.bind('<Configure>',lambda e:self.draw())
        self.canvas.bind('<<ThemeChanged>>',lambda e:self.draw(),add='+')
        self.canvas.bind('<ButtonPress-1>',self.press)
        self.canvas.bind('<ButtonRelease-1>',self.release)
        from spectrum_controls import PlotInteraction,ZoomGesture
        self.zoom_gesture=ZoomGesture(self)
        self.plot=PlotInteraction(self)
    def press(self,event):
        self.press_x=event.x
        nearest=min(self.marker_pixels,key=lambda item:abs(item[0]-event.x),default=None)
        self.drag_marker=nearest[1] if nearest and abs(nearest[0]-event.x)<12 else None
    def release(self,event):
        from spectrum_controls import frequency_at
        press_x,marker=self.press_x,self.drag_marker
        self.press_x=None;self.drag_marker=None
        if press_x is None:return
        if self.plot_bounds and self.on_tune:
            hz=frequency_at(event.x,*self.plot_bounds)
            if hz is not None:
                absolute=getattr(self,'on_absolute_tune',None)
                moved=abs(event.x-press_x)>=4
                if absolute and self.rf_center is not None and not (marker and moved):absolute(self.rf_center+hz)
                else:
                    if not moved and marker not in ('FT8','FT4','JS8'):marker=None
                    self.on_tune(hz,marker)
    def clear(self):
        self.rows=[];self.row_times=[];self.latest=None
        self.press_x=None;self.drag_marker=None
        self.plot.readout=None;self.plot.split=None
        self.canvas.delete('all')
    def update_signal(self,z,iq,markers,mode,rf_center=None,active_frequency=None,preview_rate=8000,*,paced=False):
        previous_center=self.rf_center
        self.rf_center=rf_center if iq else None
        size=FFT_SIZE;power=averaged_db(np.asarray(z)[-16384:])
        if iq:
            db=np.fft.fftshift(power);low,high=-preview_rate/2,preview_rate/2
        else:
            db=power[:size//2+1];low,high=0,preview_rate/2
        if self.latest is not None and (self.latest[1:3]!=(low,high) or previous_center!=self.rf_center):
            self.rows=[];self.row_times=[]
        self.latest=(db,low,high,markers)
        self.mode=mode
        if paced or not self.rows or self.controls.row_due():
            self.rows.insert(0,db);self.rows=self.rows[:HISTORY_ROWS]
            self.row_times.insert(0,time.monotonic());self.row_times=self.row_times[:HISTORY_ROWS]
        self.info.set(f'{mode} • '+('RF / MHz' if self.rf_center is not None else 'Hz audio / przesunięcie I/Q')+f' • podgląd {preview_rate/1000:g} kHz • FFT {size}: {preview_rate/size:.2f} Hz/prążek • dekoder: przy znaczniku')
        self.draw()
    def draw(self):
        from frequency_axis import draw as draw_axis
        light=palette() is LIGHT
        colors=scope_palette()
        grid,labels,trace=(colors[key] for key in ('grid','label','trace'))
        self.plot.split=None
        self.plot.readout=None
        if getattr(self,'latest',None) is None:
            c=self.canvas;c.delete('all');w=max(320,c.winfo_width())
            rate=getattr(self,'planned_rate',8000)
            low,high=(-rate/2,rate/2) if self.rf_center is not None else (0,4000)
            self.plot_bounds=(46,w-12,low,high)
            self.plot.empty(46,w-12,low,high,self.rf_center or 0,self.rf_center is not None)
            return
        db,low,high,markers=self.latest;c=self.canvas;c.delete('all');w=max(320,c.winfo_width())
        h=c.winfo_height() if c.winfo_ismapped() else c.winfo_reqheight()
        if h<60:return
        axis_height=25 if h<145 else 30
        from spectrum_controls import crop
        centered_mode=self.mode.startswith('CW') or self.mode in ('RTTY','PSK31')
        self.controls.set_domain(('digital',low,high))
        center=markers[0][0] if markers and centered_mode else sum(hz for hz,_ in markers)/max(1,len(markers))
        start,end=self.controls.bounds(low,high,center,self.maximum_span)
        show_waterfall=self.controls.show_waterfall
        c.configure(background=colors['waterfall'] if show_waterfall else colors['plot'])
        values=np.full((HISTORY_ROWS if show_waterfall else 0,len(db)),-120.,dtype=np.float32)
        if show_waterfall:values[:len(self.rows)]=self.rows
        db,values=crop(db,values,low,high,start,end);low,high=start,end
        left,right,top,bottom=62,w-12,12,self.plot.bottom(h,axis_height) if show_waterfall else h-axis_height
        width=right-left
        ytop=bottom+axis_height;height=max(1,h-ytop-4)
        plot_end=h if show_waterfall else bottom
        if show_waterfall:c.create_rectangle(0,0,w,ytop,fill=colors['plot'],outline='')
        xpos=lambda hz:left+(hz-low)/(high-low)*width
        self.plot_bounds=(left,right,low,high);self.marker_pixels=[]
        self.plot.readout=(self.rf_center,db)
        from spectrum_render import display_range,level_ticks
        lo,hi=display_range(*self.controls.levels(values[:max(1,len(self.rows))])) if self.controls.variables['auto'].get() else (-120.,0.)
        points=trace_points(db,left,right,top,bottom,lo,hi)
        c.create_polygon(left,bottom,*points,right,bottom,fill=colors.get('fill',colors['plot']),outline='')
        for level in level_ticks(lo,hi,bottom-top):
            y=top+(hi-level)/(hi-lo)*(bottom-top);c.create_line(left,y,right,y,fill=grid);c.create_text(left-4,y,text=f'{level:g}',anchor='e',fill=labels)
        c.create_line(*points,fill=trace,width=1.6)
        draw_axis(c,left,right,low,high,top,bottom,self.rf_center or 0,self.rf_center is not None,grid=grid,labels=labels)
        if show_waterfall:
            floor,ceiling=self.controls.levels(values[:max(1,len(self.rows))])
            rgb=waterfall_rgb(values,width,height,floor,ceiling,light=self.controls.light_waterfall(light))
            self.photo=tk.PhotoImage(master=c,data=f'P6\n{width} {height}\n255\n'.encode()+rgb.tobytes(),format='PPM')
            c.create_image(left,ytop,image=self.photo,anchor='nw')
            self.plot.divider(left,right,ytop-3)
            self.plot.time_axis(left,ytop,height,len(values),self.row_times)
        show_markers=self.controls.variables['markers'].get()
        show_passband=self.controls.variables['passband'].get()
        if markers and (show_markers or show_passband):
            selected=[hz for hz,label in markers]
            margin=100 if len(selected)==1 or self.mode=='RTTY' else 0
            a,b=max(low,min(selected)-margin),min(high,max(selected)+margin)
            if a<b:
                fill=colors['passband'] if show_passband else ''
                outline=colors['passband'] if show_markers else ''
                c.create_rectangle(xpos(a),top,max(xpos(a)+1,xpos(b)),plot_end,outline=outline,fill=fill,stipple='gray12',tags='decoder-passband')
        last_label_edge=left
        for hz,label in sorted(markers) if show_markers else ():
            if low<=hz<=high:
                caption=label+(f' · {(self.rf_center+hz)/1e6:.6f} MHz' if self.rf_center is not None else '')
                x=xpos(hz)
                marker_color=colors['tone']
                c.create_line(x,top,x,ytop if show_waterfall else bottom,fill=marker_color,dash=(3,3))
                if show_waterfall:c.create_line(x,ytop,x,h,fill=marker_color,dash=(3,3))
                size=self.marker_font.measure(caption)
                label_x=min(x+3,max(left,right-size-4))
                row=0 if label_x>=last_label_edge else 1
                if row==0:last_label_edge=label_x+size+8
                c.create_text(label_x,top+4+row*self.marker_font.metrics('linespace'),anchor='nw',
                              text=caption,fill=marker_color,font=self.marker_font)
                self.marker_pixels.append((x,label))
        if self.meter:self.meter.draw(right,top,bottom)

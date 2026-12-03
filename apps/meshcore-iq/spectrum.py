"""Live spectrum in dBFS per FFT bin; no calibrated RF power claims."""
import tkinter as tk
import time
from tkinter import ttk
import numpy as np
from spectrum_render import FFT_SIZE,HISTORY_ROWS,averaged_db,waterfall_rgb,waterfall_native_rgb,trace_points
from level_meter import SpectrumMeter
from ui_theme import LIGHT, palette, scope_palette

def spectrum_db(z, size=1024):
    z=np.asarray(z[:size])
    if len(z)<size:z=np.pad(z,(0,size-len(z)))
    window=np.hanning(size)
    power=np.abs(np.fft.fftshift(np.fft.fft(z*window)))/window.sum()
    return 20*np.log10(np.maximum(power,1e-7))

def channel_level(db,rate,c):
    """Power in the tuned channel (dB, relative to full scale) for the S-meter; None without a channel."""
    bw=c.get('bw') or 0
    if not bw or not rate or not len(db):return None
    hz=rate/len(db);middle=len(db)/2+c.get('offset',0)/hz;half=max(1.,bw/2/hz)
    a=int(max(0,middle-half));b=int(min(len(db),middle+half+1))
    if b<=a:return None
    return float(10*np.log10(np.sum(10**(np.asarray(db[a:b],dtype=np.float64)/10))))

class Spectrum(ttk.Frame):
    def __init__(self,parent,*,waterfall=True,fast_waterfall=False,compact_options=False,monitor=None):
        super().__init__(parent)
        from spectrum_controls import Controls
        self.waterfall=waterfall
        self.fast_waterfall=fast_waterfall
        self.compact=False
        self.nominal=(7100000,1000000);self.on_tune=None;self.on_overlay=None;self.plot_bounds=None;self.valid_rows=0
        self.controls=Controls(self,self.draw,waterfall=waterfall,compact_options=compact_options);self.controls.pack(fill='x')
        caption='Widmo: dBFS / prążek FFT • wodospad: najnowsze u góry' if waterfall else 'Widmo fragmentu: dBFS / prążek FFT'
        self.description=ttk.Label(self,text=caption+' • zaznaczone pasmo: kanał • czerwona linia: wybrana częstotliwość')
        self.description.pack(anchor='w')
        self.info=tk.StringVar(value='Uruchom odbiór na żywo, aby zobaczyć sygnał.')
        self.info_label=ttk.Label(self,textvariable=self.info)
        self.info_label.pack(anchor='w')
        self.canvas=tk.Canvas(self,bg='#071426',highlightthickness=0,height=290)
        self.canvas.pack(fill='both',expand=True)
        self.controls.attach_split_control()
        self.meter=SpectrumMeter(self.canvas,monitor) if monitor is not None else None
        self.rows=np.full((HISTORY_ROWS if waterfall else 1,FFT_SIZE),-120.,dtype=np.float32)
        self.row_times=np.zeros(len(self.rows))
        self.config_key=None;self.photo=None;self.latest=None
        from spectrum_render import WaterfallCache
        self.waterfall_cache=WaterfallCache();self.pushed_rows=0
        self.canvas.bind('<Configure>',lambda e:self.draw())
        self.canvas.bind('<<ThemeChanged>>',lambda e:self.draw(),add='+')
        self.canvas.bind('<ButtonRelease-1>',self.tune)
        from spectrum_controls import PlotInteraction,ZoomGesture
        self.zoom_gesture=ZoomGesture(self)
        self.plot=PlotInteraction(self)
    def set_compact(self,compact,height=205):
        self.compact=compact
        if compact:
            self.description.pack_forget()
            self.info_label.pack_forget()
        else:
            if not self.info_label.winfo_manager():self.info_label.pack(anchor='w',before=self.canvas)
            if not self.description.winfo_manager():self.description.pack(anchor='w',before=self.info_label)
        self.canvas.configure(height=height if compact else 290)
    def tune(self,event):
        from spectrum_controls import frequency_at
        if self.meter is not None and self.meter.contains(event.x,event.y):return   # click on the S-meter, not the band
        if self.plot_bounds and self.on_tune:
            hz=frequency_at(event.x,*self.plot_bounds)
            if hz is not None:self.on_tune(hz)
    def update_signal(self,z,rate,c,*,paced=False):
        if c.get('swap'):z=z.conj()
        db=np.fft.fftshift(averaged_db(z))
        key=(rate,c['frequency'],c['offset'],c['bw'],c.get('swap'))
        if key!=self.config_key:
            self.rows.fill(-120);self.config_key=key;self.valid_rows=0;self.controls.last_row=0
            self.pushed_rows+=len(self.rows)  # invalidates the coloured-row cache
        if self.waterfall and (paced or self.fast_waterfall or self.controls.row_due()):
            self.rows[1:]=self.rows[:-1];self.rows[0]=db;self.valid_rows=min(HISTORY_ROWS,self.valid_rows+1)
            self.pushed_rows+=1
            self.row_times[1:]=self.row_times[:-1];self.row_times[0]=time.monotonic()
        self.latest=(db,rate,dict(c))
        if self.meter is not None:self.meter.channel_db=channel_level(db,rate,c)
        history=f'  •  {HISTORY_ROWS} wierszy historii' if self.waterfall else ''
        self.info.set(f"Środek I/Q: {c['frequency']/1e6:.6f} MHz  •  pasmo wejścia: {rate/1000:g} kHz  •  FFT {FFT_SIZE}: {rate/FFT_SIZE:.1f} Hz/prążek"+history)
        self.draw()
    def view_bounds(self,low,high,offset):
        return self.controls.bounds(low,high,offset)
    def draw(self):
        from frequency_axis import draw as draw_axis
        light=palette() is LIGHT
        colors=scope_palette()
        grid,labels,trace=(colors[key] for key in ('grid','label','trace'))
        self.plot.split=None
        self.plot.readout=None
        if getattr(self,'latest',None) is None:
            center,rate=self.nominal;canvas=self.canvas;canvas.delete('all')
            w=max(320,canvas.winfo_width());self.plot_bounds=(55,w-12,-rate/2,rate/2)
            self.plot.empty(55,w-12,-rate/2,rate/2,center)
            return
        db,rate,c=self.latest
        from spectrum_controls import crop
        self.controls.set_domain(('iq',rate,c['frequency']),keep_selection=getattr(self,'keep_zoom_on_tune',False))
        low,high=self.view_bounds(-rate/2,rate/2,c['offset'])
        db,rows=crop(db,self.rows,-rate/2,rate/2,low,high)
        canvas=self.canvas;canvas.delete('all')
        w=canvas.winfo_width();h=canvas.winfo_height()
        if not canvas.winfo_ismapped():
            w=max(320,canvas.winfo_reqwidth());h=canvas.winfo_reqheight()
        if w<100 or h<60:return
        show_waterfall=self.controls.show_waterfall
        canvas.configure(background=colors['waterfall'] if show_waterfall else colors['plot'])
        compact_height=h<145
        axis_height=25 if compact_height else 30
        bottom=self.plot.bottom(h,axis_height) if show_waterfall else h-axis_height
        left,right,top=62,w-12,9 if compact_height else 12
        ytop=bottom+axis_height
        if show_waterfall:canvas.create_rectangle(0,0,w,ytop,fill=colors['plot'],outline='')
        import spectrum_background
        background=spectrum_background.draw(canvas,left,top,right,bottom,colors['plot'])
        width=int(right-left);height=max(1,h-ytop-4)
        self.plot_bounds=(left,right,low,high)
        self.plot.readout=(c['frequency'],db)
        def xpos(hz):return left+(hz-low)/(high-low)*width
        from spectrum_render import display_range,level_ticks
        lo,hi=display_range(*self.controls.levels(rows[:max(1,self.valid_rows)])) if self.controls.variables['auto'].get() else (-120.,0.)
        points=trace_points(db,left,right,top,bottom,lo,hi)
        if not background:canvas.create_polygon(left,bottom,*points,right,bottom,fill=colors.get('fill',colors['plot']),outline='')
        for level in level_ticks(lo,hi,bottom-top):
            y=top+(hi-level)/(hi-lo)*(bottom-top)
            canvas.create_line(left,y,right,y,fill=grid)
            canvas.create_text(left-6,y,text=f'{level:g}',anchor='e',fill=labels)
        canvas.create_line(*points,fill=trace,width=1.6)
        draw_axis(canvas,left,right,low,high,top,bottom,c['frequency'],grid=grid,labels=labels)
        # Resample only the display, never the decoder input.
        if show_waterfall:
            floor,ceiling=self.controls.levels(rows[:max(1,self.valid_rows)])
            rgb=self.waterfall_cache.render(rows,width,height,floor,ceiling,self.pushed_rows,
                                            palette=self.controls.light_waterfall(light),native=self.fast_waterfall)
            image_height=len(rgb)
            ppm=f'P6\n{width} {image_height}\n255\n'.encode()+rgb.tobytes()
            if self.photo is None or (self.photo.width(),self.photo.height())!=(width,image_height):
                self.photo=tk.PhotoImage(master=canvas,data=ppm,format='PPM')
            else:
                self.photo.configure(data=ppm,format='PPM')
            canvas.create_image(left,ytop,image=self.photo,anchor='nw')
            self.plot.divider(left,right,ytop-3)
            axis_rows=image_height if self.fast_waterfall else len(rows)
            self.plot.time_axis(left,ytop,image_height,axis_rows,self.row_times[:self.valid_rows])
        plot_end=ytop+height if show_waterfall else bottom
        if c['bw'] and self.on_overlay is None and self.controls.variables['passband'].get():
            a,b=max(low,c['offset']-c['bw']/2),min(high,c['offset']+c['bw']/2)
            if a<b:canvas.create_rectangle(xpos(a),top,xpos(b),plot_end,outline='',fill=colors['passband'],stipple='gray12',tags='channel-passband')
        markers=[(c['offset'],colors['tune'])]
        if self.on_overlay is None:
            markers.extend([(c['offset']-c['bw']/2,colors['passband']),(c['offset']+c['bw']/2,colors['passband'])])
        if self.controls.variables['markers'].get():
            for hz,color in markers:
                if low<=hz<=high:
                    canvas.create_line(xpos(hz),top,xpos(hz),plot_end,fill=color,dash=(4,3),tags='frequency-marker')
        if self.on_overlay:self.on_overlay(canvas,c,low,high,xpos,top,plot_end)
        if self.meter:self.meter.draw(right,top,bottom)

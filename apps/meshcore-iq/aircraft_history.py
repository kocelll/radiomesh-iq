"""Interactive snapshot of positions and measurements collected during reception."""
import math
import time
import tkinter as tk
from tkinter import ttk

from action_cursor import bind_canvas
from aircraft_map import track_break


def show_history(parent, aircraft):
    now=time.time()
    samples=[point for point in aircraft['history'] if now-point[2]<=1800]
    if not samples:return False
    window=tk.Toplevel(parent)
    window.title(f"Historia samolotu · {aircraft.get('callsign') or aircraft['icao']}")
    window.geometry('850x650')
    ttk.Label(window,text='Odebrane pozycje z ostatnich 30 minut · kliknij punkt, aby odczytać pomiar').pack(pady=5)
    detail=tk.StringVar(window)
    ttk.Label(window,textvariable=detail,wraplength=820).pack(pady=5)
    plots=[]
    for title in ('Ślad geograficzny','Wysokość [m]','Prędkość [km/h]'):
        ttk.Label(window,text=title).pack(anchor='w',padx=8)
        plot=tk.Canvas(window,background='#0f2234',height=145,highlightthickness=0)
        bind_canvas(plot, lambda event, canvas=plot: any(
            'sample' in canvas.gettags(item)
            for item in canvas.find_overlapping(event.x,event.y,event.x,event.y)))
        plot.pack(fill='both',expand=True,padx=8,pady=(1,5))
        plots.append(plot)

    selected=len(samples)-1
    breaks={i for i in range(1,len(samples)) if track_break(samples[i-1],samples[i])}
    reference_lat,reference_lon=samples[0][:2]
    longitude_scale=max(.05,math.cos(math.radians(reference_lat)))
    route=[(((lon-reference_lon+180)%360-180)*longitude_scale,lat)
           for lat,lon,*_ in samples]
    times=[sample[2] for sample in samples]

    def select(index):
        nonlocal selected
        selected=index
        lat,lon,at,altitude,speed=samples[index]
        height=f'{altitude:.0f} m' if altitude is not None else '—'
        velocity=f'{speed:.0f} km/h' if speed is not None else '—'
        detail.set(f"{time.strftime('%H:%M:%S',time.localtime(at))} · {lat:.5f}°, {lon:.5f}° · wysokość {height} · prędkość {velocity}")
        redraw()

    def redraw():
        for plot_index,plot in enumerate(plots):
            plot.delete('all')
            width,height=plot.winfo_width(),plot.winfo_height()
            if width<100 or height<55:continue
            if plot_index==0:
                points=route
            else:
                points=[(sample[2],sample[plot_index+2]) for sample in samples]
            ys=[y for _,y in points if y is not None]
            if not ys:
                plot.create_text(width/2,height/2,text='Brak pomiarów',fill='#dbeafe')
                continue
            xs=[x for x,_ in points] if plot_index==0 else times
            xmin,xmax=min(xs),max(xs)
            ymin,ymax=min(ys),max(ys)
            sx=(width-90)/max(xmax-xmin,1e-6)
            sy=(height-45)/max(ymax-ymin,1e-6)
            if plot_index==0:sx=sy=min(sx,sy)
            else:
                for y,value in ((12,ymax),(height-33,ymin)):
                    plot.create_text(49,y,text=f'{value:.0f}',anchor='e',fill='#dbeafe')
                    plot.create_line(55,y,width-12,y,fill='#355169')
                for x,at,anchor in ((55,xmin,'w'),(width-12,xmax,'e')):
                    plot.create_text(x,height-12,text=time.strftime('%H:%M:%S',time.localtime(at)),anchor=anchor,fill='#dbeafe')
            previous=None
            for i,(x,y) in enumerate(points):
                if y is None:
                    previous=None
                    continue
                px=(width+43)/2+(x-(xmin+xmax)/2)*sx
                py=(height-21)/2-(y-(ymin+ymax)/2)*sy
                if previous and i not in breaks:
                    plot.create_line(*previous,px,py,fill='#60a5fa',width=2)
                previous=(px,py)
                radius=5 if i==selected else 3
                marker=plot.create_oval(px-radius,py-radius,px+radius,py+radius,
                                        fill='#ffd760' if i==selected else '#93c5fd',outline='',tags='sample')
                plot.tag_bind(marker,'<Button-1>',lambda event,index=i:select(index))

    for plot in plots:plot.bind('<Configure>',lambda event:redraw())
    select(selected)
    return True

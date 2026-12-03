"""Bundled Natural Earth reference layers; no network access at runtime."""
from pathlib import Path
from functools import lru_cache
import json

@lru_cache(maxsize=1)
def data():
    try:
        result=json.loads((Path(__file__).parent/'map-offline-details.json').read_text(encoding='utf-8'))
        for layer in ('roads','rivers','borders'):
            result[layer]=[(line,(min(p[0] for p in line),min(p[1] for p in line),max(p[0] for p in line),max(p[1] for p in line))) for line in result[layer]]
        result['cities'].sort(key=lambda p:p['rank'])
        return result
    except (OSError,ValueError,KeyError):return None

def draw(canvas,xy,w,h,*,light=False):
    layers=data()
    if not layers:
        canvas.create_text(10,h-40,anchor='w',text='Brak lokalnych warstw mapy — zachowaj cały folder programu.',fill='#fbbf24');return
    colors=('#699eae','#a99c8c','#6e8383') if light else ('#4b91bc','#8c8790','#b0b8c8')
    for layer,color,width,dash in zip(('rivers','roads','borders'),colors,(2,1,2),((),(),(5,3))):
        for line,(left,bottom,right,top) in layers[layer]:
            x1,y1=xy(bottom,left);x2,y2=xy(top,right)
            if max(x1,x2)<0 or min(x1,x2)>w or max(y1,y2)<0 or min(y1,y2)>h:continue
            if layer=='roads' and max(abs(x2-x1),abs(y2-y1))<3:continue
            points=[]
            for lon,lat in line:
                x,y=xy(lat,lon)
                if not points or abs(x-points[-1][0])+abs(y-points[-1][1])>=1:points.append((x,y))
            if len(points)>1:canvas.create_line(points,fill=color,width=width,dash=dash,tags='offline-detail')
    occupied=[];aliases={'Warsaw':'Warszawa','Wroclaw':'Wrocław','Lodz':'Łódź','Poznan':'Poznań','Gdansk':'Gdańsk','Cracow':'Kraków'}
    try:
        from tkinter.font import Font
        font=Font(root=canvas,font=('Segoe UI',9));measure=font.measure;height=font.metrics('linespace')
    except (AttributeError,RuntimeError):measure=lambda s:len(s)*8;height=18
    ax,ay=xy(52,19);bx,by=xy(53,20);scale=max(abs(bx-ax),abs(by-ay))
    max_rank=3 if scale<12 else 5 if scale<30 else 7 if scale<80 else 20
    for place in layers['cities']:
        if place['rank']>max_rank:continue
        x,y=xy(place['lat'],place['lon'])
        if not 0<=x<w or not 0<=y<h:continue
        name=aliases.get(place['name'],place['name']);box=(x+4,y-8-height/2-3,x+10+measure(name),y-8+height/2+3)
        if box[0]<0 or box[1]<0 or box[2]>w or box[3]>h:continue
        if any(box[0]<b[2] and box[2]>b[0] and box[1]<b[3] and box[3]>b[1] for b in occupied):continue
        occupied.append(box)
        canvas.create_oval(x-2,y-2,x+2,y+2,fill='#557275' if light else '#cbd5e1',outline='',tags='offline-detail')
        canvas.create_text(x+7,y-8,text=name,anchor='w',fill='#27454b' if light else '#e3e6f2',font=('Segoe UI',9),tags='offline-detail')

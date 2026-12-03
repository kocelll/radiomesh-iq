"""Aircraft map presentation; no changes to received positions or decoding."""
import math


def draw_airports(canvas,airports,xy,width,height,online):
    color='#14532d' if online else '#86efac'
    for index,airport in enumerate(airports):
        x,y=xy(airport['lat'],airport['lon'])
        if not (8<=x<=width-8 and 8<=y<=height-28):continue
        tags=('airport',f'airport-id:{index}')
        canvas.create_rectangle(x-5,y-5,x+5,y+5,fill=color,outline='',tags=tags)
        canvas.create_text(x+8,y,text=airport['icao'],anchor='w',fill=color,font=('Segoe UI',8,'bold'),tags=tags)


def age_style(age,network,online):
    if age>=120:return '#94a3b8','stara'
    if age>=30:return '#64748b','opóźniona'
    return (('#2563eb' if online else '#83b4ff') if network else ('#b45309' if online else '#ffd760')),'aktualna'


def track_break(previous,current):
    plat,plon,pt=previous[:3]
    lat,lon,at=current[:3]
    dt=at-pt
    if not 0<dt<=60:return True
    dlat=math.radians(lat-plat);dlon=math.radians(lon-plon)
    hav=math.sin(dlat/2)**2+math.cos(math.radians(lat))*math.cos(math.radians(plat))*math.sin(dlon/2)**2
    distance=12742000*math.asin(min(1,math.sqrt(max(0,hav))))
    return distance/dt>800


def trail_segments(trail,xy,now,width):
    """Split missing-data intervals, implausible jumps and map-wrap crossings."""
    segments=[];segment=[];previous=None
    for lat,lon,at in trail:
        if now-at>300:continue
        point=xy(lat,lon)
        split=previous and (track_break(previous,(lat,lon,at)) or abs(point[0]-previous[3])>width*.75)
        if split:
            if len(segment)>1:segments.append(segment)
            segment=[]
        segment.append(point);previous=(lat,lon,at,*point)
    if len(segment)>1:segments.append(segment)
    return segments


def draw_aircraft(canvas,rows,xy,now,selected,online,labels=True,trails=True):
    from aircraft_feed import display_position
    from aircraft_alerts import status
    width,height=canvas.winfo_width(),canvas.winfo_height();targets={};occupied=[]
    # Give the selected aircraft first choice of label space, then fresh positions.
    visible=[a for a in rows if 'lat' in a and -5<=now-a.get('position_time',0)<=300]
    visible.sort(key=lambda a:(a['icao']!=selected,-a['position_time']))
    for a in visible:
        tags=('aircraft','aircraft-id:'+a['icao'])
        age=max(0,now-a['position_time']);chosen=a['icao']==selected
        color,stage=age_style(age,str(a.get('source','')).startswith('Sieć'),online)
        alarm,active,stale=status(a,now)
        if active:color='#b91c1c' if online else '#ff6666'
        if trails:
            for segment in trail_segments(a.get('trail',[]),xy,now,width):
                canvas.create_line(segment,fill=color,width=2 if chosen else 1,dash=(4,3) if age>=120 else (),tags='aircraft')
        lat,lon=display_position(a,now);x,y=xy(lat,lon)
        if not -20<=x<=width+20 or not -20<=y<=height+20:continue
        targets[a['icao']]=(x,y)
        track=a.get('track_deg')
        if isinstance(track,(float,int)) and math.isfinite(track):
            angle=math.radians(track);dx,dy=9*math.sin(angle),-9*math.cos(angle)
            canvas.create_polygon(x+dx,y+dy,x-dy*.55-dx*.6,y+dx*.55-dy*.6,x+dy*.55-dx*.6,y-dx*.55-dy*.6,fill=color,outline='#ffffff' if online else '#0d2336',width=1,tags=tags)
        else:canvas.create_oval(x-4,y-4,x+4,y+4,fill=color,outline='#ffffff',tags=tags)
        if chosen:canvas.create_oval(x-14,y-14,x+14,y+14,outline='#dc2626' if online else '#ff9f1c',width=3,tags='aircraft')
        if labels or chosen:
            text=(a.get('callsign') or a['icao'])+(f' · {int(age)} s' if age>=30 else '')
            if active:text+=' · ALARM'
            item=canvas.create_text(x+13,y-13,anchor='w',text=text,fill='#203139',font=('Segoe UI',9,'bold' if chosen else 'normal'),tags=tags)
            box=canvas.bbox(item)
            if box:
                box=(box[0]-3,box[1]-2,box[2]+3,box[3]+2)
                overlaps=any(box[0]<b[2]+5 and box[2]>b[0]-5 and box[1]<b[3]+4 and box[3]>b[1]-4 for b in occupied)
                if overlaps and not chosen:canvas.delete(item)
                else:
                    bg=canvas.create_rectangle(*box,fill='#ffffff',outline=color,tags=tags);canvas.tag_lower(bg,item);occupied.append(box)
    return targets

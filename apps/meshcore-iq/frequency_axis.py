"""Frequency ruler shared by RF, audio and panorama displays (display only)."""
import math

def ticks(low,high,pixels):
    if not (math.isfinite(low) and math.isfinite(high)) or high<=low:return []
    raw=(high-low)/max(2,int(pixels/115))
    power=10**math.floor(math.log10(raw))
    step=next(v*power for v in (1,2,5,10) if v*power>=raw)
    first=math.ceil(low/step)*step
    return [first+i*step for i in range(max(0,int((high-first)/step)+1))]

def label_text(value,step,rf):
    """Shortest label that still separates neighbouring ticks."""
    if not rf:return f'{value:g}'
    decimals=max(0,min(6,math.ceil(-math.log10(step/1e6)-1e-9))) if step>0 else 6
    return f'{value/1e6:.{decimals}f}'

def draw(canvas,left,right,low,high,top,bottom,center=0,rf=True,*,grid='#244057',labels='#bed2e4'):
    """Input bounds stay in DSP offsets; only labels become absolute RF."""
    start,end=low+center,high+center
    major=ticks(start,end,right-left)
    xpos=lambda value:left+(value-start)/(end-start)*(right-left)
    step=(major[1]-major[0]) if len(major)>1 else (end-start)
    font=('Segoe UI',9)
    try:
        from tkinter.font import Font
        measure=Font(root=canvas,font=font).measure
    except Exception:
        measure=lambda text:7*len(text)
    occupied=[]
    for value in major:
        x=xpos(value)
        canvas.create_line(x,top,x,bottom,fill=grid,tags='frequency-grid')
        canvas.create_line(x,bottom,x,bottom+5,fill=labels,tags='frequency-tick')
        label=label_text(value,step,rf)
        size=measure(label)
        # Keep labels inside the plot; skip any that would touch a neighbour.
        first=max(left,min(right-size,x-size/2))
        if occupied and first<occupied[-1]+10:continue
        occupied.append(first+size)
        canvas.create_text(first,bottom+15,text=label,anchor='w',fill=labels,font=font,tags='frequency-label')
    if len(major)>1:
        minor=(major[1]-major[0])/5
        for value in ticks(start,end,(right-left)*5):
            # Minor marks are deliberately unlabelled.
            if any(abs(value-v)<minor*.01 for v in major):continue
            canvas.create_line(xpos(value),bottom,xpos(value),bottom+3,fill='#658299',tags='frequency-tick')
    # Unit in the margin left of the axis labels: never over markers or meters.
    canvas.create_text(left-6,bottom+15,anchor='e',text='MHz RF' if rf else 'Hz audio',fill=labels,font=('Segoe UI',8),tags='frequency-unit')

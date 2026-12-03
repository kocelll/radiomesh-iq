"""Fit visible columns to the viewport; full strings remain in the details."""
class FitColumns:
    def __init__(self,tree,heading_font=None):
        self.tree=tree;self.width=None
        self.heading_font=heading_font
        self.weights={key:max(45,int(tree.column(key,'width'))) for key in tree['columns']}
        self.minimums={key:int(tree.column(key,'minwidth')) for key in tree['columns']}
        tree.bind('<Configure>',lambda e:self.fit(),add='+')
    def fit(self):
        tree=self.tree;width=tree.winfo_width()-4
        columns=list(tree['displaycolumns'])
        if columns==['#all']:columns=list(tree['columns'])
        if self.heading_font is not None:
            minimums=[max(self.minimums[key],self.heading_font.measure(tree.heading(key,'text'))+16)
                      for key in columns]
            signature=(width,tuple(columns),tuple(minimums))
            if width<100 or signature==self.width:return
            self.width=signature
            remaining=max(0,width-sum(minimums))
            weights=[max(1,self.weights[key]-minimum) for key,minimum in zip(columns,minimums)]
            total=sum(weights)
            for key,minimum,weight in zip(columns,minimums,weights):
                tree.column(key,width=minimum+remaining*weight//total,minwidth=minimum,stretch=False)
            return
        signature=(width,tuple(columns))
        if width<100 or signature==self.width:return
        self.width=signature
        weights=[self.weights.get(key,100) for key in columns];total=sum(weights)
        # Technical mode retains a small minimum; the horizontal scrollbar is a fallback.
        for key,weight in zip(columns,weights):tree.column(key,width=max(45,int(width*weight/total)),minwidth=40,stretch=False)

def short_path(record):
    from route_panel import hops
    path=hops(record)[0]
    if not path:return 'Bez ścieżki'
    if len(path)<=2:return ' → '.join(path)
    return f'{len(path)} wpisów · {path[0]} → … → {path[-1]}'

def full_path(record):
    from route_panel import hops
    path=hops(record)[0]
    return '\n'.join(' → '.join(path[i:i+4]) for i in range(0,len(path),4)) if path else 'Brak wpisanej ścieżki'

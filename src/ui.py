"""Local network analytics dashboard with lightweight vector charts."""
import csv
import datetime as dt
import ipaddress
import json
import logging
import os
from pathlib import Path
import queue
import time
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from collector import Collector
from model import VERSION, PERIODS, Store, format_bytes as fb, period_bounds, save_settings
from winhelpers import Tray, elevate, icon_ppm, is_admin

BG,PANEL,SIDE = '#0c111b','#141c2a','#101724'
BORDER,TEXT,MUTED = '#263247','#e9eef8','#92a2ba'
BLUE,PURPLE,GREEN,AMBER = '#65c7ff','#b5a0ff','#72dbba','#f0cb84'
FONT = 'Segoe UI'


def label(parent,text='',size=10,color=TEXT,bold=False,**kw):
    return tk.Label(parent,text=text,font=(FONT,size,'bold' if bold else 'normal'),
                    fg=color,bg=parent.cget('bg'),**kw)


def button(parent,text,command,primary=False):
    return tk.Button(parent,text=text,command=command,font=(FONT,10,'bold'),
        bg='#273d58' if primary else '#1d2a3d',fg=TEXT,activebackground='#334c6c',
        activeforeground='white',bd=0,highlightthickness=1,highlightbackground=BORDER,
        cursor='hand2',padx=14,pady=8,takefocus=True)


def table(parent,columns,widths,height=9,first=True):
    container = tk.Frame(parent,bg=PANEL)
    view = ttk.Treeview(container,columns=columns,show='tree headings' if first else 'headings',
                       height=height,selectmode='browse')
    if first:
        view.heading('#0',text='Application',anchor='w')
        view.column('#0',width=230,minwidth=160)
    for col,width in zip(columns,widths):
        view.heading(col,text=col,anchor='w')
        view.column(col,width=width,minwidth=65,anchor='w')
    scroll = ttk.Scrollbar(container,orient='vertical',command=view.yview)
    view.configure(yscrollcommand=scroll.set)
    view.pack(side='left',fill='both',expand=True)
    scroll.pack(side='right',fill='y')
    container.pack(fill='both',expand=True)
    return view


class Chart(tk.Canvas):
    def __init__(self,parent,height=150):
        super().__init__(parent,bg=PANEL,height=height,highlightthickness=0)
        self.points,self.history = [],False
        self.bind('<Configure>',lambda _:self.draw())
        self.bind('<Motion>',self.hover)
        self.bind('<Leave>',lambda _:self.delete('hover'))

    def set(self,points,history=False):
        self.points,self.history = points,history
        self.draw()

    def draw(self):
        self.delete('all')
        w,h = self.winfo_width(),self.winfo_height()
        if w<60:
            return
        left,right,top,bottom = 82,w-20,20,h-28
        values = [v for p in self.points for v in p[1:] if v is not None]
        peak = max(values+[1])*1.2
        self.axes = left,right,top,bottom,peak
        for i in range(4):
            y = top+(bottom-top)*i/3
            self.create_line(left,y,right,y,fill=BORDER,dash=(2,5))
            self.create_text(left-10,y,text=fb(peak*(1-i/3),not self.history),
                             fill=MUTED,anchor='e',font=(FONT,9))
        if not values:
            self.create_text((left+right)/2,(top+bottom)/2,text='No observations in this period',
                             fill=MUTED,font=(FONT,12))
            return
        lo,hi = self.points[0][0],max(self.points[-1][0],self.points[0][0]+1)
        for index,color in ((1,BLUE),(2,PURPLE)):
            runs,run = [],[]
            for p in self.points:
                if p[index] is None:
                    if run:
                        runs.append(run)
                        run=[]
                else:
                    run.append((left+(p[0]-lo)/(hi-lo)*(right-left),bottom-p[index]/peak*(bottom-top)))
            if run:
                runs.append(run)
            for run in runs:
                flat = [v for pair in run for v in pair]
                if len(run)>1:
                    self.create_polygon(run[0][0],bottom,*flat,run[-1][0],bottom,
                        fill='#193249' if index==1 else '#272842',outline='')
                    self.create_line(*flat,fill=color,width=2)
                else:
                    x,y=run[0]
                    self.create_oval(x-2,y-2,x+2,y+2,fill=color,outline='')
        fmt = '%b %d %H:%M' if hi-lo>86400 else '%H:%M' if self.history else '%H:%M:%S'
        for ts,x,anchor in ((lo,left,'w'),(hi,right,'e')):
            self.create_text(x,bottom+17,text=dt.datetime.fromtimestamp(ts).strftime(fmt),
                             fill=MUTED,font=(FONT,9),anchor=anchor)

    def hover(self,event):
        self.delete('hover')
        if not self.points or not hasattr(self,'axes'):
            return
        left,right,top,bottom,peak = self.axes
        if not left<=event.x<=right:
            return
        index=round((event.x-left)/max(1,right-left)*(len(self.points)-1))
        ts,rx,tx=self.points[index]
        x=left+index/max(1,len(self.points)-1)*(right-left)
        self.create_line(x,top,x,bottom,fill=MUTED,dash=(3,3),tags='hover')
        text=dt.datetime.fromtimestamp(ts).strftime('%b %d %H:%M:%S')+'   '
        text+=('No observations' if rx is None else '↓ '+fb(rx,not self.history)+'   ↑ '+fb(tx,not self.history))
        self.create_rectangle(left+6,top,right-6,top+26,fill='#24334a',outline='',tags='hover')
        self.create_text((left+right)/2,top+13,text=text,fill=TEXT,font=(FONT,9),tags='hover')


class Application:
    def __init__(self,root,directory,settings,args):
        self.root,self.directory,self.settings,self.args=root,directory,settings,args
        root.title('TrafficTracker')
        root.geometry('1240x900')
        root.minsize(1040,760)
        root.configure(bg=BG)
        try:
            root.iconbitmap(str(Path(__file__).with_name('app.ico')))
        except tk.TclError:
            pass
        self.period=tk.StringVar(value='Today')
        self.search=tk.StringVar()
        self.search.trace_add('write',lambda *_:self.render_apps())
        self.site_search=tk.StringVar()
        self.site_search.trace_add('write',lambda *_:self.render_sites())
        self.site_sort,self.site_reverse='Total',True
        self.result,self.page=None,'Overview'
        self.icons={}
        self.sort_col,self.sort_reverse='Total',True
        self.request_time=0
        self.closed=False
        self.ui_errors=0
        self.tray_events=queue.Queue()
        self.tray=None
        self.dialogs=[]
        self.style()
        self.build()
        self.store=Store(directory/'traffic.sqlite3')
        self.collector=Collector(directory,settings)
        self.collector.start()
        try:
            self.tray=Tray(Path(__file__).with_name('app.ico'),self.tray_events)
        except Exception:
            logging.exception('Tray unavailable')
        self.tray_start_hidden = bool(getattr(args,'tray',False) and self.tray and self.tray.available)
        if self.tray_start_hidden:
            root.withdraw()
        root.protocol('WM_DELETE_WINDOW',self.close_window)
        root.bind('<Control-e>',lambda _:self.export())
        root.bind('<Control-q>',lambda _:self.quit())
        root.bind('<F5>',lambda _:self.refresh(force=True,schedule=False))
        root.after(250,self.refresh)
        if args.exit_after:
            root.after(int(args.exit_after*1000),self.quit)
        if args.ui_test:
            root.after(4000,self.ui_test)

    def style(self):
        s=ttk.Style()
        s.theme_use('clam')
        s.configure('.',font=(FONT,10),background=PANEL,foreground=TEXT,bordercolor=BORDER)
        s.configure('Treeview',background=PANEL,fieldbackground=PANEL,foreground=TEXT,
                    rowheight=39,borderwidth=0,relief='flat')
        s.map('Treeview',background=[('selected','#29476a')],foreground=[('selected','white')])
        s.configure('Treeview.Heading',background='#1b2638',foreground=MUTED,
                    padding=(10,9),font=(FONT,9,'bold'),relief='flat')
        s.map('Treeview.Heading',background=[('active','#26364e')])
        s.configure('TCombobox',fieldbackground='#1d2a3d',background='#26364c',foreground=TEXT,padding=8,arrowcolor=TEXT)
        s.map('TCombobox',fieldbackground=[('readonly','#1d2a3d')],foreground=[('readonly',TEXT)],
              selectbackground=[('readonly','#1d2a3d')],selectforeground=[('readonly',TEXT)])
        s.configure('Vertical.TScrollbar',background='#2b3b53',troughcolor=PANEL,borderwidth=0,arrowcolor=MUTED)
        s.configure('TNotebook',background=BG,borderwidth=0)
        s.configure('TNotebook.Tab',background='#1b2638',foreground=MUTED,padding=(15,10))
        s.map('TNotebook.Tab',background=[('selected','#2a3d58')],foreground=[('selected',TEXT)])
        self.root.option_add('*TCombobox*Listbox.background','#1d2a3d')
        self.root.option_add('*TCombobox*Listbox.foreground',TEXT)

    def build(self):
        side=tk.Frame(self.root,bg=SIDE,width=192)
        side.pack(side='left',fill='y')
        side.pack_propagate(False)
        label(side,'▥  TrafficTracker',13,BLUE,True).pack(anchor='w',padx=18,pady=(30,10))
        label(side,'YOUR NETWORK, IN FOCUS',8,MUTED).pack(anchor='w',padx=22,pady=(0,38))
        self.nav={}
        for symbol,name in [('◫','Overview'),('▦','Applications'),('◎','Sites'),('⇄','Interfaces'),('⚙','Settings')]:
            b=tk.Button(side,text='  '+symbol+'   '+name,command=lambda n=name:self.navigate(n),
                anchor='w',font=(FONT,11),bg=SIDE,fg=MUTED,activebackground='#21334b',
                activeforeground=TEXT,bd=0,padx=14,pady=15,cursor='hand2')
            b.pack(fill='x',padx=12,pady=3)
            self.nav[name]=b
        footer=tk.Frame(side,bg=SIDE)
        footer.pack(side='bottom',fill='x',padx=22,pady=25)
        self.live_dot=label(footer,'● Monitoring locally',9,GREEN)
        self.live_dot.pack(anchor='w')
        label(footer,'No cloud. No telemetry.',9,MUTED).pack(anchor='w',pady=(6,0))
        label(footer,'v'+VERSION,8,'#64748e').pack(anchor='w',pady=(10,0))
        body=tk.Frame(self.root,bg=BG)
        body.pack(side='left',fill='both',expand=True,padx=26,pady=24)
        top=tk.Frame(body,bg=BG)
        top.pack(fill='x')
        titles=tk.Frame(top,bg=BG)
        titles.pack(side='left')
        label(titles,'NETWORK ANALYTICS',9,BLUE,True).pack(anchor='w')
        self.title_label=label(titles,'Overview',25,bold=True)
        self.title_label.pack(anchor='w',pady=(4,0))
        self.subtitle=label(titles,'Know where your data goes.',10,MUTED)
        self.subtitle.pack(anchor='w',pady=(3,0))
        controls=tk.Frame(top,bg=BG)
        controls.pack(side='right',anchor='n',pady=16)
        self.period_widget=ttk.Combobox(controls,textvariable=self.period,values=PERIODS,state='readonly',width=15)
        self.period_widget.pack(side='left',padx=(0,12))
        self.period_widget.bind('<<ComboboxSelected>>',lambda _:self.changed())
        button(controls,'Export CSV',self.export).pack(side='left')
        self.banner=tk.Frame(body,bg='#29271f',highlightbackground='#50452c',highlightthickness=1)
        self.banner.pack(fill='x',pady=(22,16))
        self.banner_text=label(self.banner,'Starting network monitoring…',10,AMBER,anchor='w',wraplength=650,justify='left')
        self.banner_text.pack(side='left',fill='x',expand=True,padx=14,pady=12)
        self.admin_button=button(self.banner,'Enable app tracking',self.enable_tracking,True)
        self.admin_button.pack(side='right',padx=9,pady=7)
        self.content=tk.Frame(body,bg=BG)
        self.content.pack(fill='both',expand=True)
        self.content.pack_propagate(False)
        self.analytics=tk.Frame(self.content,bg=BG)
        self.cards=tk.Frame(self.analytics,bg=BG)
        self.cards.pack(fill='x',pady=(0,16))
        self.card_values,self.card_notes=[],[]
        for i,(title,color) in enumerate([('↓ DOWNLOAD SPEED',BLUE),('↑ UPLOAD SPEED',PURPLE),('DATA IN PERIOD',TEXT),('TRACKED APPS',GREEN)]):
            card=tk.Frame(self.cards,bg=PANEL,highlightbackground=BORDER,highlightthickness=1)
            card.grid(row=0,column=i,sticky='nsew',padx=(0,12 if i<3 else 0))
            self.cards.columnconfigure(i,weight=1,uniform='cards')
            label(card,title,9,color,True).pack(anchor='w',padx=15,pady=(12,6))
            value=label(card,'—',23,bold=True)
            value.pack(anchor='w',padx=15)
            note=label(card,'Waiting for observations',8,MUTED)
            note.pack(anchor='w',padx=15,pady=(6,12))
            self.card_values.append(value)
            self.card_notes.append(note)
        self.chart_frame=tk.Frame(self.analytics,bg=PANEL,highlightbackground=BORDER,highlightthickness=1)
        self.chart_frame.pack(fill='x',pady=(0,16))
        chart_header=tk.Frame(self.chart_frame,bg=PANEL)
        chart_header.pack(fill='x',padx=18,pady=(14,0))
        self.chart_title=label(chart_header,'Traffic over time',12,bold=True)
        self.chart_title.pack(side='left')
        label(chart_header,'● Download',9,BLUE).pack(side='right',padx=12)
        label(chart_header,'● Upload',9,PURPLE).pack(side='right')
        self.chart=Chart(self.chart_frame)
        self.chart.pack(fill='x',padx=8,pady=(0,4))
        self.app_frame=tk.Frame(self.analytics,bg=PANEL,highlightbackground=BORDER,highlightthickness=1)
        self.app_frame.pack(fill='both',expand=True)
        app_header=tk.Frame(self.app_frame,bg=PANEL)
        app_header.pack(fill='x',padx=18,pady=(14,8))
        label(app_header,'Application usage',12,bold=True).pack(side='left')
        search=tk.Entry(app_header,textvariable=self.search,bg='#1c293c',fg=TEXT,insertbackground=TEXT,
                        relief='flat',font=(FONT,10),width=22)
        search.pack(side='right',ipady=6,padx=(8,0))
        label(app_header,'Search',9,MUTED).pack(side='right')
        self.app_caption=label(self.app_frame,'All interfaces · TCP + UDP · grouped by executable · double-click to inspect',9,MUTED)
        self.app_caption.pack(anchor='w',padx=18,pady=(0,12))
        self.apps=table(self.app_frame,['Downloaded','Uploaded','Total','Share','Processes'],[105,100,105,70,80],height=5)
        self.apps.heading('Share',text='App share')
        self.apps.bind('<Double-1>',lambda _:self.open_selected())
        self.apps.bind('<Return>',lambda _:self.open_selected())
        for col in ['#0','Downloaded','Uploaded','Total','Share','Processes']:
            self.apps.heading(col,command=lambda c=col:self.sort_apps(c))
        self.empty_label=label(self.app_frame,'Waiting for application traffic…',10,MUTED)
        self.empty_label.pack(fill='x',padx=15,pady=9)
        self.foot=label(body,'',9,MUTED,anchor='w')
        self.foot.pack(fill='x',pady=(12,0))
        self.interface_page=tk.Frame(self.content,bg=BG)
        self.settings_page=tk.Frame(self.content,bg=BG)
        self.sites_page=tk.Frame(self.content,bg=BG)
        self.build_sites()
        self.build_interfaces()
        self.build_settings()
        self.navigate('Overview')

    def navigate(self,name):
        self.page=name
        for n,b in self.nav.items():
            b.configure(bg='#20344e' if n==name else SIDE,fg=TEXT if n==name else MUTED)
        self.title_label.configure(text=name)
        self.subtitle.configure(text={'Overview':'Know where your data goes.',
            'Applications':'Find the apps behind your consumption.',
            'Sites':'See which sites use your data, through Clash Verge.','Interfaces':'Choose the network path to measure.',
            'Settings':'Local history, transparent measurements.'}[name])
        for p in (self.analytics,self.interface_page,self.settings_page,self.sites_page):
            p.pack_forget()
        page={'Interfaces':self.interface_page,'Settings':self.settings_page,'Sites':self.sites_page}.get(name,self.analytics)
        page.pack(fill='both',expand=True)
        if name in ('Overview','Applications'):
            self.chart_frame.pack_forget()
            if name=='Overview':
                self.chart_frame.pack(fill='x',pady=(0,16),before=self.app_frame)
        self.refresh(force=True,schedule=False)

    def build_sites(self):
        frame=tk.Frame(self.sites_page,bg=PANEL,highlightbackground=BORDER,highlightthickness=1)
        frame.pack(fill='both',expand=True)
        head=tk.Frame(frame,bg=PANEL)
        head.pack(fill='x',padx=18,pady=(14,8))
        label(head,'Site usage',12,bold=True).pack(side='left')
        search=tk.Entry(head,textvariable=self.site_search,bg='#1c293c',fg=TEXT,insertbackground=TEXT,
                        relief='flat',font=(FONT,10),width=22)
        search.pack(side='right',ipady=6,padx=(8,0))
        label(head,'Search',9,MUTED).pack(side='right')
        self.site_status=label(frame,'Looking for Clash Verge…',9,MUTED,anchor='w',justify='left',wraplength=900)
        self.site_status.pack(fill='x',padx=18,pady=(0,12))
        label(frame,'Sites come from Clash Verge: traffic that passes through it (all apps in TUN mode). '
              'Site and app totals measure different layers; do not add them together.',9,MUTED,
              anchor='w',justify='left',wraplength=900).pack(side='bottom',fill='x',padx=18,pady=(4,12))
        columns=['Downloaded','Uploaded','Total','Share','Route','Top app','Hosts']
        self.sites=table(frame,columns,[100,95,100,65,190,140,60],height=12)
        self.sites.heading('#0',text='Site',anchor='w')
        for col in ['#0']+columns:
            self.sites.heading(col,command=lambda c=col:self.sort_sites(c))
        self.sites.bind('<Double-1>',lambda _:self.open_site())
        self.sites.bind('<Return>',lambda _:self.open_site())
        self.site_empty=label(frame,'Waiting for site traffic…',10,MUTED)
        self.site_empty.pack(fill='x',padx=15,pady=9)

    def sort_sites(self,col):
        if self.site_sort==col:
            self.site_reverse=not self.site_reverse
        else:
            self.site_sort,self.site_reverse=col,col not in ('#0','Route','Top app')
        self.render_sites()

    @staticmethod
    def top_of(counts):
        """The biggest entry by bytes, with how many others there are: 'Proxy · IPRoyal-JP +1'."""
        if not counts:
            return '—'
        top=max(counts,key=counts.get)
        return top+(' +%d' % (len(counts)-1) if len(counts)>1 else '')

    def render_sites(self):
        if not hasattr(self,'sites'):
            return
        clash=self.collector.latest.get('clash',{}) if hasattr(self,'collector') else {}
        if clash.get('connected'):
            self.site_status.configure(text='Clash Verge connected (mihomo %s) · grouped by site · '
                "Clash's own relay hops are left out · double-click a site to inspect" % (clash.get('version') or '?'),fg=MUTED)
        else:
            self.site_status.configure(text=clash.get('error') or 'Looking for Clash Verge…',fg=AMBER)
        selection=self.sites.selection()
        previous=selection[0] if selection else None
        rows=self.result.get('sites',[]) if self.result else []
        total=sum(r['rx']+r['tx'] for r in rows)
        text=self.site_search.get().casefold()
        if text:
            rows=[r for r in rows if text in r['site'].casefold() or any(text in a.casefold() for a in r['apps'])]
        key={'#0':lambda r:r['site'],'Downloaded':lambda r:r['rx'],'Uploaded':lambda r:r['tx'],
            'Total':lambda r:r['rx']+r['tx'],'Share':lambda r:r['rx']+r['tx'],
            'Route':lambda r:self.top_of(r['routes']).casefold(),'Top app':lambda r:self.top_of(r['apps']).casefold(),
            'Hosts':lambda r:r['hosts']}[self.site_sort]
        rows=sorted(rows,key=key,reverse=self.site_reverse)
        existing,keep=set(self.sites.get_children()),set()
        for index,row in enumerate(rows):
            iid=row['site']
            keep.add(iid)
            share=(row['rx']+row['tx'])/total*100 if total else 0
            values=(fb(row['rx']),fb(row['tx']),fb(row['rx']+row['tx']),f'{share:.1f}%',
                    self.top_of(row['routes']),self.top_of(row['apps']),row['hosts'])
            if iid in existing:
                self.sites.item(iid,text='  '+iid,values=values)
                self.sites.move(iid,'',index)
            else:
                self.sites.insert('',index,iid=iid,text='  '+iid,values=values)
        for iid in existing-keep:
            self.sites.delete(iid)
        if previous in keep:
            self.sites.selection_set(previous)
        if rows:
            self.site_empty.pack_forget()
        else:
            self.site_empty.configure(text='No sites match your search.' if text else 'No site traffic recorded in this period.')
            self.site_empty.pack(fill='x',padx=15,pady=10)

    def open_site(self):
        selection=self.sites.selection()
        if selection and self.result:
            row=next((r for r in self.result.get('sites',[]) if r['site']==selection[0]),None)
            if row:
                SiteDetail(self,row)

    def build_interfaces(self):
        page=self.interface_page
        intro=tk.Frame(page,bg=PANEL,highlightbackground=BORDER,highlightthickness=1)
        intro.pack(fill='x',pady=(0,18))
        label(intro,'Adapter totals',13,bold=True).pack(anchor='w',padx=20,pady=(18,8))
        label(intro,'Automatic uses the current IPv4 default route. Select specific adapters below to compare or combine them.',
              10,MUTED,wraplength=780,justify='left').pack(anchor='w',padx=20,pady=(0,8))
        label(intro,'VPN and physical adapters can carry the same traffic. Combining both can double-count it.\nApplication analytics always cover all interfaces and use separate TCP/UDP measurements.',
              10,AMBER,wraplength=780,justify='left').pack(anchor='w',padx=20,pady=(0,18))
        choices=tk.Frame(page,bg=BG)
        choices.pack(fill='x',pady=(0,12))
        button(choices,'Automatic (default route)',self.auto_interface,True).pack(side='left',padx=(0,12))
        button(choices,'Use selected adapters',self.use_interfaces).pack(side='left')
        self.interface_selection=label(choices,'',9,MUTED)
        self.interface_selection.pack(side='right')
        label(page,'Ctrl-click to select multiple adapters, then choose “Use selected adapters”.',9,MUTED).pack(anchor='w',pady=(0,10))
        self.ifaces=table(page,['Interface','State','Download / s','Upload / s','Period total'],[220,90,135,135,135],height=12,first=False)
        self.ifaces.configure(selectmode='extended')

    def auto_interface(self):
        self.settings['interfaces']=[]
        self.persist_settings()
        self.changed()

    def use_interfaces(self):
        names=[self.ifaces.item(i,'values')[0] for i in self.ifaces.selection()]
        if names:
            self.settings['interfaces']=names
            self.persist_settings()
            self.changed()

    def build_settings(self):
        outer=self.settings_page
        canvas=tk.Canvas(outer,bg=BG,highlightthickness=0)
        scroll=ttk.Scrollbar(outer,orient='vertical',command=canvas.yview)
        canvas.configure(yscrollcommand=scroll.set)
        canvas.pack(side='left',fill='both',expand=True)
        scroll.pack(side='right',fill='y')
        page=tk.Frame(canvas,bg=BG)
        item=canvas.create_window((0,0),window=page,anchor='nw')
        page.bind('<Configure>',lambda _:canvas.configure(scrollregion=canvas.bbox('all')))
        canvas.bind('<Configure>',lambda e:canvas.itemconfigure(item,width=e.width))
        self.root.bind('<MouseWheel>',lambda e:canvas.yview_scroll(-int(e.delta/120),'units') if self.page=='Settings' else None,add='+')
        panel=tk.Frame(page,bg=PANEL,highlightbackground=BORDER,highlightthickness=1)
        panel.pack(fill='x',pady=(0,16))
        label(panel,'Collection & storage',14,bold=True).pack(anchor='w',padx=22,pady=(18,12))
        self.exclude_loopback=tk.BooleanVar(value=self.settings['exclude_loopback'])
        self.public_only=tk.BooleanVar(value=self.settings['public_only'])
        self.minimize_tray=tk.BooleanVar(value=self.settings['minimize_to_tray'])
        for title,var in [('Exclude loopback from application traffic',self.exclude_loopback),
                          ('Count only public remote IPs for application traffic',self.public_only),
                          ('Keep monitoring in the tray when the window is closed',self.minimize_tray)]:
            tk.Checkbutton(panel,text=title,variable=var,bg=PANEL,fg=TEXT,selectcolor='#26374e',
                activebackground=PANEL,activeforeground=TEXT,font=(FONT,10),anchor='w',
                command=self.apply_settings).pack(anchor='w',padx=22,pady=6)
        row=tk.Frame(panel,bg=PANEL)
        row.pack(fill='x',padx=22,pady=12)
        label(row,'Keep history for',10,MUTED).pack(side='left')
        self.retention=tk.StringVar(value=str(self.settings['retention_days']))
        retention=ttk.Combobox(row,textvariable=self.retention,values=['7','30','90','180','365'],state='readonly',width=6)
        retention.pack(side='left',padx=12)
        retention.bind('<<ComboboxSelected>>',lambda _:self.apply_settings())
        label(row,'days. Cleanup runs at startup and hourly.',9,MUTED).pack(side='left')
        label(panel,'Filters affect future collection; existing history keeps its original scope.',9,AMBER).pack(anchor='w',padx=22,pady=(0,18))
        info=tk.Frame(page,bg=PANEL,highlightbackground=BORDER,highlightthickness=1)
        info.pack(fill='x',pady=(0,16))
        label(info,'How to read your data',14,bold=True).pack(anchor='w',padx=22,pady=(18,10))
        text=('• Adapter speeds are sampled once per second. Units are binary (1 KiB = 1,024 bytes).\n'
              '• App bytes use Windows ETW for TCP/UDP over IPv4/IPv6; administrator access is usually required.\n'
              '• Adapter and app totals measure different layers; they are never forced to match.\n'
              '• App destinations are remote IPs and ports. The Sites page names sites from Clash Verge.\n'
              '• History exists only while TrafficTracker runs. Blank chart regions mean no observations.\n'
              '• History uses minute buckets. Last hour starts at that minute; real-time covers 60 seconds.\n'
              '• Processes sharing an executable are grouped; details retain PID and creation time.\n'
              '• Sites: only traffic through Clash Verge; bytes of very short connections can be missed.\n'
              '• No packet contents, DNS lookups, cloud uploads, services, or traffic restrictions.')
        label(info,text,10,MUTED,justify='left',wraplength=850).pack(anchor='w',padx=22,pady=(0,18))
        actions=tk.Frame(page,bg=BG)
        actions.pack(fill='x')
        self.pause_button=button(actions,'Pause collection',self.toggle_pause)
        self.pause_button.pack(side='left',padx=(0,12))
        button(actions,'Open data folder',lambda:os.startfile(str(self.directory))).pack(side='left',padx=(0,12))
        button(actions,'Save diagnostics',self.save_diagnostics).pack(side='left')
        label(page,str(self.directory),9,MUTED,wraplength=860,justify='left').pack(anchor='w',pady=14)
        button(page,'Exit TrafficTracker',self.quit).pack(anchor='w',pady=5)

    def persist_settings(self):
        try:
            save_settings(self.directory,self.settings)
        except OSError as exc:
            messagebox.showerror('Settings could not be saved',str(exc),parent=self.root)

    def apply_settings(self):
        self.settings.update(exclude_loopback=self.exclude_loopback.get(),public_only=self.public_only.get(),
            minimize_to_tray=self.minimize_tray.get(),retention_days=int(self.retention.get()))
        self.persist_settings()

    def toggle_pause(self):
        self.collector.paused=not self.collector.paused
        self.pause_button.configure(text='Resume collection' if self.collector.paused else 'Pause collection')
        self.refresh(force=True,schedule=False)

    def selected_names(self):
        if self.settings['interfaces']:
            return self.settings['interfaces']
        route=self.collector.latest.get('default_interface') if hasattr(self,'collector') else None
        return [route] if route else ['[no default route]']

    def changed(self):
        self.result=None
        self.request_time=0
        self.chart.set([])
        self.refresh(force=True,schedule=False)

    def refresh(self,force=False,schedule=True):
        if self.closed or not hasattr(self,'collector'):
            return
        try:
            latest=self.collector.latest
            names=self.selected_names()
            health=latest.get('health',{})
            if latest.get('fatal'):
                banner='Monitoring stopped: '+latest['fatal']
            elif latest.get('storage_error'):
                banner=latest['storage_error']
            elif self.collector.paused:
                banner='Collection paused. Saved history remains available.'
            elif not health.get('running'):
                banner=('Application tracking off · Adapter totals continue. '
                        + health.get('error','Starting network monitoring…'))
            elif health.get('lost') or health.get('decode_errors') or latest.get('overflow') or latest.get('dropped_records'):
                banner='Capture gaps detected. Application detail may be incomplete; see diagnostics.'
            else:
                banner='Application tracking active · Local capture · No packet contents stored'
            self.banner_text.configure(text=banner,fg=GREEN if health.get('running') else AMBER)
            if not health.get('running') and not is_admin():
                self.admin_button.pack(side='right',padx=9,pady=7)
            else:
                self.admin_button.pack_forget()
            self.live_dot.configure(text='● Paused' if self.collector.paused else '● Monitoring locally',
                                    fg=AMBER if self.collector.paused else GREEN)
            interfaces=latest.get('interfaces',{})
            rx=sum(interfaces.get(n,{}).get('rx',0) for n in names)
            tx=sum(interfaces.get(n,{}).get('tx',0) for n in names)
            self.card_values[0].configure(text=fb(rx,True))
            self.card_values[1].configure(text=fb(tx,True))
            scope=', '.join(names)
            for note in self.card_notes[:2]:
                note.configure(text=scope if len(scope)<27 else scope[:24]+'…')
            if time.monotonic()-self.request_time>2 or force:
                self.collector.request(self.period.get(),names)
                self.request_time=time.monotonic()
            while True:
                try:
                    result=self.collector.results.get_nowait()
                    if result['period']==self.period.get() and result['selected']==tuple(names):
                        self.result=result
                        self.render_result()
                except queue.Empty:
                    break
            if self.period.get()=='Real-time':
                points=[(ts,sum(adapters.get(n,(0,0))[0] for n in names),
                         sum(adapters.get(n,(0,0))[1] for n in names))
                        for ts,adapters,elapsed in latest.get('history',[])]
                self.chart_title.configure(text='Live traffic · last 120 seconds')
                self.chart.set(points[-120:])
            self.render_interfaces()
            self.interface_selection.configure(text='Automatic' if not self.settings['interfaces'] else 'Custom selection')
            coverage=self.result.get('coverage',{}) if self.result else {}
            first=coverage.get('first')
            observed='History since '+dt.datetime.fromtimestamp(first).strftime('%b %d, %H:%M') if first else 'Starting history…'
            self.foot.configure(text=scope+' · '+observed+' · Recorded only while running')
            while not self.tray_events.empty():
                action=self.tray_events.get_nowait()
                self.show() if action=='show' else self.show_tray_menu()
        except Exception:
            self.ui_errors+=1
            logging.exception('UI refresh failed')
        if schedule and not self.closed:
            self.root.after(500,self.refresh)

    def render_result(self):
        result=self.result
        names=self.selected_names()
        observed=[r for r in result['adapters'] if r['name'] in names]
        total=sum(r['rx']+r['tx'] for r in observed)
        self.card_values[2].configure(text=fb(total) if observed else '—')
        self.card_notes[2].configure(text=self.period.get()+' · selected adapter(s)')
        self.card_values[3].configure(text=str(len(result['apps'])))
        self.card_notes[3].configure(text='All interfaces · '+self.period.get())
        if self.period.get()!='Real-time':
            start,end,width=result['start'],result['end'],result['width']
            values={r['ts']:(r['rx'],r['tx']) for r in result['trend']}
            points=[(ts,*values.get(ts,(None,None))) for ts in range(int(start)//width*width,int(end)+1,width)]
            self.chart_title.configure(text='Traffic history · bytes per %s' % ('minute' if width==60 else str(width//60)+' minutes'))
            self.chart.set(points,True)
        self.render_apps()
        self.render_sites()

    def sort_apps(self,col):
        if self.sort_col==col:
            self.sort_reverse=not self.sort_reverse
        else:
            self.sort_col,self.sort_reverse=col,col!='#0'
        self.render_apps()

    def render_apps(self):
        if not hasattr(self,'apps'):
            return
        selection=self.apps.selection()
        previous=selection[0] if selection else None
        rows=self.result['apps'] if self.result else []
        total=sum(r['rx']+r['tx'] for r in rows)
        text=self.search.get().casefold()
        rows=[r for r in rows if text in r['name'].casefold() or text in r['path'].casefold()]
        key={'#0':lambda r:r['name'].casefold(),'Downloaded':lambda r:r['rx'],
            'Uploaded':lambda r:r['tx'],'Total':lambda r:r['rx']+r['tx'],
            'Share':lambda r:r['rx']+r['tx'],'Processes':lambda r:r['processes']}[self.sort_col]
        rows=sorted(rows,key=key,reverse=self.sort_reverse)
        existing,keep=set(self.apps.get_children()),set()
        for index,row in enumerate(rows):
            app=row['id']
            keep.add(app)
            share=(row['rx']+row['tx'])/total*100 if total else 0
            values=(fb(row['rx']),fb(row['tx']),fb(row['rx']+row['tx']),f'{share:.1f}%',row['processes'])
            if app not in self.icons:
                self.icons[app]=None
                if len(self.icons)<500:
                    try:
                        raw=icon_ppm(row['path'])
                        if raw:
                            self.icons[app]=tk.PhotoImage(data=raw,format='PPM')
                    except Exception:
                        pass
            options=dict(text='  '+row['name'],values=values)
            if self.icons.get(app):
                options['image']=self.icons[app]
            if app in existing:
                self.apps.item(app,**options)
                self.apps.move(app,'',index)
            else:
                self.apps.insert('',index,iid=app,**options)
        for iid in existing-keep:
            self.apps.delete(iid)
        if previous in keep:
            self.apps.selection_set(previous)
        if rows:
            self.empty_label.pack_forget()
        else:
            health=self.collector.latest.get('health',{}) if hasattr(self,'collector') else {}
            message=('No applications match your search.' if text else 'No app traffic recorded in this period.'
                if health.get('running') else 'Enable application tracking above to start recording per-app usage.')
            self.empty_label.configure(text=message)
            self.empty_label.pack(fill='x',padx=15,pady=10)

    def render_interfaces(self):
        if self.page!='Interfaces':
            return
        latest=self.collector.latest.get('interfaces',{})
        saved={r['name']:r for r in self.result['adapters']} if self.result else {}
        names=sorted(set(latest)|set(saved))
        for iid in self.ifaces.get_children():
            if iid not in names:
                self.ifaces.delete(iid)
        for name in names:
            current,history=latest.get(name,{}),saved.get(name,{})
            values=(name,'Connected' if current.get('up') else 'Offline',fb(current.get('rx',0),True),
                    fb(current.get('tx',0),True),fb(history.get('rx',0)+history.get('tx',0)))
            if self.ifaces.exists(name):
                self.ifaces.item(name,values=values)
            else:
                self.ifaces.insert('',tk.END,iid=name,values=values)

    def open_selected(self):
        selection=self.apps.selection()
        if selection and self.result:
            app=next((r for r in self.result['apps'] if r['id']==selection[0]),None)
            if app:
                Detail(self,app)

    def enable_tracking(self):
        if elevate(self.directory, getattr(self.args,'tray',False)):
            self.quit()
        else:
            messagebox.showinfo('Application tracking','Administrator mode was not started. Adapter monitoring continues.',parent=self.root)

    def export(self):
        if not self.result:
            return
        path=filedialog.asksaveasfilename(parent=self.root,title='Export application and adapter usage',
            defaultextension='.csv',initialfile='TrafficTracker-'+self.period.get().replace(' ','-')+'.csv',
            filetypes=[('CSV','*.csv')])
        if path:
            try:
                self.write_export(path)
            except OSError as exc:
                messagebox.showerror('Export failed',str(exc),parent=self.root)

    def write_export(self,path):
        def safe(value):
            value=str(value)
            return "'"+value if value.lstrip().startswith(('=','+','-','@')) else value
        with open(path,'w',newline='',encoding='utf-8-sig') as stream:
            writer=csv.writer(stream)
            writer.writerow(['source','period','start_local','end_local','name','executable_path',
                             'download_bytes','upload_bytes','total_bytes','share_of_app_bytes_percent'])
            result=self.result
            total=sum(r['rx']+r['tx'] for r in result['apps'])
            bounds=[dt.datetime.fromtimestamp(result[k]).isoformat(timespec='seconds') for k in ('start','end')]
            for row in result['apps']:
                writer.writerow(['ETW_all_interfaces',result['period'],*bounds,safe(row['name']),safe(row['path']),
                    row['rx'],row['tx'],row['rx']+row['tx'],round((row['rx']+row['tx'])/total*100,3) if total else 0])
            for row in result['adapters']:
                writer.writerow(['adapter',result['period'],*bounds,safe(row['name']),'',row['rx'],row['tx'],row['rx']+row['tx'],''])
            for row in result.get('sites',[]):
                writer.writerow(['clash_site',result['period'],*bounds,safe(row['site']),'',row['rx'],row['tx'],row['rx']+row['tx'],''])

    def diagnostics(self):
        return dict(version=VERSION,admin=is_admin(),data_directory=str(self.directory),
            etw=self.collector.latest.get('health',{}),storage_error=self.collector.storage_error,
            destination_overflow=self.collector.overflow,sampling_gaps=self.collector.gaps,
            write_failures=self.collector.write_failures,dropped_history_records=self.collector.dropped_records,
            default_interface=self.collector.latest.get('default_interface'),settings=dict(self.settings),
            clash=self.collector.latest.get('clash',{}),
            database_integrity=self.store.db.execute('PRAGMA quick_check').fetchone()[0],
            coverage=self.store.coverage(),sampler_alive=self.collector.is_alive(),
            tray_available=bool(self.tray and getattr(self.tray,'available',False)),
            tray_requested=bool(getattr(self.args,'tray',False)),
            tray_start_hidden=self.tray_start_hidden,
            tray_error=getattr(self.tray,'error',''),ui_errors=self.ui_errors)

    def save_diagnostics(self):
        path=filedialog.asksaveasfilename(parent=self.root,title='Save diagnostics',defaultextension='.json',
            initialfile='TrafficTracker-diagnostics.json',filetypes=[('JSON','*.json')])
        if path:
            try:
                Path(path).write_text(json.dumps(self.diagnostics(),indent=2),encoding='utf-8')
            except OSError as exc:
                messagebox.showerror('Could not save diagnostics',str(exc),parent=self.root)

    def ui_test(self):
        self.tested_periods=[]
        try:
            for name in ('Interfaces','Settings','Sites','Applications','Overview'):
                self.navigate(name)
                self.root.update_idletasks()
            self.test_period(0)
        except Exception as exc:
            Path(self.args.ui_test).write_text(json.dumps({'ok':False,'error':str(exc)}))
            self.quit()

    def test_period(self,index):
        if index>=len(PERIODS):
            self.period.set('Today')
            self.changed()
            self.root.after(2200,self.finish_ui_test)
            return
        period=PERIODS[index]
        self.period.set(period)
        self.changed()
        def check():
            if self.result and self.result['period']==period:
                self.tested_periods.append(period)
            else:
                self.ui_errors+=1
            self.test_period(index+1)
        self.root.after(2200,check)

    def finish_ui_test(self):
        report=self.diagnostics()
        report['ok']=self.collector.is_alive() and not self.collector.storage_error and not self.ui_errors
        report['pages_tested']=['Overview','Applications','Sites','Interfaces','Settings']
        report['periods_tested']=self.tested_periods
        if self.tray and getattr(self.tray,'available',False):
            self.close_window()
            report['tray_hide_tested']=self.root.state()=='withdrawn'
            self.show()
        if self.result:
            self.write_export(str(Path(self.args.ui_test).with_suffix('.csv')))
            if self.apps.get_children():
                self.apps.selection_set(self.apps.get_children()[0])
                self.open_selected()
                self.root.update_idletasks()
                for window in self.dialogs[:]:
                    window.close()
                report['detail_tested']=True
        Path(self.args.ui_test).write_text(json.dumps(report,indent=2),encoding='utf-8')
        if self.args.exit_after is None:
            self.root.after(200,self.quit)

    def show(self):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def show_tray_menu(self):
        self.show()
        menu=tk.Menu(self.root,tearoff=False,bg=PANEL,fg=TEXT)
        menu.add_command(label='Open TrafficTracker',command=self.show)
        menu.add_command(label='Resume collection' if self.collector.paused else 'Pause collection',command=self.toggle_pause)
        menu.add_separator()
        menu.add_command(label='Exit',command=self.quit)
        try:
            menu.tk_popup(self.root.winfo_pointerx(),self.root.winfo_pointery())
        finally:
            menu.grab_release()

    def close_window(self):
        if self.settings['minimize_to_tray'] and self.tray and getattr(self.tray,'available',False):
            self.root.withdraw()
        else:
            self.quit()

    def quit(self):
        if self.closed:
            return
        self.closed=True
        for detail in self.dialogs[:]:
            detail.close()
        self.collector.stop()
        if self.tray:
            self.tray.stop()
        self.store.close()
        self.root.destroy()


class Detail:
    def __init__(self,app,row):
        self.app,self.row,self.period=app,row,app.period.get()
        self.window=tk.Toplevel(app.root)
        self.window.title(row['name']+' — TrafficTracker')
        self.window.geometry('1000x760')
        self.window.minsize(850,650)
        self.window.configure(bg=BG)
        self.window.protocol('WM_DELETE_WINDOW',self.close)
        app.dialogs.append(self)
        head=tk.Frame(self.window,bg=BG)
        head.pack(fill='x',padx=24,pady=(22,12))
        label(head,row['name'],23,bold=True).pack(anchor='w')
        path=row['path'] or 'Executable path unavailable (exited or protected process)'
        label(head,path,9,MUTED,wraplength=920,justify='left').pack(anchor='w',pady=6)
        action=tk.Frame(head,bg=BG)
        action.pack(fill='x')
        if row['path']:
            button(action,'Copy path',self.copy_path).pack(side='left',padx=(0,10))
            button(action,'Open containing folder',self.open_folder).pack(side='left')
        label(action,self.period+' · all interfaces',10,MUTED).pack(side='right')
        self.summary=label(self.window,'',13,bold=True)
        self.summary.pack(anchor='w',padx=24,pady=(0,12))
        self.chart=Chart(self.window,height=170)
        self.chart.pack(fill='x',padx=24,pady=(0,12))
        notebook=ttk.Notebook(self.window)
        notebook.pack(fill='both',expand=True,padx=24,pady=(0,12))
        destinations,processes=tk.Frame(notebook,bg=PANEL),tk.Frame(notebook,bg=PANEL)
        notebook.add(destinations,text='Destinations')
        notebook.add(processes,text='Processes')
        self.destinations=table(destinations,['Remote IP','Port','Protocol','Scope','Downloaded','Uploaded'],
                                  [270,65,75,90,110,110],height=7,first=False)
        self.processes=table(processes,['PID','Process created (local)','Downloaded','Uploaded'],[100,280,140,140],height=7,first=False)
        label(self.window,'Remote IPs do not identify a website. Proxies may hide the final destination. Top 500 endpoints.',
              9,MUTED).pack(anchor='w',padx=24,pady=(0,16))
        self.closed,self.timer=False,None
        self.refresh()

    def copy_path(self):
        self.window.clipboard_clear()
        self.window.clipboard_append(self.row['path'])

    def open_folder(self):
        folder=Path(self.row['path']).parent
        if folder.is_dir():
            os.startfile(str(folder))

    def refresh(self):
        if self.closed:
            return
        start,end=period_bounds(self.period)
        appid=self.row['id']
        if self.period=='Real-time':
            process_map,dest_map,rates={},{},{}
            for ts,app,process,pid,remote,port,proto,rx,tx in list(self.app.collector.live):
                if app!=appid or ts<start:
                    continue
                p=process_map.setdefault(process,dict(pid=pid,process=process,rx=0,tx=0))
                p['rx']+=rx
                p['tx']+=tx
                d=dest_map.setdefault((remote,port,proto),dict(remote=remote,port=port,protocol=proto,rx=0,tx=0))
                d['rx']+=rx
                d['tx']+=tx
                r=rates.setdefault(ts,[0,0])
                r[0]+=rx
                r[1]+=tx
            processes,remotes=list(process_map.values()),list(dest_map.values())
            self.chart.set([(ts,*rates.get(ts,(0,0))) for ts in range(int(start),int(end))])
        else:
            processes,remotes=self.app.store.query_details(appid,start,end)
            trend,width=self.app.store.trend(start,end,app=appid)
            values={r['ts']:(r['rx'],r['tx']) for r in trend}
            self.chart.set([(ts,*values.get(ts,(None,None))) for ts in range(int(start)//width*width,int(end)+1,width)],True)
        rx,tx=sum(p['rx'] for p in processes),sum(p['tx'] for p in processes)
        self.summary.configure(text='↓ '+fb(rx)+' downloaded     ↑ '+fb(tx)+' uploaded     '+str(len(processes))+' process identities')
        for view in (self.processes,self.destinations):
            if view.get_children():
                view.delete(*view.get_children())
        for p in sorted(processes,key=lambda r:r['rx']+r['tx'],reverse=True):
            try:
                created=dt.datetime.fromtimestamp(float(p['process'].split(':')[1])).strftime('%Y-%m-%d %H:%M:%S')
            except (ValueError,IndexError):
                created='Unavailable (process exited)'
            self.processes.insert('',tk.END,values=(p['pid'],created,fb(p['rx']),fb(p['tx'])))
        for r in sorted(remotes,key=lambda r:r['rx']+r['tx'],reverse=True)[:500]:
            try:
                scope='Public' if ipaddress.ip_address(r['remote']).is_global else 'Local / private'
            except ValueError:
                scope='Unavailable'
            self.destinations.insert('',tk.END,values=(r['remote'],r['port'],r['protocol'],scope,fb(r['rx']),fb(r['tx'])))
        self.timer=self.window.after(3000,self.refresh)

    def close(self):
        self.closed=True
        if self.timer:
            self.window.after_cancel(self.timer)
        if self in self.app.dialogs:
            self.app.dialogs.remove(self)
        self.window.destroy()


class SiteDetail:
    """One site: traffic chart, and its hosts, apps and routes for the chosen period."""
    def __init__(self,app,row):
        self.app,self.site,self.period=app,row['site'],app.period.get()
        self.window=tk.Toplevel(app.root)
        self.window.title(self.site+' — TrafficTracker')
        self.window.geometry('1000x760')
        self.window.minsize(850,650)
        self.window.configure(bg=BG)
        self.window.protocol('WM_DELETE_WINDOW',self.close)
        app.dialogs.append(self)
        head=tk.Frame(self.window,bg=BG)
        head.pack(fill='x',padx=24,pady=(22,12))
        label(head,self.site,23,bold=True).pack(anchor='w')
        label(head,self.period+' · through Clash Verge',10,MUTED).pack(anchor='w',pady=6)
        self.summary=label(self.window,'',13,bold=True)
        self.summary.pack(anchor='w',padx=24,pady=(0,12))
        self.chart=Chart(self.window,height=170)
        self.chart.pack(fill='x',padx=24,pady=(0,12))
        notebook=ttk.Notebook(self.window)
        notebook.pack(fill='both',expand=True,padx=24,pady=(0,16))
        self.views={}
        for key,title in (('host','Hosts'),('app','Apps'),('route','Routes')):
            frame=tk.Frame(notebook,bg=PANEL)
            notebook.add(frame,text=title)
            self.views[key]=table(frame,[title[:-1],'Downloaded','Uploaded','Total'],[420,130,130,130],height=8,first=False)
        self.closed,self.timer=False,None
        self.refresh()

    def refresh(self):
        if self.closed:
            return
        start,end=period_bounds(self.period)
        if self.period=='Real-time':
            parts={k:{} for k in self.views}
            rates={}
            for ts,site,host,appname,route,rx,tx in list(self.app.collector.live_sites):
                if site!=self.site or ts<start:
                    continue
                for key,name in (('host',host),('app',appname),('route',route)):
                    d=parts[key].setdefault(name,dict(name=name,rx=0,tx=0))
                    d['rx']+=rx
                    d['tx']+=tx
                r=rates.setdefault(int(ts),[0,0])
                r[0]+=rx
                r[1]+=tx
            parts={k:list(v.values()) for k,v in parts.items()}
            self.chart.set([(ts,*rates.get(ts,(0,0))) for ts in range(int(start),int(end))])
        else:
            parts=self.app.store.query_site_details(self.site,start,end)
            trend,width=self.app.store.site_trend(self.site,start,end)
            values={r['ts']:(r['rx'],r['tx']) for r in trend}
            self.chart.set([(ts,*values.get(ts,(None,None))) for ts in range(int(start)//width*width,int(end)+1,width)],True)
        rx,tx=sum(p['rx'] for p in parts['route']),sum(p['tx'] for p in parts['route'])
        self.summary.configure(text='↓ '+fb(rx)+' downloaded     ↑ '+fb(tx)+' uploaded     '
            +'%d host%s · %d app%s' % (len(parts['host']),'' if len(parts['host'])==1 else 's',
                                       len(parts['app']),'' if len(parts['app'])==1 else 's'))
        for key,view in self.views.items():
            if view.get_children():
                view.delete(*view.get_children())
            for p in sorted(parts[key],key=lambda r:r['rx']+r['tx'],reverse=True)[:500]:
                view.insert('',tk.END,values=(p['name'],fb(p['rx']),fb(p['tx']),fb(p['rx']+p['tx'])))
        self.timer=self.window.after(3000,self.refresh)

    def close(self):
        self.closed=True
        if self.timer:
            self.window.after_cancel(self.timer)
        if self in self.app.dialogs:
            self.app.dialogs.remove(self)
        self.window.destroy()

#!/usr/bin/env python3
import sys, json, os, io, random
S="/tmp/fake4.json"; st=json.load(open(S)) if os.path.exists(S) else {"off":0,"in":True,"detail":None}
def save(): json.dump(st,open(S,"w"))
P="com.fake.accounts"; ROW=300; N=12; TOP=200; BOT=2200; H=2340; MAXOFF=N*ROW-(BOT-TOP)
def n(text,b,click=True,scroll=False,cls="android.view.View"):
    return '<node class="%s" package="%s" text="" content-desc="%s" resource-id="" clickable="%s" scrollable="%s" enabled="true" focusable="false" selected="false" bounds="[%d,%d][%d,%d]"/>'%(cls,P,text.replace("\n","&#10;"),str(click).lower(),str(scroll).lower(),*b)
a=sys.argv[1:]
if a[0]=="-s": a=a[2:]
c=a[0]
def rowpos(i): return TOP+i*ROW-st["off"]
if c=="devices": print("List of devices attached\nS\tdevice")
elif c=="shell":
    s=a[1:]
    if s[0]=="uiautomator":
        if st["detail"] is not None:
            xml=n("Detail %d"%st["detail"],(0,80,1080,160),False)+n("Statement for customer %d"%st["detail"],(0,300,1080,400),False)
        else:
            xml=n("Customers",(0,80,1080,160),False)+n("list",(0,TOP,1080,BOT),False,True)
            for i in range(N):
                y=rowpos(i)
                if y>=TOP-10 and y+ROW<=BOT+10: xml+=n("Customer %d\n%d00"%(i,i+1),(30,y+10,1050,y+ROW-10))
        open("/tmp/fake4.xml","w").write('<?xml version="1.0"?><hierarchy>'+xml+'</hierarchy>')
    elif s[0]=="monkey": st["in"]=True; save()
    elif s[0]=="am": st["off"]=0; st["detail"]=None; save()
    elif s[0]=="input" and s[1]=="swipe":
        d=int(s[3])-int(s[5]); st["off"]=max(0,min(MAXOFF,st["off"]+d)); save()
    elif s[0]=="input" and s[1]=="tap":
        x,y=int(s[2]),int(s[3])
        if st["detail"] is None:
            for i in range(N):
                r=rowpos(i)
                if r+10<=y<=r+ROW-10 and TOP<=y<=BOT: st["detail"]=i; save()
    elif s[0]=="input" and s[1]=="keyevent":
        if st["detail"] is not None: st["detail"]=None
        save()
    elif s[0]=="pm": print("package:"+P)
elif c=="exec-out":
    if a[1]=="cat": sys.stdout.buffer.write(open("/tmp/fake4.xml","rb").read())
    else:
        from PIL import Image
        im=Image.new("RGB",(1080,H),(200,200+(st["detail"] or 0)*4,255-(st["off"]//20))); b=io.BytesIO(); im.save(b,"PNG"); sys.stdout.buffer.write(b.getvalue())

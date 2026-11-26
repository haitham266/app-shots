#!/usr/bin/env python3
import sys, json, os, io, random
S="/tmp/fake3.json"; st=json.load(open(S)) if os.path.exists(S) else {"off":0,"in":True}
def save(): json.dump(st,open(S,"w"))
P="com.fake.accounts"; PAGE=3600; TOP=200; BOT=2200; H=2340
def n(text,b,click=True,scroll=False):
    return '<node class="android.view.View" package="%s" text="" content-desc="%s" resource-id="" clickable="%s" scrollable="%s" enabled="true" focusable="false" selected="false" bounds="[%d,%d][%d,%d]"/>'%(P,text,str(click).lower(),str(scroll).lower(),*b)
a=sys.argv[1:]
if a[0]=="-s": a=a[2:]
c=a[0]
MAXOFF=PAGE-(BOT-TOP)
if c=="devices": print("List of devices attached\nS\tdevice")
elif c=="shell":
    s=a[1:]
    if s[0]=="uiautomator":
        open("/tmp/fake3.xml","w").write('<?xml version="1.0"?><hierarchy>'+n("Dash",(0,80,1080,160),False)+n("list",(0,TOP,1080,BOT),False,True)+n("Row A\nx",(30,400,1050,500))+'</hierarchy>')
    elif s[0]=="monkey": st["in"]=True; save()
    elif s[0]=="am": st["off"]=0; save()
    elif s[0]=="input" and s[1]=="swipe":
        y1,y2=int(s[3]),int(s[5]); d=y1-y2
        st["off"]=max(0,min(MAXOFF,st["off"]+d+random.randint(-20,20))); save()
    elif s[0]=="pm": print("package:"+P)
elif c=="exec-out":
    if a[1]=="cat": sys.stdout.buffer.write(open("/tmp/fake3.xml","rb").read())
    else:
        from PIL import Image, ImageDraw
        page=Image.new("RGB",(1080,PAGE),(240,240,240)); d=ImageDraw.Draw(page)
        for i in range(PAGE//60):
            r=random.Random(i); d.rectangle((20,i*60+5,1060,i*60+55),fill=(r.randint(0,255),r.randint(0,255),r.randint(0,255))); d.text((40,i*60+20),"row %d"%i,fill=(0,0,0))
        im=Image.new("RGB",(1080,H),(255,255,255)); ImageDraw.Draw(im).rectangle((0,0,1080,TOP),fill=(0,120,80))
        im.paste(page.crop((0,st["off"],1080,st["off"]+BOT-TOP)),(0,TOP)); ImageDraw.Draw(im).rectangle((0,BOT,1080,H),fill=(50,50,50))
        if os.environ.get("NOISE"):
            d2=ImageDraw.Draw(im)
            for _ in range(60):
                y=random.randint(TOP,BOT-10); d2.rectangle((200,y,700,y+8),fill=(random.randint(0,255),0,0))
        b=io.BytesIO(); im.save(b,"PNG"); sys.stdout.buffer.write(b.getvalue())

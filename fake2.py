#!/usr/bin/env python3
import sys, json, os, io
S="/tmp/fake2.json"; st=json.load(open(S)) if os.path.exists(S) else {"tab":1,"stack":[],"in":True,"exits":0}
def save(): json.dump(st,open(S,"w"))
P="com.fake.accounts"
def n(text,b,click=True,cls="android.view.View",sel=False,desc=True):
    text=text.replace("\n","&#10;")
    t,d=("",text) if desc else (text,"")
    return '<node class="%s" package="%s" text="%s" content-desc="%s" resource-id="" clickable="%s" enabled="true" focusable="%s" selected="%s" bounds="[%d,%d][%d,%d]"/>'%(cls,P,t,d,str(click).lower(),str(click).lower(),str(sel).lower(),*b)
def tabs(): return [n("%s\nعلامة التبويب %d من 3"%(nm,i+1),(i*360,2200,i*360+360,2340),True,sel=(st["tab"]==i+1)) for i,nm in enumerate(["العملاء","الموردين","الصندوق"])]
def screen():
    if st["stack"]:
        top=st["stack"][-1]
        if top=="settings": return [n("الضبط",(0,80,1080,160),False),n("بيانات الشبكة",(0,300,1080,400))]
        if top=="dialog": return [n("رقم التواصل",(100,500,900,600),False),n("حفظ",(100,700,400,800)),n("تمويه",(0,0,1080,2340))]
    base=[n("شبكة",(100,80,900,160),False),n("الضبط",(20,80,120,160)),n("PDF",(150,80,250,160))]
    body={1:[n("ب\nبقالة 1\n10",(30,600,1050,800)),n("إضافة عميل",(100,2000,500,2100))],2:[n("مورد\nزيد",(30,600,1050,800))],3:[n("رصيد الصندوق",(100,500,900,600),False)]}[st["tab"]]
    return base+body+tabs()
a=sys.argv[1:]
if a[0]=="-s": a=a[2:]
c=a[0]
if c=="devices": print("List of devices attached\nS\tdevice")
elif c=="shell":
    s=a[1:]
    if s[0]=="uiautomator":
        nodes=screen() if st["in"] else ['<node class="x" package="com.launcher" text="L" content-desc="" resource-id="" clickable="false" enabled="true" focusable="false" selected="false" bounds="[0,0][1080,2340]"/>']
        open("/tmp/fake2.xml","w").write('<?xml version="1.0"?><hierarchy>'+"".join(nodes)+'</hierarchy>')
    elif s[0]=="monkey": st["in"]=True; save()
    elif s[0]=="am": st.update(tab=1,stack=[],in_=0); st["in"]=False; save()
    elif s[0]=="input" and s[1]=="tap":
        x,y=int(s[2]),int(s[3])
        if st["in"]:
            if st["stack"]:
                if st["stack"][-1]=="settings" and y<400 and y>300: st["stack"].append("dialog")
            elif y>=2200: st["tab"]=x//360+1
            elif y<200 and x<200 and x>20: st["stack"].append("settings")
        save()
    elif s[0]=="input" and s[1]=="keyevent":
        if st["stack"]: st["stack"].pop()
        else: st["in"]=False; st["exits"]+=1
        save()
    elif s[0]=="pm": print("package:"+P)
elif c=="exec-out":
    if a[1]=="cat": sys.stdout.buffer.write(open("/tmp/fake2.xml","rb").read())
    else:
        from PIL import Image
        im=Image.new("RGB",(1080,2340),(40*st["tab"],len(st["stack"])*80,100)); b=io.BytesIO(); im.save(b,"PNG"); sys.stdout.buffer.write(b.getvalue())

#!/usr/bin/env python3
import sys, json, os, io
S = "/tmp/fake_state.json"
st = json.load(open(S)) if os.path.exists(S) else {"stack": ["home"], "in": True}
def save(): json.dump(st, open(S, "w"))
P = "com.fake.accounts"
def n(text, b, click=True, cls="android.widget.Button", pkg=P):
    return '<node class="%s" package="%s" text="%s" content-desc="" resource-id="" clickable="%s" enabled="true" focusable="%s" selected="false" bounds="[%d,%d][%d,%d]"/>' % (cls, pkg, text, str(click).lower(), str(click).lower(), *b)
SCR = {
 "home": [n("Cash Box",(0,100,1080,200),False,"android.widget.TextView"), n("Customers",(50,400,500,500)), n("Suppliers",(550,400,1000,500)), n("Delete all",(50,600,500,700)), n("Settings",(550,600,1000,700))],
 "customers": [n("Customers",(0,100,1080,200),False,"android.widget.TextView"), n("Ahmed 100",(0,300,1080,400),False,"android.widget.TextView"), n("Add customer",(50,1800,500,1900)), n("Home",(550,2000,1000,2100))],
 "add": [n("Add customer",(0,100,1080,200),False,"android.widget.TextView"), n("Name",(50,300,1000,400),True,"android.widget.EditText"), n("Send statement",(50,1800,500,1900))],
 "suppliers": [n("Suppliers",(0,100,1080,200),False,"android.widget.TextView"), n("Zaid 50",(0,300,1080,400),False,"android.widget.TextView")],
 "settings": [n("Settings",(0,100,1080,200),False,"android.widget.TextView"), n("Backup folder",(50,300,1000,400))],
}
NAV = {("home",(275,450)):"customers", ("home",(775,450)):"suppliers", ("home",(775,650)):"settings", ("customers",(275,1850)):"add", ("customers",(775,2050)):"home"}
a = sys.argv[1:]
if a[0] == "-s": a = a[2:]
cmd = a[0]
if cmd == "devices": print("List of devices attached\nSER1\tdevice")
elif cmd == "install": print("Success")
elif cmd == "shell":
    s = a[1:]
    if s[0] == "uiautomator": 
        cur = st["stack"][-1]
        st["d"] = st.get("d", 0) + 1; save()
        blk = os.environ.get("FAKE_BLOCK") or (os.environ.get("FAKE_AFTER") and st["d"] > int(os.environ["FAKE_AFTER"]))
        nodes = SCR[cur] if (st["in"] and not blk) else [n("Launcher",(0,0,1080,2340),False,"x","com.launcher")]
        open("/tmp/fake_ui.xml","w").write('<?xml version="1.0"?><hierarchy rotation="0">'+"".join(nodes)+'</hierarchy>\nUI hierchary dumped')
    elif s[0] == "monkey": st["in"] = True; save()
    elif s[0] == "am": st["stack"] = ["home"]; st["in"] = False; save()
    elif s[0] == "input" and s[1] == "tap":
        x, y = int(s[2]), int(s[3]); cur = st["stack"][-1]
        if st["in"]:
            nxt = NAV.get((cur, (x, y)))
            if nxt == "home": st["stack"] = ["home"]
            elif nxt: st["stack"].append(nxt)
        save()
    elif s[0] == "input" and s[1] == "keyevent":
        if len(st["stack"]) > 1: st["stack"].pop()
        else: st["in"] = False
        save()
    elif s[0] == "pm" and s[1] == "path": print("package:/data/app/x/base.apk")
    elif s[0] == "pm": print("package:" + P + "\npackage:com.other.app")
    elif s[0] == "stat": print("68802139")
elif cmd == "pull": import shutil; shutil.copy("/tmp/acc.apk", a[2])
elif cmd == "exec-out":
    if a[1] == "cat": sys.stdout.buffer.write(open("/tmp/fake_ui.xml","rb").read())
    else:
        from PIL import Image
        cur = st["stack"][-1]; im = Image.new("RGB", (1080, 2340), (hash(cur) % 200, 80 + len(cur) * 10, 120))
        b = io.BytesIO(); im.save(b, "PNG"); sys.stdout.buffer.write(b.getvalue())

"""Render the closed set of journal chart primitives into print-size PNG files."""
from __future__ import annotations
from functools import lru_cache
from pathlib import Path
import io
import math
import os
import re
import xml.etree.ElementTree as ET


def figure_source(block, receipts):
    from .journal import event_svg, permutation_panels
    data = receipts.get(block.get("receipt_id"), {})
    if data.get("section") == "event":
        return event_svg(data.get("rows", []), (receipts.get("R4", {}).get("profile") or {}).get("at") or 1)
    if block.get("svg"):
        return block["svg"]
    if data.get("section") == "perm":
        return permutation_panels([], {}, data)
    return ""


def raster(svg):
    from PIL import Image, ImageDraw, ImageFont
    if len(svg)>1_500_000 or "<!" in svg:
        raise ValueError("统计图内容异常")
    root=ET.fromstring(svg)
    _,_,w,h=map(int,root.attrib["viewBox"].split())
    if not (0<w<=1600 and 0<h<=1500 and len(root)<12000):
        raise ValueError("统计图尺寸异常")
    scale=4
    img=Image.new("RGB",(w*scale,h*scale),"white")
    draw=ImageDraw.Draw(img)
    @lru_cache(maxsize=48)
    def font(size,zh,bold):
        folder=Path(os.getenv("WINDIR","C:/Windows"))/"Fonts"
        filename=("simhei.ttf" if bold else "simsun.ttc") if zh else ("timesbd.ttf" if bold else "times.ttf")
        return ImageFont.truetype(str(folder/filename),size)

    for node in root:
        kind=node.tag.split("}")[-1]
        a=node.attrib
        def val(key,default=0):
            return float(a.get(key,default))*scale
        def paint(key):
            raw=a.get(key,"none")
            return None if raw=="none" else raw
        stroke,fill=paint("stroke"),paint("fill")
        width=max(1,round(val("stroke-width",1)))
        x,y=val("x"),val("y")
        if kind=="rect":
            draw.rectangle((x,y,x+val("width"),y+val("height")),fill,stroke,width)
        elif kind=="circle":
            x,y,r=val("cx"),val("cy"),val("r")
            draw.ellipse((x-r,y-r,x+r,y+r),fill,stroke,width)
        elif kind in ("line","path"):
            if kind=="line":
                segs=[[(val("x1"),val("y1")),(val("x2"),val("y2"))]]
            else:
                segs=[]
                for cmd,v,u in re.findall(r"([ML])(-?[\d.]+)\s+(-?[\d.]+)",a["d"]):
                    if cmd=="M":
                        segs.append([])
                    segs[-1].append((float(v)*scale,float(u)*scale))
            for pts in segs:
                if len(pts)<2:
                    continue
                if not a.get("stroke-dasharray"):
                    draw.line(pts,fill=stroke,width=width,joint="curve")
                    continue
                dash,gap=[max(1,float(z)*scale) for z in a["stroke-dasharray"].split()]
                for (x0,y0),(x1,y1) in zip(pts,pts[1:]):
                    dx,dy=x1-x0,y1-y0
                    length=math.hypot(dx,dy)
                    t=0
                    while t<length:
                        u=min(t+dash,length)
                        draw.line((x0+dx*t/length,y0+dy*t/length,x0+dx*u/length,y0+dy*u/length),fill=stroke,width=width)
                        t+=dash+gap
        elif kind=="text":
            value=node.text or ""
            face=font(round(val("font-size",12)),not value.isascii(),a.get("font-weight")=="bold")
            anchor={"middle":"ms","end":"rs"}.get(a.get("text-anchor"),"ls")
            draw.text((x,y),value,font=face,fill=fill or "#111",anchor=anchor)
        else:
            raise ValueError("不支持的图形元素")
    buf=io.BytesIO()
    img.save(buf,format="PNG",dpi=(420,420))
    return buf.getvalue(),w,h


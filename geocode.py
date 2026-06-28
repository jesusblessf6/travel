#!/usr/bin/env python3
"""高德地理编码：给 data/geocode_targets.json 里的景点/民宿批量补经纬度。

用法：
    export AMAP_KEY=你的高德Web服务key
    python3 geocode.py            # 跑地理编码，结果写 data/geocode_cache.json（断点续跑）
    python3 geocode.py --apply    # 把缓存里的坐标合并回三个数据集文件
    python3 geocode.py --audit    # 列出未命中/低置信的记录，供人工核对

策略：先用 POI 文本搜索（名称+市县），命中精确 POI 取其坐标；无结果再退回地理编码（整串地址）。
坐标：高德返回 GCJ-02，脚本同时转出 WGS-84（配合现有 Leaflet+OSM 暗色地图）。
"""
import json, os, sys, time, math, urllib.parse, urllib.request

TARGETS='data/geocode_targets.json'
CACHE='data/geocode_cache.json'
DATASETS={'xinjiang_attractions':'data/xinjiang_attractions.json',
          'other_provinces_attractions':'data/other_provinces_attractions.json',
          'minsu':'data/minsu_宿集营造社.json'}

# ---------- GCJ-02 -> WGS-84 ----------
_a=6378245.0; _ee=0.00669342162296594323
def _tlat(x,y):
    r=-100+2*x+3*y+0.2*y*y+0.1*x*y+0.2*math.sqrt(abs(x))
    r+=(20*math.sin(6*x*math.pi)+20*math.sin(2*x*math.pi))*2/3
    r+=(20*math.sin(y*math.pi)+40*math.sin(y/3*math.pi))*2/3
    r+=(160*math.sin(y/12*math.pi)+320*math.sin(y*math.pi/30))*2/3
    return r
def _tlng(x,y):
    r=300+x+2*y+0.1*x*x+0.1*x*y+0.1*math.sqrt(abs(x))
    r+=(20*math.sin(6*x*math.pi)+20*math.sin(2*x*math.pi))*2/3
    r+=(20*math.sin(x*math.pi)+40*math.sin(x/3*math.pi))*2/3
    r+=(150*math.sin(x/12*math.pi)+300*math.sin(x/30*math.pi))*2/3
    return r
def _out_of_china(lng,lat): return not(73.66<lng<135.05 and 3.86<lat<53.55)
def gcj02_to_wgs84(lng,lat):
    if _out_of_china(lng,lat): return lng,lat
    dlat=_tlat(lng-105,lat-35); dlng=_tlng(lng-105,lat-35)
    rl=lat/180*math.pi; m=math.sin(rl); m=1-_ee*m*m; sm=math.sqrt(m)
    dlat=(dlat*180)/((_a*(1-_ee))/(m*sm)*math.pi)
    dlng=(dlng*180)/(_a/sm*math.cos(rl)*math.pi)
    return lng-dlng, lat-dlat

def _selfcheck():
    # 天安门 GCJ ~ (116.397428,39.90923) -> WGS 约 (116.3912,39.9077)
    lng,lat=gcj02_to_wgs84(116.397428,39.90923)
    assert abs(lng-116.3912)<0.002 and abs(lat-39.9077)<0.002, (lng,lat)
_selfcheck()

# ---------- 高德 API ----------
KEY=os.environ.get('AMAP_KEY','')
def _get(url):
    for attempt in range(5):
        try:
            with urllib.request.urlopen(url,timeout=15) as r:
                d=json.loads(r.read().decode())
            ic=d.get('infocode','')
            if ic in ('10003','10004','10019','10020','10021','10022','10029'):  # 限流类，退避重试
                time.sleep(1.5*(attempt+1)); continue
            return d
        except Exception:
            time.sleep(1.0*(attempt+1))
    return None

def poi_search(name,city):
    q={'key':KEY,'keywords':name,'offset':'1','page':'1'}
    if city: q['city']=city; q['citylimit']='true'
    d=_get('https://restapi.amap.com/v3/place/text?'+urllib.parse.urlencode(q))
    if d and d.get('status')=='1' and d.get('pois'):
        p=d['pois'][0]; loc=p.get('location','')
        if loc and ',' in loc:
            lng,lat=map(float,loc.split(','))
            return {'lng_gcj02':lng,'lat_gcj02':lat,'method':'poi',
                    'matched':p.get('name',''),'matched_addr':p.get('pname','')+p.get('cityname','')+p.get('adname','')+p.get('address','')}
    return None

def geocode_addr(addr,city):
    q={'key':KEY,'address':addr}
    if city: q['city']=city
    d=_get('https://restapi.amap.com/v3/geocode/geo?'+urllib.parse.urlencode(q))
    if d and d.get('status')=='1' and d.get('geocodes'):
        g=d['geocodes'][0]; loc=g.get('location','')
        if loc and ',' in loc:
            lng,lat=map(float,loc.split(','))
            return {'lng_gcj02':lng,'lat_gcj02':lat,'method':'geocode',
                    'matched':g.get('formatted_address',''),'matched_addr':g.get('formatted_address','')}
    return None

def resolve(t):
    r=poi_search(t['name'], t['city_hint']) or geocode_addr(t['full_query'], t['city_hint'])
    if not r and t['city_hint']:
        r=poi_search(t['name'],'')  # 放宽城市限制再试一次
    if r:
        w=gcj02_to_wgs84(r['lng_gcj02'],r['lat_gcj02'])
        r['lng_wgs84'],r['lat_wgs84']=round(w[0],6),round(w[1],6)
        r['lng_gcj02']=round(r['lng_gcj02'],6); r['lat_gcj02']=round(r['lat_gcj02'],6)
    return r or {'method':'miss'}

# ---------- 主流程 ----------
def run():
    if not KEY: sys.exit('请先 export AMAP_KEY=你的高德key')
    targets=json.load(open(TARGETS))
    cache=json.load(open(CACHE)) if os.path.exists(CACHE) else {}
    todo=[t for t in targets if t['uid'] not in cache]
    print(f'目标 {len(targets)}，已缓存 {len(cache)}，待跑 {len(todo)}')
    for i,t in enumerate(todo):
        cache[t['uid']]=resolve(t)
        if (i+1)%50==0:
            json.dump(cache,open(CACHE,'w'),ensure_ascii=False)
            hit=sum(1 for v in cache.values() if v.get('method')!='miss')
            print(f'  {i+1}/{len(todo)}  命中率 {hit}/{len(cache)}')
        time.sleep(0.05)
    json.dump(cache,open(CACHE,'w'),ensure_ascii=False)
    hit=sum(1 for v in cache.values() if v.get('method')!='miss')
    print(f'完成。命中 {hit}/{len(cache)}（miss {len(cache)-hit}）')

def apply():
    cache=json.load(open(CACHE)); targets={t['uid']:t for t in json.load(open(TARGETS))}
    by_ds={}
    for uid,r in cache.items():
        by_ds.setdefault(targets[uid]['dataset'],{})[int(uid.split(':')[1])]=r
    for ds,path in DATASETS.items():
        d=json.load(open(path)); upd=by_ds.get(ds,{}); n=0
        for idx,r in upd.items():
            if r.get('method')!='miss':
                d[idx]['lng_gcj02']=r['lng_gcj02']; d[idx]['lat_gcj02']=r['lat_gcj02']
                d[idx]['lng_wgs84']=r['lng_wgs84']; d[idx]['lat_wgs84']=r['lat_wgs84']
                d[idx]['geocode']=r['method']; n+=1
            else:
                d[idx]['geocode']='miss'
        json.dump(d,open(path,'w'),ensure_ascii=False,indent=1)
        print(f'{path}: 写入坐标 {n}/{len(d)}')

def audit():
    cache=json.load(open(CACHE)); targets={t['uid']:t for t in json.load(open(TARGETS))}
    miss=[targets[u]['name'] for u,r in cache.items() if r.get('method')=='miss']
    print(f'未命中 {len(miss)} 条：'); print('  '+'，'.join(miss[:60]))

if __name__=='__main__':
    if '--apply' in sys.argv: apply()
    elif '--audit' in sys.argv: audit()
    else: run()

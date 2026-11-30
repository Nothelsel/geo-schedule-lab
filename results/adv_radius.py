import json, math, sys
snap = sys.argv[1]
d = json.load(open(snap))
A = 6378137.0
F = 1 / 298.257223563
E2 = F * (2 - F)

def to_ll(x, y, z):
    lon = math.atan2(y, x)
    p = math.hypot(x, y)
    lat = math.atan2(z, p * (1 - E2))
    for _ in range(8):
        n = A / math.sqrt(1 - E2 * math.sin(lat) ** 2)
        lat = math.atan2(z + E2 * n * math.sin(lat), p)
    return math.degrees(lat), math.degrees(lon)

def gc(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371.0088 * math.asin(math.sqrt(h))

syd = (-33.87, 151.21)
vs = []
for v in d['validators']:
    ll = to_ll(*v['location'])
    vs.append((gc(syd, ll), v['groups'].get('metro') or '?', v['stake']))
vs.sort()
S = sum(v[2] for v in vs)
print("real stake", S)
for pct in (3, 5, 8):
    for fl in (0.05, 0.10, 0.15):
        a = pct / 100
        T = S / (1 - a)
        need = fl * T - a * T
        if need <= 0:
            print("stake %d%% floor %.2f: radius 0 (own stake >= floor)" % (pct, fl)); continue
        acc = 0
        for dist, m, st in vs:
            acc += st
            if acc >= need:
                print("stake %d%% floor %.2f: need %.2f%% of real stake from neighbours -> radius %.0f km (last metro %s)" % (pct, fl, 100 * need / S, dist, m)); break
print("cumulative real stake share by metro from Sydney (first crossing 12%):")
acc = 0
seen = {}
for dist, m, st in vs:
    acc += st
    seen.setdefault(m, [dist, 0])
    seen[m][1] = acc / S
items = sorted(seen.items(), key=lambda kv: kv[1][0])
for m, (dist, c) in items[:14]:
    print("  %-4s %6.0f km cum %.2f%%" % (m, dist, 100 * c))
# stake per metro of nearest
per = {}
for dist, m, st in vs:
    per.setdefault(m, [dist, 0])
    per[m][1] += st
print("stake by metro (first 12 nearest):")
for m, (dist, st) in sorted(per.items(), key=lambda kv: kv[1][0])[:12]:
    print("  %-4s %6.0f km stake %.2f%%" % (m, dist, 100 * st / S))

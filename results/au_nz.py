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
rows = []
for v in d['validators']:
    ll = to_ll(*v['location'])
    rows.append((gc(syd, ll), v['groups'].get('country'), v['key'][:8], v['groups'].get('metro'), v['stake'], ll))
rows.sort()
tot = sum(r[4] for r in rows)
print("total validators", len(rows))
for r in rows[:25]:
    print("%8.1f km %-3s %s %s %.4f%% (%.2f,%.2f)" % (r[0], r[1], r[2], r[3], 100 * r[4] / tot, r[5][0], r[5][1]))
au = [r for r in rows if r[1] in ('AU', 'NZ')]
non = [r for r in rows if r[1] not in ('AU', 'NZ')]
print("AU/NZ count", len(au), "max dist", max(r[0] for r in au) if au else None, "stake%", 100 * sum(r[4] for r in au) / tot)
print("nearest non-AU/NZ", non[0][:4])
print("countries counts", {c: sum(1 for r in au if r[1] == c) for c in ('AU', 'NZ')})

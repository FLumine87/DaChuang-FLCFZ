import sqlite3, json, collections, sys

db = sys.argv[1] if len(sys.argv) > 1 else 'data/hashing/real_corpus.db'
c = sqlite3.connect(db)
d = collections.Counter()
rows = c.execute("select modality, feature from units where feature is not null and feature <> ''")
for mod, f in rows:
    try:
        d[(mod, len(json.loads(f)))] += 1
    except Exception:
        d[(mod, 'parse_err')] += 1
for k, v in sorted(d.items(), key=lambda kv: str(kv[0])):
    print(f'  {k[0]:<6} {str(k[1]):>5} dim  {v:>5} units')
print('  记录数:', c.execute('select count(*) from records').fetchone()[0])

"""Index unused whole minutes, excluding the extracted excerpts in source time."""
import json
from pathlib import Path
root=Path(__file__).resolve().parent
items=[]
for s in json.loads((root/'sources.json').read_text()):
    used_start=s['excerpt_source_start_s']
    used_end=used_start+s['excerpt_duration_s']
    for lo,hi in [(0,used_start),(used_end,s['original_duration_s'])]:
        for start in range(lo,hi-59,60):
            items.append(dict(source_id=s['source_id'],group=s['group'],source_start_ms=start*1000,
                              source_end_ms=(start+60)*1000,url=s['watch_url']+f'?start={start}s',
                              status='source_link_only'))
(root/'remaining.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in items))
print(len(items))

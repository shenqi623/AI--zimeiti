from pathlib import Path
from uuid import uuid4
import json
base=Path(__file__).resolve().parent/'.local'
folder=base/('Quark Upload Test '+uuid4().hex[:8])
for name in ('根目录.txt','第一层/第二层 空格/同名.txt','另一层/同名.txt','零字节.txt'):
    p=folder/name
    p.parent.mkdir(exist_ok=True,parents=True)
    p.write_text('' if name.startswith('零') else name,encoding='utf8')
(folder/'空目录').mkdir()
print(folder)

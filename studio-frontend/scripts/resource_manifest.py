"""Record the exact vendored bytes; never load credentials or execute skills."""
import hashlib,json
from pathlib import Path
root=Path(__file__).resolve().parents[1]
data={'adaptation':'Design reference only. Upstream scripts are not executed.','sources':[
    {'project':'ecom-image2','url':'https://github.com/buluslan/gpt-image2-ecommerce','author':'buluslan','license':'MIT','license_file':'resources/ecom-image2/LICENSE'},
    {'project':'product-shots','url':'https://github.com/motiful/product-shots','author':'motiful','license':'MIT','license_file':'resources/PRODUCT-SHOTS-LICENSE'}],
    'files':{str(p.relative_to(root)).replace('\\','/'):hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted((root/'resources').rglob('*')) if p.is_file()}}
(root/'resources-manifest.json').write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
print(f'Recorded {len(data["files"])} resource hashes; both source licenses preserved.')
